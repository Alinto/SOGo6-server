"""
Orchestration of the mail signature / encryption.

* Sending: :meth:`ModuleMailCrypto.protect` signs and/or encrypts the MIME body built by
  ModuleMailOutgoing, before the RFC 5322 headers are added on the outer envelope.
* Reading: :meth:`ModuleMailCrypto.open_message` is the single entry point used by every path that
  shows the content of a mail (detail, attachment, reply, edit). It decrypts and verifies the layers
  at the root of the message and returns the message to display plus a ``crypto`` block.

Reading rules (EFAIL, partial signatures): only the root of the message (or of the previous layer)
is decrypted / verified, at most MAX_LAYERS layers. A signed or encrypted part nested in another
multipart is never decrypted nor reported as a valid signature.
"""
from __future__ import annotations

import ssl
import time
from datetime import datetime, timezone
from email import message_from_bytes, policy
from email.message import EmailMessage, Message
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, cast

from app.module.common_module import get_sogo6_database
from app.module.mail.crypto.MailCryptoProvider import (
    CryptoError, VerifyContext, DECRYPT_MALFORMED, DECRYPT_NO_KEY, DECRYPT_TOO_LARGE,
    LAYER_ENCRYPTED, SIG_PARTIAL, SIG_VALID,
)
from app.module.mail.crypto.ModuleMailKeys import PROTOCOL_PGP, PROTOCOL_SMIME, PROTOCOLS, PROVIDERS, ModuleMailKeys
from app.module.mail.crypto.mimeUtils import get_all_emails, get_from_email, normalize_email, to_crlf
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_mail_server

if TYPE_CHECKING:
    from app.auth.User import User
    from app.config.settings.DomainSettings import MailSettingsObj
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.manager.db.ClientSQL import ClientSQL
    from app.module.mail.crypto.MailCryptoProvider import KeyMaterial, MailCryptoProvider, SignatureResult


MAX_LAYERS = 3

_NESTED_SIGNATURE_CT = {"application/pkcs7-signature", "application/x-pkcs7-signature", "application/pgp-signature"}
_NESTED_ENCRYPTED_CT = {"application/pkcs7-mime", "application/x-pkcs7-mime", "multipart/encrypted"}


class MissingRecipientKeysException(RequestException):
    """
    Raised when some recipients of an encrypted mail have no usable key. ``emails`` lists them all.
    """
    def __init__(self, emails: list[str]) -> None:
        super().__init__(f"{err.ERROR_CRYPTO_MISSING_RECIPIENT_KEYS.m}: {', '.join(emails)}", error=err.ERROR_CRYPTO_MISSING_RECIPIENT_KEYS)
        self.emails = emails


@dataclass
class ProtectedMail:
    """
    A signed and/or encrypted mail, ready to get its RFC 5322 headers.

    ``copies``: (message, envelope recipients) to send. One copy for every recipient when signed only
    (empty recipient list: those of the headers); when encrypted, one copy per recipient, encrypted
    for that recipient only, so the Bcc recipients stay hidden.
    ``sent_copy``: the message to save in Sent (encrypted for the sender only when encrypted).
    """
    copies: list[tuple[EmailMessage, list[str]]]
    sent_copy: EmailMessage


def _parse(raw: bytes) -> EmailMessage:
    return cast(EmailMessage, message_from_bytes(raw, _class=EmailMessage, policy=policy.default))  # type: ignore[arg-type]


def _copy_envelope_headers(outer: Message, inner: EmailMessage) -> EmailMessage:
    """
    The decrypted / signed entity only has MIME headers: copy the RFC 5322 headers of the outer
    message (From, To, Subject, Date...) so the mail is displayed as usual.
    """
    for name, value in outer.items():
        lower = name.lower()
        if lower.startswith("content-") or lower == "mime-version" or name in inner:
            continue
        inner[name] = value
    return inner


def _empty_message(outer: Message) -> EmailMessage:
    """A message with the headers of *outer* and no content (encrypted mail we can't read)."""
    return _copy_envelope_headers(outer, EmailMessage())


