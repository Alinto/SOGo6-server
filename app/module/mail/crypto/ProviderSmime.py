"""
S/MIME provider (RFC 8551, CMS RFC 5652), built on ``cryptography`` and ``asn1crypto``.

``cryptography`` signs, encrypts and decrypts but has no CMS signature verification: it is done here
with ``asn1crypto`` (parsing) + ``cryptography`` (digest and public key verification).
Limits of ``cryptography`` (50.x): encryption in AES-CBC only and for RSA recipients only, no
AuthEnvelopedData (AES-GCM) in decryption.
"""
from __future__ import annotations

import hashlib
import ssl
from datetime import datetime, timezone
from email import message_from_bytes, policy
from email.message import Message
from functools import lru_cache
from typing import Any

from asn1crypto import cms as asn1_cms, pkcs12 as asn1_pkcs12
from cryptography import x509
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.ciphers import algorithms
from cryptography.hazmat.primitives.serialization import pkcs7, pkcs12
from cryptography.x509 import verification as x509_verification
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from app.module.mail.crypto.MailCryptoProvider import (
    CryptoError, DecryptResult, KeyMaterial, MailCryptoProvider, SignatureResult, VerifyContext,
    DECRYPT_MALFORMED, DECRYPT_NO_KEY, DECRYPT_TOO_LARGE,
    LAYER_ENCRYPTED, LAYER_SIGNED, LAYER_SIGNED_OPAQUE,
    SIG_EXPIRED, SIG_INVALID, SIG_SENDER_MISMATCH, SIG_UNKNOWN_KEY, SIG_UNTRUSTED, SIG_VALID,
)
from app.module.mail.crypto.mimeUtils import b64_lines, build_leaf, build_multipart, normalize_email, split_multipart, to_crlf
from app.utils.logger.logger import logger_mail_server

#Above this, a PKCS#12 file could keep a worker busy for seconds in the key derivation
MAX_PKCS12_ITERATIONS = 1_000_000
#Max number of signers / recipients read in a CMS structure
MAX_CMS_ENTRIES = 20

_SIGNATURE_CT = ("application/pkcs7-signature", "application/x-pkcs7-signature")
_MIME_CT = ("application/pkcs7-mime", "application/x-pkcs7-mime")
_DIGESTS: dict[str, type[hashes.HashAlgorithm]] = {
    "sha256": hashes.SHA256,
    "sha384": hashes.SHA384,
    "sha512": hashes.SHA512,
    "sha224": hashes.SHA224,
}
_WEAK_DIGESTS = {"md5", "sha1"}


def _cert_emails(cert: x509.Certificate) -> list[str]:
    """
    :return: normalized addresses of a certificate (SAN rfc822Name, then subject emailAddress)
    """
    emails: list[str] = []
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        emails += [normalize_email(e) for e in san.get_values_for_type(x509.RFC822Name)]
    except x509.ExtensionNotFound:
        pass
    for attr in cert.subject.get_attributes_for_oid(NameOID.EMAIL_ADDRESS):
        emails.append(normalize_email(str(attr.value)))
    return list(dict.fromkeys(e for e in emails if e))


def _cert_name(cert: x509.Certificate) -> str:
    attrs = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    return str(attrs[0].value) if attrs else ""


def _check_email_protection(cert: x509.Certificate) -> bool:
    """
    :return: False if the certificate has an Extended Key Usage without emailProtection
    """
    try:
        eku = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    except x509.ExtensionNotFound:
        return True
    return ExtendedKeyUsageOID.EMAIL_PROTECTION in eku or ExtendedKeyUsageOID.ANY_EXTENDED_KEY_USAGE in eku


def _fingerprint(cert: x509.Certificate) -> str:
    return cert.fingerprint(hashes.SHA256()).hex()


#Readable names of the distinguished name attributes ("common_name", "organization_identifier"...),
#from the NameOID constants. An unknown attribute keeps its dotted OID.
_NAME_ATTRIBUTES: dict[str, str] = {
    oid.dotted_string: name.lower()
    for name, oid in vars(NameOID).items() if isinstance(oid, x509.ObjectIdentifier)
}


def _name_attributes(name: x509.Name) -> list[dict[str, str]]:
    """
    :return: the attributes of a distinguished name, most general first (C, O... CN), as
        ``{"name", "oid", "value"}``
    """
    return [
        {"name": _NAME_ATTRIBUTES.get(attr.oid.dotted_string, attr.oid.dotted_string),
         "oid": attr.oid.dotted_string,
         "value": attr.value if isinstance(attr.value, str) else attr.value.hex()}
        for attr in name
    ]


