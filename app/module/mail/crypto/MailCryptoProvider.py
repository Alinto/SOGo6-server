"""
Common interface of the mail signature / encryption providers (S/MIME, OpenPGP).

A provider only knows its own format: it reads keys, signs, encrypts, decrypts and verifies bytes.
The orchestration (which key to use, settings, database, IMAP) lives in ModuleMailCrypto.
Providers are stateless (no keyring on disk) so they work with several workers and instances.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from email.message import Message
from typing import Any


# Signature status, see SignatureResult.status
SIG_VALID = "valid"                     # signature correct, signer trusted, matches the sender
SIG_INVALID = "invalid"                 # signature wrong (content altered, weak algorithm...)
SIG_UNTRUSTED = "untrusted"             # signature correct but the signer is not trusted (unknown CA, unverified PGP key)
SIG_EXPIRED = "expired"                 # the signer certificate / key was not valid at the reference date
SIG_SENDER_MISMATCH = "sender_mismatch" # signature correct but the signer is not the From address
SIG_UNKNOWN_KEY = "unknown_key"         # the key of the signer is not known, can't verify
SIG_PARTIAL = "partial"                 # a signed part exists but does not cover the whole displayed content

# Decryption errors, see CryptoInfo.decrypt_error
DECRYPT_NO_KEY = "no_key"
DECRYPT_TOO_LARGE = "too_large"
DECRYPT_INTEGRITY = "integrity"
DECRYPT_MALFORMED = "malformed"

# What a provider can find at the root of a message
LAYER_SIGNED = "signed"            # multipart/signed (detached signature)
LAYER_SIGNED_OPAQUE = "opaque"     # S/MIME signed-data (signature and content in the same blob)
LAYER_ENCRYPTED = "encrypted"


class CryptoError(Exception):
    """
    Error raised by a provider. ``reason`` is one of the DECRYPT_* values or a short code.
    """
    def __init__(self, reason: str, message: str = "") -> None:
        super().__init__(message or reason)
        self.reason = reason


@dataclass
class KeyMaterial:
    """
    A key (own or of a correspondent) in a form usable by a provider.

    ``private_data`` is the decrypted private part, kept in memory only for the time of the request.
    """
    protocol: str
    fingerprint: str
    emails: list[str]
    public_data: str
    private_data: bytes | None = None
    not_before: datetime | None = None
    not_after: datetime | None = None
    can_encrypt: bool = True
    trusted: bool = False # Key considered verified (internal user, manual import, user confirmation)
    metadata: dict[str, Any] = field(default_factory=dict)

    def is_valid_at(self, when: datetime) -> bool:
        """
        Check the validity period of this key.

        :param when: reference date (aware datetime)
        :type when: datetime
        :return: True if the key is valid at this date
        :rtype: bool
        """
        if self.not_before is not None and when < self.not_before:
            return False
        if self.not_after is not None and when > self.not_after:
            return False
        return True


@dataclass
class VerifyContext:
    """
    What a provider needs to verify a signature.

    ``sender_keys`` are the known public keys for the From address (only used by PGP: an
    S/MIME signature carries its certificate).
    """
    from_email: str
    reference_date: datetime
    trust_anchors: list[str] = field(default_factory=list)
    use_system_ca: bool = True
    sender_keys: list[KeyMaterial] = field(default_factory=list)


@dataclass
class SignatureResult:
    """
    Result of a signature verification, dumped as is in the ``crypto.signature`` field of a mail.
    """
    status: str
    signer: dict[str, Any] = field(default_factory=dict)
    signed_at: str | None = None
    reason: str | None = None
    #Signer certificate (DER for S/MIME, armored public key for PGP), to describe it on demand.
    #Never in the mail detail.
    certificate: bytes | None = field(default=None, repr=False)

    def to_dict(self) -> dict[str, Any]:
        """
        :return: dict for the API (without the certificate)
        :rtype: dict[str, Any]
        """
        return {"status": self.status, "signer": self.signer, "signed_at": self.signed_at, "reason": self.reason}


@dataclass
class DecryptResult:
    """
    Result of a decryption. PGP can sign and encrypt in a single message: ``signature`` is then set.
    """
    content: bytes
    signature: SignatureResult | None = None


class MailCryptoProvider(ABC):
    """
    Interface of a mail signature / encryption technology.
    """
    protocol: str = ""

    @abstractmethod
    def load_own_key(self, data: bytes, password: str) -> KeyMaterial:
        """
        Read a private key file uploaded by a user (PKCS#12, armored secret key).

        :raises CryptoError: reason "bad_file", "bad_password" or "unsupported"
        """

    @abstractmethod
    def load_public_key(self, data: bytes) -> KeyMaterial:
        """
        Read a public key / certificate of a correspondent.

        :raises CryptoError: reason "bad_file" or "unsupported"
        """

    @abstractmethod
    def detect(self, msg: Message) -> str | None:
        """
        Tell if the root of *msg* is signed or encrypted with this technology.

        :return: one of the LAYER_* values or None
        """

    @abstractmethod
    def sign(self, inner: bytes, key: KeyMaterial) -> bytes:
        """
        Sign a canonical MIME entity (CRLF).

        :return: the multipart/signed entity, as bytes (headers + body, without RFC 5322 headers)
        """

    @abstractmethod
    def encrypt(self, inner: bytes, recipients: list[KeyMaterial], signer: KeyMaterial | None = None) -> bytes:
        """
        Encrypt a canonical MIME entity for each recipient. If *signer* is given and the technology
        allows a combined format, the signature is put inside the encryption.

        :return: the encrypted entity, as bytes (headers + body, without RFC 5322 headers)
        """

    @abstractmethod
    def decrypt(self, msg: Message, own_keys: list[KeyMaterial], max_size: int, ctx: VerifyContext) -> DecryptResult:
        """
        Decrypt the root of *msg* with one of *own_keys*.

        :raises CryptoError: reason is one of the DECRYPT_* values
        """

    @abstractmethod
    def verify(self, msg: Message, raw: bytes, ctx: VerifyContext) -> tuple[SignatureResult, bytes]:
        """
        Verify the signature at the root of *msg*. *raw* is the exact bytes of the entity
        (as received), needed because the signature covers bytes and not a parsed message.

        :return: the result and the signed content (MIME entity bytes) to display
        """

    @abstractmethod
    def describe_certificate(self, data: bytes) -> dict[str, Any]:
        """
        Describe a signer certificate (``SignatureResult.certificate``) for the user.

        :return: emails, subject / issuer attributes (S/MIME) or user ids (PGP), validity, fingerprint...
            (see MailSignerCertificateSchema)
        :raises CryptoError: reason "bad_file"
        """