class ModuleMailCrypto:
    """
    Sign / encrypt outgoing mails, decrypt / verify received ones.
    """

    def __init__(self, user: User, mail_settings: MailSettingsObj, process_setting: ProcessSetting | None,
                 is_email_visible: Callable[[str], bool] | None = None) -> None:
        """
        :param is_email_visible: tells if an address is the one of a user this user can see, see ModuleMailKeys.
            Needed by the paths that encrypt (sending, recipient lookup).
        """
        self.user = user
        self.mail_settings = mail_settings
        self._process_setting = process_setting
        self._is_email_visible = is_email_visible
        self._db: ClientSQL | None = None
        self._keys: ModuleMailKeys | None = None

    @property
    def keys(self) -> ModuleMailKeys:
        """Key storage, the database is only opened when a key is needed."""
        if self._keys is None:
            if self._process_setting is None:
                raise RequestException("No database for the mail keys", error=err.ERROR_CRYPTO_OPERATION_FAILED)
            self._db = get_sogo6_database(self._process_setting)
            self._db.connect()
            self._keys = ModuleMailKeys(self._db, self.user, self._process_setting.SOGO_AES_ENC_KEY, self._is_email_visible)
        return self._keys

    def is_enabled(self, protocol: str) -> bool:
        """
        :return: True if the domain allows to import keys and to send mails with this protocol
        """
        if protocol == PROTOCOL_SMIME:
            return self.mail_settings.SOGO_D_MAIL_SMIME_ENABLED
        if protocol == PROTOCOL_PGP:
            return self.mail_settings.SOGO_D_MAIL_PGP_ENABLED
        return False

    def check_enabled(self, protocol: str) -> None:
        """
        :raises RequestException: 403 if the protocol is disabled for the domain
        """
        if not self.is_enabled(protocol):
            raise RequestException(err.ERROR_CRYPTO_DISABLED.m, error=err.ERROR_CRYPTO_DISABLED)

    ###########
    # SENDING #
    ###########

    def _account_options(self, account_id: str) -> dict[str, Any] | None:
        """
        Default options of an account ("always sign" / "always encrypt"), stored in its ``certificates`` field:
        ``{"smime": {"always_sign": bool, "always_encrypt": bool}, "pgp": {...}}``

        :return: options like the ``crypto`` field of a send request, or None
        """
        if account_id == cs.DEFAULT_IDENTITY_KEY_VALUE:
            certificates = self.user.profile.main_account.get("certificates") or {}
        else:
            certificates = ((self.user.profile.external_accounts or {}).get(account_id) or {}).get("certificates") or {}
        for protocol in PROTOCOLS:
            options = certificates.get(protocol)
            if isinstance(options, dict) and (options.get("always_sign") or options.get("always_encrypt")):
                return {"protocol": protocol, "sign": bool(options.get("always_sign")), "encrypt": bool(options.get("always_encrypt"))}
        return None

    def resolve_options(self, account_id: str, mail_data: dict) -> dict[str, Any] | None:
        """
        :return: the crypto options of a send request (``crypto`` field, else the account defaults),
            None if the mail is neither signed nor encrypted
        """
        options = mail_data.get("crypto")
        if options is None:
            options = self._account_options(account_id)
        if not options or not (options.get("sign") or options.get("encrypt")):
            return None
        return options

    def protect(self, account_id: str, mail_data: dict, body: EmailMessage) -> ProtectedMail | None:
        """
        Sign and/or encrypt the body of an outgoing mail.

        Encrypted mail (as SOGo 5): one copy per recipient (To, Cc and Bcc), encrypted for that recipient
        only, so no recipient sees the keys of the others (Bcc stay hidden); the copy saved in Sent is
        encrypted for the sender only. Every copy is built before anything is sent.

        :param body: MIME body (contents + attachments), without the RFC 5322 headers
        :return: the messages to send and to save, or None if the mail is neither signed nor encrypted
        :raises RequestException: protocol disabled, too large, no own key (or one that can't encrypt)
        :raises MissingRecipientKeysException: some recipients have no key (nothing is sent)
        """
        options = self.resolve_options(account_id, mail_data)
        if options is None:
            return None
        protocol: str = options.get("protocol") or PROTOCOL_SMIME
        do_sign, do_encrypt = bool(options.get("sign")), bool(options.get("encrypt"))
        self.check_enabled(protocol)

        # Serialize once in canonical form (CRLF): these exact bytes are signed / encrypted
        inner = body.as_bytes(policy=policy.SMTP)
        if len(inner) > self.mail_settings.SOGO_D_MAIL_CRYPTO_MAX_MESSAGE_SIZE:
            raise RequestException(err.ERROR_CRYPTO_MESSAGE_TOO_LARGE.m, error=err.ERROR_CRYPTO_MESSAGE_TOO_LARGE)

        from_email = normalize_email(mail_data.get("from_addr", ""))
        own_key = self.keys.get_signing_key(protocol, account_id, from_email)
        if own_key is None:
            raise RequestException(err.ERROR_CRYPTO_NO_OWN_KEY.m, error=err.ERROR_CRYPTO_NO_OWN_KEY)

        if do_encrypt and not own_key.can_encrypt:
            # The copy in Sent is encrypted for the sender: its key must allow it
            raise RequestException(f"{err.ERROR_CRYPTO_KEY_UNSUPPORTED.m}: own key can't encrypt", error=err.ERROR_CRYPTO_KEY_UNSUPPORTED)

        provider = PROVIDERS[protocol]
        start = time.monotonic()
        try:
            if not do_encrypt:
                signed = _parse(provider.sign(inner, own_key))
                protected = ProtectedMail(copies=[(signed, [])], sent_copy=signed)
            else:
                protected = self._encrypt_per_recipient(provider, mail_data, inner, own_key, do_sign)
        except CryptoError as e:
            logger_mail_server.error("Mail crypto failed: uid=%s protocol=%s reason=%s", self.user.uid, protocol, e)
            error = err.ERROR_CRYPTO_KEY_UNSUPPORTED if e.reason == "unsupported" else err.ERROR_CRYPTO_OPERATION_FAILED
            raise RequestException(f"{error.m}: {e}", error=error) from e
        logger_mail_server.info("Mail crypto: uid=%s protocol=%s sign=%s encrypt=%s copies=%d size=%d duration_ms=%d",
                                self.user.uid, protocol, do_sign, do_encrypt, len(protected.copies), len(inner),
                                (time.monotonic() - start) * 1000)
        return protected

    def _encrypt_per_recipient(self, provider: MailCryptoProvider, mail_data: dict, inner: bytes,
                               own_key: KeyMaterial, do_sign: bool) -> ProtectedMail:
        """
        One copy per recipient, encrypted for it only, and the Sent copy encrypted for the sender.

        :raises MissingRecipientKeysException: some recipients have no key
        :raises CryptoError: a key can't be used
        """
        recipients = get_all_emails(list(mail_data.get("to") or []) + list(mail_data.get("cc") or [])
                                    + list(mail_data.get("bcc") or []))
        found = self.keys.get_public_keys_for(provider.protocol, recipients)
        missing = [e for e, keys in found.items() if not keys]
        if missing:
            raise MissingRecipientKeysException(missing)

        if do_sign and provider.protocol == PROTOCOL_SMIME:
            # S/MIME has no combined format: sign once, then encrypt the signed entity for each recipient
            payload, signer = provider.sign(inner, own_key), None
        else:
            # OpenPGP: the signature goes inside each encrypted message (RFC 3156 §6.2)
            payload, signer = inner, (own_key if do_sign else None)
        copies = [(_parse(provider.encrypt(payload, [keys[0]], signer=signer)), [email_addr])
                  for email_addr, keys in found.items()]
        return ProtectedMail(copies=copies, sent_copy=_parse(provider.encrypt(payload, [own_key], signer=signer)))

    ###########
    # READING #
    ###########

    def _detect(self, msg: Message) -> tuple[MailCryptoProvider, str] | None:
        for provider in PROVIDERS.values():
            layer = provider.detect(msg)
            if layer is not None:
                return provider, layer
        return None

    def _verify_context(self, protocol: str, from_email: str, reference_date: datetime) -> VerifyContext:
        sender_keys = []
        if protocol == PROTOCOL_PGP and from_email:
            # A PGP signature does not carry its key: use the known keys of the sender
            sender_keys = self.keys.get_public_keys_for(PROTOCOL_PGP, [from_email], for_encryption=False).get(from_email, [])
        return VerifyContext(
            from_email=from_email,
            reference_date=reference_date,
            trust_anchors=list(self.mail_settings.SOGO_D_MAIL_SMIME_TRUST_ANCHORS or []),
            use_system_ca=self.mail_settings.SOGO_D_MAIL_SMIME_USE_SYSTEM_CA,
            sender_keys=sender_keys,
        )

    @staticmethod
    def _nested_crypto(msg: Message) -> dict[str, Any] | None:
        """
        Signed or encrypted parts that are not at the root: never trusted, never decrypted.
        """
        signed = encrypted = False
        for part in msg.walk():
            if part is msg:
                continue
            content_type = part.get_content_type()
            signed = signed or content_type in _NESTED_SIGNATURE_CT
            encrypted = encrypted or content_type in _NESTED_ENCRYPTED_CT
        if not signed and not encrypted:
            return None
        info = _new_info(None)
        if encrypted:
            info.update(encrypted=True, decrypted=False, decrypt_error=DECRYPT_MALFORMED)
        if signed:
            info.update(signed=True, signature={"status": SIG_PARTIAL, "signer": {}, "signed_at": None, "reason": None})
        return info

    @staticmethod
    def has_crypto(msg: Message) -> bool:
        """
        Cheap check on an already parsed message: is there anything signed or encrypted in it?
        Lets the reading skip open_message (and a second parse) for the usual mails.
        """
        return any(part.get_content_type() in _NESTED_SIGNATURE_CT | _NESTED_ENCRYPTED_CT | {"multipart/signed"}
                   for part in msg.walk())

    def open_message(self, raw: bytes, internal_date: datetime | None = None,
                     collect: bool = False) -> tuple[EmailMessage, dict[str, Any] | None]:
        """
        Decrypt and verify a received message.

        :param raw: the message as stored on the mail server
        :param internal_date: reception date given by the mail server (reference to check the signer
            validity, never the date given by the sender), default now
        :param collect: save the certificate of a valid S/MIME signature as a correspondent key (SOGo 5
            rule: valid means a trusted chain and a certificate issued for the From address). Only when
            the user reads the mail, not for the other paths (reply, attachment...).
        :return: (message to display, crypto block or None if the mail is neither signed nor encrypted)
        """
        message, info, result = self._open(raw, internal_date)
        # The status of info, not of result: a nested signature lowers it to partial
        if (collect and info is not None and info["protocol"] == PROTOCOL_SMIME and result is not None
                and (info.get("signature") or {}).get("status") == SIG_VALID and result.certificate is not None
                and self.is_enabled(PROTOCOL_SMIME)):
            self.keys.collect_smime_certificate(ssl.DER_cert_to_PEM_cert(result.certificate).encode("ascii"),
                                                get_from_email(message))
        return message, info

    def describe_signer(self, raw: bytes, internal_date: datetime | None = None) -> dict[str, Any] | None:
        """
        Describe the signer of a received message, from its certificate (S/MIME) or known key (PGP).
        An encrypted message is decrypted (in memory only) to reach the signature inside.

        :param raw: the message as stored on the mail server
        :param internal_date: reception date given by the mail server (see open_message)
        :return: protocol, signature status and the certificate details (see MailSignerSchema),
            None if the message has no signer certificate (not signed, unknown PGP key, certificate
            not included, nested signature only...)
        """
        _, info, result = self._open(raw, internal_date)
        if info is None or result is None or result.certificate is None or not info.get("signature"):
            return None
        try:
            certificate = PROVIDERS[info["protocol"]].describe_certificate(result.certificate)
        except CryptoError as e:
            logger_mail_server.warning("Signer certificate unreadable: uid=%s protocol=%s: %s", self.user.uid, info["protocol"], e)
            return None
        signature = info["signature"]
        return {
            "protocol": info["protocol"],
            "status": signature["status"],
            "signed_at": signature["signed_at"],
            "reason": signature["reason"],
            "certificate": certificate,
        }

    def signer_certificate(self, raw: bytes, internal_date: datetime | None = None) -> tuple[bytes, str] | None:
        """
        S/MIME signer certificate of a received message, to save it (e.g. to encrypt mails to the sender).
        A PGP signature does not hold the key of its signer: nothing to give back.

        :param raw: the message as stored on the mail server
        :param internal_date: reception date given by the mail server (see open_message)
        :return: (certificate as PEM, signer email or "" if the certificate has none),
            None if the message has no S/MIME signer certificate
        """
        _, info, result = self._open(raw, internal_date)
        if info is None or info.get("protocol") != PROTOCOL_SMIME or result is None or result.certificate is None:
            return None
        return ssl.DER_cert_to_PEM_cert(result.certificate).encode("ascii"), result.signer.get("email") or ""

    def _open(self, raw: bytes, internal_date: datetime | None) -> tuple[EmailMessage, dict[str, Any] | None, SignatureResult | None]:
        """
        :return: open_message result + the signature result of the last signed layer (with its certificate)
        """
        outer = _parse(raw)
        detected = self._detect(outer)
        signature_result: SignatureResult | None = None
        if detected is None:
            return outer, self._nested_crypto(outer), None

        from_email = get_from_email(outer)
        reference_date = internal_date or datetime.now(timezone.utc)
        max_size = self.mail_settings.SOGO_D_MAIL_CRYPTO_MAX_MESSAGE_SIZE
        info = _new_info(detected[0].protocol)
        current: EmailMessage = outer
        current_raw = to_crlf(raw)

        for _ in range(MAX_LAYERS):
            if detected is None:
                break
            provider, layer = detected
            ctx = self._verify_context(provider.protocol, from_email, reference_date)
            try:
                if layer == LAYER_ENCRYPTED:
                    info["encrypted"] = True
                    if len(current_raw) > max_size:
                        raise CryptoError(DECRYPT_TOO_LARGE)
                    decrypted = provider.decrypt(current, self.keys.get_own_keys(provider.protocol), max_size, ctx)
                    info["decrypted"] = True
                    current_raw = decrypted.content
                    if decrypted.signature is not None:
                        info["signed"] = True
                        info["signature"] = decrypted.signature.to_dict()
                        signature_result = decrypted.signature
                else:
                    info["signed"] = True
                    result, current_raw = provider.verify(current, current_raw, ctx)
                    info["signature"] = result.to_dict()
                    signature_result = result
                    if result.status != SIG_VALID:
                        logger_mail_server.info("Mail signature not valid: uid=%s protocol=%s status=%s fingerprint=%s",
                                                self.user.uid, provider.protocol, result.status, result.signer.get("fingerprint"))
            except CryptoError as e:
                if layer == LAYER_ENCRYPTED:
                    level = logger_mail_server.info if e.reason == DECRYPT_NO_KEY else logger_mail_server.warning
                    level("Mail decryption failed: uid=%s protocol=%s reason=%s", self.user.uid, provider.protocol, e)
                    info["decrypted"] = False
                    info["decrypt_error"] = e.reason
                    return _empty_message(outer), info, None
                logger_mail_server.warning("Mail signature unreadable: uid=%s protocol=%s: %s", self.user.uid, provider.protocol, e)
                info["signature"] = {"status": "invalid", "signer": {}, "signed_at": None, "reason": e.reason}
                signature_result = None
                break
            current = _parse(current_raw)
            detected = self._detect(current)

        # Signed or encrypted parts below the last layer only weaken the result
        nested = self._nested_crypto(current)
        if nested is not None and nested.get("signature") and info.get("signature", {}).get("status") == SIG_VALID:
            info["signature"]["status"] = SIG_PARTIAL
        return _copy_envelope_headers(outer, current), info, signature_result


def _new_info(protocol: str | None) -> dict[str, Any]:
    return {
        "protocol": protocol,
        "encrypted": False,
        "decrypted": None,
        "decrypt_error": None,
        "signed": False,
        "signature": None,
    }