def _key_algorithm(cert: x509.Certificate) -> str:
    public_key = cert.public_key()
    if isinstance(public_key, rsa.RSAPublicKey):
        return f"RSA-{public_key.key_size}"
    if isinstance(public_key, ec.EllipticCurvePublicKey):
        return f"EC-{public_key.curve.name}"
    return type(public_key).__name__


def _key_material(cert: x509.Certificate, chain: list[x509.Certificate], private_der: bytes | None) -> KeyMaterial:
    public_key = cert.public_key()
    algo = _key_algorithm(cert)
    pem = b"".join(c.public_bytes(serialization.Encoding.PEM) for c in [cert] + chain).decode("ascii")
    return KeyMaterial(
        protocol="smime",
        fingerprint=_fingerprint(cert),
        emails=_cert_emails(cert),
        public_data=pem,
        private_data=private_der,
        not_before=cert.not_valid_before_utc,
        not_after=cert.not_valid_after_utc,
        can_encrypt=isinstance(public_key, rsa.RSAPublicKey),
        metadata={
            "subject": cert.subject.rfc4514_string(),
            "issuer": cert.issuer.rfc4514_string(),
            "serial": format(cert.serial_number, "x"),
            "algo": algo,
            "not_before": int(cert.not_valid_before_utc.timestamp()),
            "email_protection": _check_email_protection(cert),
        },
    )


def _load_chain(public_data: str) -> tuple[x509.Certificate, list[x509.Certificate]]:
    certs = x509.load_pem_x509_certificates(public_data.encode("ascii"))
    return certs[0], certs[1:]


@lru_cache(maxsize=1)
def _system_ca() -> tuple[x509.Certificate, ...]:
    """
    :return: the system CA bundle, read once per worker
    """
    paths = ssl.get_default_verify_paths()
    cafile = paths.cafile or paths.openssl_cafile
    try:
        with open(cafile, "rb") as f:
            return tuple(x509.load_pem_x509_certificates(f.read()))
    except (OSError, ValueError, TypeError) as e:
        logger_mail_server.warning("S/MIME: can't read the system CA bundle %s: %s", cafile, e)
        return ()


@lru_cache(maxsize=32)
def _trust_store(anchors: tuple[str, ...], use_system_ca: bool) -> x509_verification.Store | None:
    """
    Build the trust store once per worker and per set of anchors (a domain setting).

    :return: the store, or None if there is no trusted CA at all
    """
    certs: list[x509.Certificate] = list(_system_ca()) if use_system_ca else []
    for pem in anchors:
        try:
            certs += x509.load_pem_x509_certificates(pem.encode("ascii"))
        except ValueError as e:
            logger_mail_server.warning("S/MIME: invalid trust anchor ignored: %s", e)
    return x509_verification.Store(certs) if certs else None


def _check_pkcs12_cost(data: bytes) -> None:
    """
    Refuse a PKCS#12 file whose key derivation would cost too much CPU, before deriving anything.

    :raises CryptoError: "bad_file" if not a PKCS#12, "unsupported" if too many iterations
    """
    try:
        pfx = asn1_pkcs12.Pfx.load(data)
        iterations: list[int] = []
        mac_data = pfx["mac_data"]
        if mac_data.native is not None:
            iterations.append(int(mac_data["iterations"].native))
        for content_info in pfx.authenticated_safe:
            if content_info["content_type"].native == "encrypted_data":
                algo = content_info["content"]["encrypted_content_info"]["content_encryption_algorithm"]
                iterations.append(_algo_iterations(algo))
            elif content_info["content_type"].native == "data":
                for bag in asn1_pkcs12.SafeContents.load(content_info["content"].native):
                    if bag["bag_id"].native == "pkcs8_shrouded_key_bag":
                        iterations.append(_algo_iterations(bag["bag_value"]["encryption_algorithm"]))
    except (ValueError, TypeError, KeyError, AttributeError) as e:
        raise CryptoError("bad_file", f"not a PKCS#12 file: {e}") from e
    if any(i > MAX_PKCS12_ITERATIONS for i in iterations):
        raise CryptoError("unsupported", f"too many key derivation iterations ({max(iterations)})")


