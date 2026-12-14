"""
Keys and certificates generated for the mail crypto tests: a small CA, S/MIME user certificates
(RSA, EC, expired, without emailProtection) and OpenPGP keys.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from functools import lru_cache

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

import pysequoia

from app.module.mail.crypto.MailCryptoProvider import KeyMaterial
from app.module.mail.crypto.ProviderPgp import ProviderPgp

NOW = datetime.now(timezone.utc)


class Ca:
    """A test certification authority."""

    def __init__(self, name: str = "SOGo Test CA") -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
        self.cert = (
            x509.CertificateBuilder()
            .subject_name(subject).issuer_name(subject)
            .public_key(self.key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(NOW - timedelta(days=3650)).not_valid_after(NOW + timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                         data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                         crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(self.key.public_key()), critical=False)
            .sign(self.key, hashes.SHA256())
        )

    @property
    def pem(self) -> str:
        return self.cert.public_bytes(serialization.Encoding.PEM).decode("ascii")

    def issue(self, email: str, name: str = "Test User", key_type: str = "rsa", days: int = 365,
              not_before_days: int = 1, email_protection: bool = True) -> tuple[x509.Certificate, rsa.RSAPrivateKey | ec.EllipticCurvePrivateKey]:
        """Issue an end-entity certificate for *email*."""
        key: rsa.RSAPrivateKey | ec.EllipticCurvePrivateKey
        if key_type == "rsa":
            key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        else:
            key = ec.generate_private_key(ec.SECP256R1())
        eku = [ExtendedKeyUsageOID.EMAIL_PROTECTION] if email_protection else [ExtendedKeyUsageOID.CLIENT_AUTH]
        cert = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
            .issuer_name(self.cert.subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(NOW - timedelta(days=not_before_days)).not_valid_after(NOW - timedelta(days=not_before_days) + timedelta(days=days))
            .add_extension(x509.SubjectAlternativeName([x509.RFC822Name(email)]), critical=False)
            .add_extension(x509.ExtendedKeyUsage(eku), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=True, key_encipherment=key_type == "rsa",
                                         data_encipherment=False, key_agreement=False, key_cert_sign=False,
                                         crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(self.key.public_key()), critical=False)
            .sign(self.key, hashes.SHA256())
        )
        return cert, key

    def p12(self, email: str, password: str = "secret", **kwargs) -> bytes:  # type: ignore[no-untyped-def]
        """Issue a certificate and return it as a PKCS#12 file."""
        cert, key = self.issue(email, **kwargs)
        return pkcs12.serialize_key_and_certificates(
            b"test", key, cert, [self.cert],
            serialization.BestAvailableEncryption(password.encode()) if password else serialization.NoEncryption())


@lru_cache(maxsize=1)
def get_test_ca() -> Ca:
    """One CA for the whole test session (RSA generation is slow)."""
    return Ca()


def pgp_key(name: str, email_addr: str) -> KeyMaterial:
    """A new OpenPGP key (Ed25519 + Cv25519) with its private part. SOGo does not generate keys: tests only."""
    tsk = pysequoia.Tsk.generate(user_id=f"{name} <{email_addr}>", cipher_suite=pysequoia.CipherSuite.Cv25519)
    return ProviderPgp().load_own_key(str(tsk).encode("utf-8"), "")


def pgp_armored(name: str, email_addr: str) -> bytes:
    """ASCII-armored secret key of a new OpenPGP key, as a user imports it."""
    tsk = pysequoia.Tsk.generate(user_id=f"{name} <{email_addr}>", cipher_suite=pysequoia.CipherSuite.Cv25519)
    return str(tsk).encode("utf-8")
