"""
OpenPGP provider (PGP/MIME RFC 3156, OpenPGP RFC 9580 / RFC 4880), built on ``pysequoia``.

pysequoia is a binding of Sequoia-PGP: stateless (no keyring, no GNUPGHOME), no subprocess, and it
refuses by itself the messages without integrity protection (no SEIPD / MDC).
Its API is declared unstable: the version is pinned in pyproject.toml.

Known limit: pysequoia has no option to bound the size of a decompressed message, the size of the
decrypted content is only checked once decrypted.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from email import message_from_bytes, policy
from email.message import Message
from typing import Any

import pysequoia

from app.module.mail.crypto.MailCryptoProvider import (
    CryptoError, DecryptResult, KeyMaterial, MailCryptoProvider, SignatureResult, VerifyContext,
    DECRYPT_INTEGRITY, DECRYPT_MALFORMED, DECRYPT_NO_KEY, DECRYPT_TOO_LARGE,
    LAYER_ENCRYPTED, LAYER_SIGNED,
    SIG_EXPIRED, SIG_INVALID, SIG_SENDER_MISMATCH, SIG_UNKNOWN_KEY, SIG_UNTRUSTED, SIG_VALID,
)
from app.module.mail.crypto.mimeUtils import build_leaf, build_multipart, normalize_email, split_multipart, to_crlf
from app.utils.logger.logger import logger_mail_server

_RE_UID_EMAIL = re.compile(r"<([^<>]+)>\s*$")


def _uid_emails(cert: pysequoia.Cert) -> list[str]:
    """
    :return: normalized addresses of the User IDs of a certificate ("Name <addr>" or "addr")
    """
    emails = []
    for user_id in cert.user_ids:
        value = str(user_id)
        match = _RE_UID_EMAIL.search(value)
        email_addr = normalize_email(match.group(1) if match else value)
        if "@" in email_addr:
            emails.append(email_addr)
    return list(dict.fromkeys(emails))


def _uid_name(cert: pysequoia.Cert) -> str:
    for user_id in cert.user_ids:
        value = str(user_id)
        if "<" in value:
            return value.split("<", 1)[0].strip()
    return ""


def _key_material(cert: pysequoia.Cert, private_data: bytes | None) -> KeyMaterial:
    expiration = cert.expiration
    return KeyMaterial(
        protocol="pgp",
        fingerprint=cert.fingerprint,
        emails=_uid_emails(cert),
        public_data=str(cert),
        private_data=private_data,
        not_before=None,
        not_after=expiration,
        can_encrypt=True,
        metadata={"user_ids": [str(u) for u in cert.user_ids], "revoked": cert.is_revoked},
    )


def _secret_key(key: KeyMaterial) -> tuple[pysequoia.Tsk, str | None]:
    """
    Read the private part of an own key. It is stored as a JSON {"tsk": armored, "passphrase": ...}:
    pysequoia can't remove the passphrase of an imported key, so the passphrase is kept with it,
    both encrypted at rest by encrypt_bytes.
    """
    if key.private_data is None:
        raise CryptoError("no_private_key")
    secret = json.loads(key.private_data)
    return pysequoia.Tsk.from_bytes(secret["tsk"].encode("ascii")), secret.get("passphrase") or None


class ProviderPgp(MailCryptoProvider):
    """
    OpenPGP provider.
    """
    protocol = "pgp"

    #########
    # KEYS  #
    #########

    def load_own_key(self, data: bytes, password: str) -> KeyMaterial:
        try:
            tsk = pysequoia.Tsk.from_bytes(data)
        except (RuntimeError, ValueError) as e:
            raise CryptoError("bad_file", f"not an OpenPGP secret key: {e}") from e
        # Check the passphrase now (unlock the signing and the encryption keys)
        try:
            tsk.signer(password or None)
            tsk.decryptor(password or None)
        except (RuntimeError, ValueError) as e:
            message = str(e).lower()
            if "password" in message or "decrypt" in message or "passphrase" in message:
                raise CryptoError("bad_password", str(e)) from e
            raise CryptoError("unsupported", f"the key can't sign or encrypt: {e}") from e
        private = json.dumps({"tsk": str(tsk), "passphrase": password or None}).encode("utf-8")
        return _key_material(tsk.extract_certificate(), private)

    def generate_key(self, name: str, email_addr: str) -> KeyMaterial:
        """
        Generate a new key Ed25519 (signature) + Cv25519 (encryption). No RSA: too costly on a server.

        :param name: display name of the user
        :param email_addr: address of the account
        :return: the new key, with its private part
        """
        user_id = f"{name} <{email_addr}>" if name else f"<{email_addr}>"
        tsk = pysequoia.Tsk.generate(user_id=user_id, cipher_suite=pysequoia.CipherSuite.Cv25519)
        private = json.dumps({"tsk": str(tsk), "passphrase": None}).encode("utf-8")
        return _key_material(tsk.extract_certificate(), private)

    def load_public_key(self, data: bytes) -> KeyMaterial:
        if b"PRIVATE KEY BLOCK" in data:
            # Never keep a secret key sent as a contact key
            raise CryptoError("bad_file", "this is a secret key, send the public key only")
        try:
            cert = pysequoia.Cert.from_bytes(data)
        except (RuntimeError, ValueError) as e:
            raise CryptoError("bad_file", f"not an OpenPGP public key: {e}") from e
        if cert.has_secret_keys:
            # Never keep a secret key sent as a contact key
            raise CryptoError("bad_file", "this is a secret key, send the public key only")
        return _key_material(cert, None)

    #########
    # SEND  #
    #########

    def sign(self, inner: bytes, key: KeyMaterial) -> bytes:
        tsk, passphrase = _secret_key(key)
        signature = pysequoia.sign(tsk.signer(passphrase), inner, mode=pysequoia.SignatureMode.DETACHED, armor=True)
        hash_name = str(pysequoia.Sig.from_bytes(signature).hash_algorithm).rsplit(".", 1)[-1].lower()
        signature_part = build_leaf({
            "Content-Type": 'application/pgp-signature; name="signature.asc"',
            "Content-Description": "OpenPGP digital signature",
            "Content-Disposition": 'attachment; filename="signature.asc"',
        }, to_crlf(signature))
        return build_multipart("multipart/signed",
                               {"protocol": "application/pgp-signature", "micalg": f"pgp-{hash_name}"},
                               [inner, signature_part],
                               "This is an OpenPGP/MIME signed message (RFC 4880 and 3156)")

    def encrypt(self, inner: bytes, recipients: list[KeyMaterial], signer: KeyMaterial | None = None) -> bytes:
        certs = [pysequoia.Cert.from_bytes(r.public_data.encode("ascii")) for r in recipients]
        py_signer = None
        if signer is not None:
            # Combined format: one OpenPGP message signed then encrypted (RFC 3156 §6.2)
            tsk, passphrase = _secret_key(signer)
            py_signer = tsk.signer(passphrase)
        encrypted = pysequoia.encrypt(inner, recipients=certs, signer=py_signer, armor=True)
        version_part = build_leaf({
            "Content-Type": "application/pgp-encrypted",
            "Content-Description": "PGP/MIME version identification",
        }, b"Version: 1\r\n")
        data_part = build_leaf({
            "Content-Type": 'application/octet-stream; name="encrypted.asc"',
            "Content-Description": "OpenPGP encrypted message",
            "Content-Disposition": 'inline; filename="encrypted.asc"',
        }, to_crlf(encrypted))
        return build_multipart("multipart/encrypted",
                               {"protocol": "application/pgp-encrypted"},
                               [version_part, data_part],
                               "This is an OpenPGP/MIME encrypted message (RFC 4880 and 3156)")

    #########
    # READ  #
    #########

    def detect(self, msg: Message) -> str | None:
        content_type = msg.get_content_type()
        protocol = str(msg.get_param("protocol", "") or "").lower()
        if content_type == "multipart/signed" and protocol == "application/pgp-signature":
            return LAYER_SIGNED
        if content_type == "multipart/encrypted" and protocol == "application/pgp-encrypted":
            return LAYER_ENCRYPTED
        return None

    def decrypt(self, msg: Message, own_keys: list[KeyMaterial], max_size: int, ctx: VerifyContext) -> DecryptResult:
        parts = msg.get_payload()
        if not isinstance(parts, list) or len(parts) != 2 or not isinstance(parts[1], Message):
            raise CryptoError(DECRYPT_MALFORMED, "multipart/encrypted must have 2 parts")
        data = parts[1].get_payload(decode=True)
        if not isinstance(data, bytes) or not data:
            raise CryptoError(DECRYPT_MALFORMED, "empty encrypted part")
        if len(data) > max_size:
            raise CryptoError(DECRYPT_TOO_LARGE)

        store = _SignerStore(ctx.sender_keys)
        last_error = ""
        for key in own_keys:
            if key.private_data is None:
                continue
            tsk, passphrase = _secret_key(key)
            try:
                # Without store: pysequoia then ignores the signatures, an unsigned message is fine
                decrypted = pysequoia.decrypt(data, decryptor=tsk.decryptor(passphrase))
            except RuntimeError as e:
                last_error = str(e)
                if "no key to decrypt" in last_error.lower():
                    continue # Not encrypted for this key: try the next one
                if "integrity" in last_error.lower() or "mdc" in last_error.lower() or "modification" in last_error.lower():
                    raise CryptoError(DECRYPT_INTEGRITY, last_error) from e
                raise CryptoError(DECRYPT_MALFORMED, last_error) from e
            content = decrypted.bytes or b""
            if len(content) > 2 * max_size:
                raise CryptoError(DECRYPT_TOO_LARGE)
            return DecryptResult(content=to_crlf(content), signature=self._verify_inline(data, tsk.decryptor(passphrase), store, ctx))
        logger_mail_server.debug("PGP: no own key can decrypt: %s", last_error)
        raise CryptoError(DECRYPT_NO_KEY)

    @staticmethod
    def _verify_inline(data: bytes, decryptor: Any, store: _SignerStore, ctx: VerifyContext) -> SignatureResult | None:
        """
        Verify the signature inside an encrypted message (signed then encrypted, RFC 3156 §6.2).

        With a store, pysequoia fails when no signature is valid: a second decryption tells whether the
        message is signed (the store is asked for signer keys) and if it is valid.

        :return: None if the message is not signed
        """
        try:
            verified = pysequoia.decrypt(data, decryptor=decryptor, store=store)
            valid_sigs = verified.valid_sigs
        except RuntimeError:
            valid_sigs = []
        if not store.called:
            return None
        return _signature_result(valid_sigs, store, ctx)

    def verify(self, msg: Message, raw: bytes, ctx: VerifyContext) -> tuple[SignatureResult, bytes]:
        boundary = msg.get_boundary()
        if not boundary:
            raise CryptoError(DECRYPT_MALFORMED, "multipart/signed without boundary")
        parts = split_multipart(to_crlf(raw), boundary)
        if len(parts) != 2:
            raise CryptoError(DECRYPT_MALFORMED, "multipart/signed must have 2 parts")
        content = parts[0]
        signature_bytes = message_from_bytes(parts[1], policy=policy.default).get_payload(decode=True)
        if not isinstance(signature_bytes, bytes):
            raise CryptoError(DECRYPT_MALFORMED, "empty signature part")
        try:
            signature = pysequoia.Sig.from_bytes(signature_bytes)
        except (RuntimeError, ValueError) as e:
            raise CryptoError(DECRYPT_MALFORMED, f"invalid signature: {e}") from e

        store = _SignerStore(ctx.sender_keys)
        try:
            verified = pysequoia.verify(bytes=content, store=store, signature=signature)
            valid_sigs = verified.valid_sigs
        except RuntimeError:
            valid_sigs = []
        result = _signature_result(valid_sigs, store, ctx)
        if result.signed_at is None:
            result.signed_at = signature.created.isoformat() if signature.created else None
        return result, content

    def describe_certificate(self, data: bytes) -> dict[str, Any]:
        try:
            cert = pysequoia.Cert.from_bytes(data)
        except (RuntimeError, ValueError) as e:
            raise CryptoError("bad_file", str(e)) from e
        return {
            "emails": _uid_emails(cert),
            "name": _uid_name(cert),
            "subject": [],
            "issuer": [],
            "serial_number": None,
            "not_before": None,
            "not_after": cert.expiration.isoformat() if cert.expiration else None,
            "fingerprint": cert.fingerprint,
            "key_algorithm": None,
            "user_ids": [str(u) for u in cert.user_ids],
            "revoked": cert.is_revoked,
        }


class _SignerStore:
    """
    Callback given to pysequoia: returns the known certificates when it asks for the signer keys.
    It also records that a signature was found (``called``).
    """
    def __init__(self, sender_keys: list[KeyMaterial]) -> None:
        self.sender_keys = sender_keys
        self.called = False
        self.certs: list[tuple[KeyMaterial, pysequoia.Cert]] = []
        for key in sender_keys:
            try:
                self.certs.append((key, pysequoia.Cert.from_bytes(key.public_data.encode("ascii"))))
            except (RuntimeError, ValueError):
                continue

    def __call__(self, key_ids: list[str]) -> list[pysequoia.Cert]:
        # Called with an empty list when the message has no signature
        if key_ids:
            self.called = True
        return [cert for _, cert in self.certs]

    def find(self, fingerprint: str) -> tuple[KeyMaterial, pysequoia.Cert] | None:
        """
        :return: the known key whose primary fingerprint is *fingerprint*
        """
        return next(((k, c) for k, c in self.certs if c.fingerprint == fingerprint), None)


def _signature_result(valid_sigs: list[Any], store: _SignerStore, ctx: VerifyContext) -> SignatureResult:
    if not valid_sigs:
        # No known key at all: we can't tell if the signature is right
        if not store.certs:
            return SignatureResult(status=SIG_UNKNOWN_KEY)
        return SignatureResult(status=SIG_INVALID, reason="bad_signature")
    found = store.find(valid_sigs[0].certificate)
    if found is None:
        return SignatureResult(status=SIG_UNKNOWN_KEY)
    key, cert = found
    result = _check_signer(key, cert, ctx)
    result.certificate = key.public_data.encode("ascii")
    return result


def _check_signer(key: KeyMaterial, cert: pysequoia.Cert, ctx: VerifyContext) -> SignatureResult:
    """Check the known key of a correct signature (validity, sender, trust)."""
    signer = {
        "email": (_uid_emails(cert) or [""])[0],
        "name": _uid_name(cert),
        "fingerprint": cert.fingerprint,
        "issuer": None,
        "not_after": cert.expiration.isoformat() if cert.expiration else None,
    }
    if cert.is_revoked or not key.is_valid_at(ctx.reference_date):
        return SignatureResult(status=SIG_EXPIRED, signer=signer)
    if cert.expiration and datetime.now(timezone.utc) > cert.expiration:
        signer["expired_since"] = cert.expiration.isoformat()
    if ctx.from_email not in _uid_emails(cert):
        return SignatureResult(status=SIG_SENDER_MISMATCH, signer=signer)
    if not key.trusted:
        return SignatureResult(status=SIG_UNTRUSTED, signer=signer)
    return SignatureResult(status=SIG_VALID, signer=signer)