def _algo_iterations(algo: Any) -> int:
    """
    :return: number of KDF iterations of a PBES1/PBES2/PKCS#12 encryption algorithm (0 if unknown)
    """
    params = algo["parameters"]
    if algo["algorithm"].native == "pbes2":
        return int(params["key_derivation_func"]["parameters"]["iteration_count"].native)
    try:
        return int(params["iterations"].native)
    except (KeyError, TypeError, ValueError):
        return 0


class ProviderSmime(MailCryptoProvider):
    """
    S/MIME provider.
    """
    protocol = "smime"

    #########
    # KEYS  #
    #########

    def load_own_key(self, data: bytes, password: str) -> KeyMaterial:
        _check_pkcs12_cost(data)
        try:
            key, cert, additional = pkcs12.load_key_and_certificates(data, password.encode("utf-8") if password else None)
        except ValueError as e:
            raise CryptoError("bad_password", "invalid password or file") from e
        except UnsupportedAlgorithm as e:
            raise CryptoError("unsupported", str(e)) from e
        if key is None or cert is None:
            raise CryptoError("bad_file", "the file has no private key or no certificate")
        if not isinstance(key, (rsa.RSAPrivateKey, ec.EllipticCurvePrivateKey)):
            raise CryptoError("unsupported", "only RSA and EC keys are supported")
        private_der = key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        return _key_material(cert, list(additional or []), private_der)

    def load_public_key(self, data: bytes) -> KeyMaterial:
        try:
            if b"-----BEGIN" in data:
                certs = x509.load_pem_x509_certificates(data)
            else:
                certs = [x509.load_der_x509_certificate(data)]
        except ValueError as e:
            raise CryptoError("bad_file", f"not a certificate: {e}") from e
        # The end-entity certificate is the one with an email address
        leaf = next((c for c in certs if _cert_emails(c)), certs[0])
        return _key_material(leaf, [c for c in certs if c is not leaf], None)

    #########
    # SEND  #
    #########

    def sign(self, inner: bytes, key: KeyMaterial) -> bytes:
        if key.private_data is None:
            raise CryptoError("no_private_key")
        cert, chain = _load_chain(key.public_data)
        private_key = serialization.load_der_private_key(key.private_data, password=None)
        if not isinstance(private_key, (rsa.RSAPrivateKey, ec.EllipticCurvePrivateKey)):
            raise CryptoError("unsupported", "only RSA and EC keys are supported")
        builder = pkcs7.PKCS7SignatureBuilder().set_data(inner).add_signer(cert, private_key, hashes.SHA256())
        for intermediate in chain:
            builder = builder.add_certificate(intermediate)
        der = builder.sign(serialization.Encoding.DER, [pkcs7.PKCS7Options.DetachedSignature, pkcs7.PKCS7Options.Binary])
        signature_part = build_leaf({
            "Content-Type": 'application/pkcs7-signature; name="smime.p7s"',
            "Content-Transfer-Encoding": "base64",
            "Content-Disposition": 'attachment; filename="smime.p7s"',
            "Content-Description": "S/MIME Cryptographic Signature",
        }, b64_lines(der))
        return build_multipart("multipart/signed",
                               {"protocol": "application/pkcs7-signature", "micalg": "sha-256"},
                               [inner, signature_part],
                               "This is an S/MIME signed message")

    def encrypt(self, inner: bytes, recipients: list[KeyMaterial], signer: KeyMaterial | None = None) -> bytes:
        if signer is not None:
            # No combined format in S/MIME: sign, then encrypt the signed entity
            inner = self.sign(inner, signer)
        builder = pkcs7.PKCS7EnvelopeBuilder().set_data(inner).set_content_encryption_algorithm(algorithms.AES256)
        for recipient in recipients:
            cert, _ = _load_chain(recipient.public_data)
            if not isinstance(cert.public_key(), rsa.RSAPublicKey):
                raise CryptoError("unsupported", f"S/MIME encryption needs an RSA certificate ({recipient.fingerprint})")
            builder = builder.add_recipient(cert)
        der = builder.encrypt(serialization.Encoding.DER, [pkcs7.PKCS7Options.Binary])
        return build_leaf({
            "MIME-Version": "1.0",
            "Content-Type": 'application/pkcs7-mime; smime-type=enveloped-data; name="smime.p7m"',
            "Content-Transfer-Encoding": "base64",
            "Content-Disposition": 'attachment; filename="smime.p7m"',
            "Content-Description": "S/MIME Encrypted Message",
        }, b64_lines(der))

    #########
    # READ  #
    #########

    def detect(self, msg: Message) -> str | None:
        content_type = msg.get_content_type()
        if content_type == "multipart/signed":
            protocol = str(msg.get_param("protocol", "") or "").lower()
            return LAYER_SIGNED if protocol in _SIGNATURE_CT else None
        if content_type in _MIME_CT:
            smime_type = str(msg.get_param("smime-type", "") or "").lower()
            if smime_type == "signed-data":
                return LAYER_SIGNED_OPAQUE
            # enveloped-data, authEnveloped-data, or missing parameter (old clients, *.p7m)
            return LAYER_ENCRYPTED
        return None

    def decrypt(self, msg: Message, own_keys: list[KeyMaterial], max_size: int, ctx: VerifyContext) -> DecryptResult:
        der = msg.get_payload(decode=True)
        if not isinstance(der, bytes) or not der:
            raise CryptoError(DECRYPT_MALFORMED, "empty pkcs7-mime part")
        if len(der) > max_size:
            raise CryptoError(DECRYPT_TOO_LARGE)
        try:
            content_info = asn1_cms.ContentInfo.load(der)
            if content_info["content_type"].native != "enveloped_data":
                # e.g. authenticated_enveloped_data (AES-GCM), not readable by cryptography yet
                logger_mail_server.info("S/MIME: unsupported encrypted content type %s", content_info["content_type"].native)
                raise CryptoError(DECRYPT_MALFORMED, "unsupported CMS content type")
            recipient_ids = []
            for recipient_info in list(content_info["content"]["recipient_infos"])[:MAX_CMS_ENTRIES]:
                if recipient_info.name != "ktri":
                    continue
                rid = recipient_info.chosen["rid"]
                if rid.name == "issuer_and_serial_number":
                    recipient_ids.append((rid.chosen["issuer"].dump(), rid.chosen["serial_number"].native))
        except (ValueError, TypeError, KeyError) as e:
            raise CryptoError(DECRYPT_MALFORMED, f"invalid CMS structure: {e}") from e

        # Only the keys designated by the RecipientInfos are tried
        for key in own_keys:
            if key.private_data is None:
                continue
            cert, _ = _load_chain(key.public_data)
            if (cert.issuer.public_bytes(), cert.serial_number) not in recipient_ids:
                continue
            private_key = serialization.load_der_private_key(key.private_data, password=None)
            if not isinstance(private_key, rsa.RSAPrivateKey):
                continue
            try:
                content = pkcs7.pkcs7_decrypt_der(der, cert, private_key, [])
            except ValueError as e:
                raise CryptoError(DECRYPT_MALFORMED, f"decryption failed: {e}") from e
            if len(content) > 2 * max_size:
                raise CryptoError(DECRYPT_TOO_LARGE)
            return DecryptResult(content=to_crlf(content))
        raise CryptoError(DECRYPT_NO_KEY)

    def verify(self, msg: Message, raw: bytes, ctx: VerifyContext) -> tuple[SignatureResult, bytes]:
        if self.detect(msg) == LAYER_SIGNED_OPAQUE:
            der = msg.get_payload(decode=True)
            if not isinstance(der, bytes):
                raise CryptoError(DECRYPT_MALFORMED, "empty signed-data")
            return self._verify_cms(der, None, ctx)

        boundary = msg.get_boundary()
        if not boundary:
            raise CryptoError(DECRYPT_MALFORMED, "multipart/signed without boundary")
        parts = split_multipart(to_crlf(raw), boundary)
        if len(parts) != 2:
            raise CryptoError(DECRYPT_MALFORMED, "multipart/signed must have 2 parts")
        signature = message_from_bytes(parts[1], policy=policy.default).get_payload(decode=True)
        if not isinstance(signature, bytes):
            raise CryptoError(DECRYPT_MALFORMED, "empty signature part")
        return self._verify_cms(signature, parts[0], ctx)

    def _verify_cms(self, der: bytes, content: bytes | None, ctx: VerifyContext) -> tuple[SignatureResult, bytes]:
        """
        Verify a CMS SignedData.

        :param der: the SignedData
        :param content: the detached content, or None if it is inside the SignedData (opaque)
        :return: the result and the signed content
        """
        try:
            content_info = asn1_cms.ContentInfo.load(der)
            if content_info["content_type"].native != "signed_data":
                raise CryptoError(DECRYPT_MALFORMED, "not a CMS SignedData")
            signed_data = content_info["content"]
            if content is None:
                content = signed_data["encap_content_info"]["content"].native
                if not isinstance(content, bytes):
                    raise CryptoError(DECRYPT_MALFORMED, "opaque signature without content")
                content = to_crlf(content)
            certs = [x509.load_der_x509_certificate(c.chosen.dump())
                     for c in list(signed_data["certificates"] or [])[:MAX_CMS_ENTRIES] if c.name == "certificate"]
            signer_infos = list(signed_data["signer_infos"])
        except (ValueError, TypeError, KeyError) as e:
            raise CryptoError(DECRYPT_MALFORMED, f"invalid CMS structure: {e}") from e
        if not signer_infos or len(signer_infos) > MAX_CMS_ENTRIES:
            return SignatureResult(status=SIG_INVALID, reason="signer_count"), content

        # Every signer must be valid, the result describes the first one
        results = [self._verify_signer_info(si, certs, content, ctx) for si in signer_infos]
        worst = next((r for r in results if r.status != SIG_VALID), results[0])
        return worst, content

    def describe_certificate(self, data: bytes) -> dict[str, Any]:
        try:
            cert = x509.load_der_x509_certificate(data)
        except ValueError as e:
            raise CryptoError("bad_file", str(e)) from e
        return {
            "emails": _cert_emails(cert),
            "name": _cert_name(cert),
            "subject": _name_attributes(cert.subject),
            "issuer": _name_attributes(cert.issuer),
            "serial_number": format(cert.serial_number, "x"),
            "not_before": cert.not_valid_before_utc.isoformat(),
            "not_after": cert.not_valid_after_utc.isoformat(),
            "fingerprint": _fingerprint(cert),
            "key_algorithm": _key_algorithm(cert),
            "user_ids": [],
            "revoked": None,
        }

    def _verify_signer_info(self, signer_info: Any, certs: list[x509.Certificate], content: bytes, ctx: VerifyContext) -> SignatureResult:
        sid = signer_info["sid"]
        cert: x509.Certificate | None = None
        if sid.name == "issuer_and_serial_number":
            issuer, serial = sid.chosen["issuer"].dump(), sid.chosen["serial_number"].native
            cert = next((c for c in certs if c.issuer.public_bytes() == issuer and c.serial_number == serial), None)
        else:
            ski = sid.chosen.native
            for candidate in certs:
                try:
                    if candidate.extensions.get_extension_for_class(x509.SubjectKeyIdentifier).value.digest == ski:
                        cert = candidate
                        break
                except x509.ExtensionNotFound:
                    continue
        if cert is None:
            return SignatureResult(status=SIG_UNKNOWN_KEY, reason="certificate_not_included")
        result = self._check_signer(cert, signer_info, certs, content, ctx)
        result.certificate = cert.public_bytes(serialization.Encoding.DER)
        return result

    def _check_signer(self, cert: x509.Certificate, signer_info: Any, certs: list[x509.Certificate], content: bytes,
                      ctx: VerifyContext) -> SignatureResult:
        """Check the signature of one signer whose certificate was found."""
        signer = {
            "email": (_cert_emails(cert) or [""])[0],
            "name": _cert_name(cert),
            "fingerprint": _fingerprint(cert),
            "issuer": cert.issuer.rfc4514_string(),
            "not_after": cert.not_valid_after_utc.isoformat(),
        }
        digest_name = signer_info["digest_algorithm"]["algorithm"].native
        if digest_name in _WEAK_DIGESTS:
            return SignatureResult(status=SIG_INVALID, signer=signer, reason="weak_algorithm")
        if digest_name not in _DIGESTS:
            return SignatureResult(status=SIG_INVALID, signer=signer, reason="unsupported_algorithm")
        hash_algo = _DIGESTS[digest_name]()

        signed_at: str | None = None
        signed_attrs = signer_info["signed_attrs"]
        if signed_attrs.native:
            message_digest = None
            for attr in signed_attrs:
                attr_type = attr["type"].native
                if attr_type == "message_digest":
                    message_digest = attr["values"][0].native
                elif attr_type == "signing_time":
                    signed_at = attr["values"][0].native.isoformat()
            if message_digest != hashlib.new(digest_name, content).digest():
                return SignatureResult(status=SIG_INVALID, signer=signer, signed_at=signed_at, reason="digest_mismatch")
            # The signature covers the DER of the attributes with a SET tag, not the [0] IMPLICIT tag
            to_verify = b"\x31" + signed_attrs.dump()[1:]
        else:
            to_verify = content

        try:
            self._verify_signature_value(cert, signer_info, to_verify, hash_algo)
        except (InvalidSignature, CryptoError, ValueError, UnsupportedAlgorithm):
            return SignatureResult(status=SIG_INVALID, signer=signer, signed_at=signed_at, reason="bad_signature")

        # The reference date is the reception date (set by the server), never signingTime (set by the sender)
        reference = ctx.reference_date
        if not cert.not_valid_before_utc <= reference <= cert.not_valid_after_utc:
            return SignatureResult(status=SIG_EXPIRED, signer=signer, signed_at=signed_at)
        if datetime.now(timezone.utc) > cert.not_valid_after_utc:
            signer["expired_since"] = cert.not_valid_after_utc.isoformat()

        if not _check_email_protection(cert):
            return SignatureResult(status=SIG_INVALID, signer=signer, signed_at=signed_at, reason="no_email_protection")
        if not self._is_trusted(cert, certs, ctx):
            return SignatureResult(status=SIG_UNTRUSTED, signer=signer, signed_at=signed_at)
        if ctx.from_email not in _cert_emails(cert):
            return SignatureResult(status=SIG_SENDER_MISMATCH, signer=signer, signed_at=signed_at)
        return SignatureResult(status=SIG_VALID, signer=signer, signed_at=signed_at)

    @staticmethod
    def _verify_signature_value(cert: x509.Certificate, signer_info: Any, to_verify: bytes, hash_algo: hashes.HashAlgorithm) -> None:
        """
        :raises InvalidSignature: the signature is wrong
        :raises CryptoError: algorithm not supported
        """
        public_key = cert.public_key()
        signature = signer_info["signature"].native
        signature_algo = signer_info["signature_algorithm"].signature_algo
        if isinstance(public_key, rsa.RSAPublicKey):
            if signature_algo == "rsassa_pss":
                pss_params = signer_info["signature_algorithm"]["parameters"]
                pss_hash = _DIGESTS.get(pss_params["hash_algorithm"]["algorithm"].native)
                if pss_hash is None:
                    raise CryptoError("unsupported", "PSS hash")
                public_key.verify(signature, to_verify,
                                  padding.PSS(mgf=padding.MGF1(pss_hash()), salt_length=int(pss_params["salt_length"].native)),
                                  pss_hash())
            elif signature_algo == "rsassa_pkcs1v15":
                public_key.verify(signature, to_verify, padding.PKCS1v15(), hash_algo)
            else:
                raise CryptoError("unsupported", f"signature algorithm {signature_algo}")
        elif isinstance(public_key, ec.EllipticCurvePublicKey) and signature_algo == "ecdsa":
            public_key.verify(signature, to_verify, ec.ECDSA(hash_algo))
        else:
            raise CryptoError("unsupported", f"signature algorithm {signature_algo}")

    @staticmethod
    def _is_trusted(cert: x509.Certificate, certs: list[x509.Certificate], ctx: VerifyContext) -> bool:
        """
        Check the certificate chain against the domain trust anchors (and the system CAs).
        """
        store = _trust_store(tuple(ctx.trust_anchors), ctx.use_system_ca)
        if store is None:
            return False
        # The client verifier asks for clientAuth by default: S/MIME needs emailProtection instead,
        # checked by _check_email_protection, so the EKU is not enforced here.
        ee_policy = x509_verification.ExtensionPolicy.webpki_defaults_ee().may_be_present(
            x509.ExtendedKeyUsage, x509_verification.Criticality.AGNOSTIC, None)
        verifier = (x509_verification.PolicyBuilder().store(store).time(ctx.reference_date)
                    .extension_policies(ca_policy=x509_verification.ExtensionPolicy.webpki_defaults_ca(), ee_policy=ee_policy)
                    .build_client_verifier())
        try:
            verifier.verify(cert, [c for c in certs if c is not cert])
        except x509_verification.VerificationError as e:
            logger_mail_server.info("S/MIME: untrusted chain for %s: %s", _fingerprint(cert), e)
            return False
        return True
