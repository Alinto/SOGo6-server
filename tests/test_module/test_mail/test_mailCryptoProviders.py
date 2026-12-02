"""
Tests of the S/MIME and OpenPGP providers: key import, sign / verify, encrypt / decrypt, error cases.
"""
import io
from datetime import datetime, timedelta, timezone
from email import message_from_bytes, policy
from email.generator import BytesGenerator
from email.message import EmailMessage

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.serialization import pkcs12

from app.module.mail.crypto.MailCryptoProvider import (
    CryptoError, VerifyContext, DECRYPT_NO_KEY, LAYER_ENCRYPTED, LAYER_SIGNED,
    SIG_EXPIRED, SIG_INVALID, SIG_SENDER_MISMATCH, SIG_UNKNOWN_KEY, SIG_UNTRUSTED, SIG_VALID,
)
from app.module.mail.crypto.ProviderPgp import ProviderPgp
from app.module.mail.crypto.ProviderSmime import ProviderSmime, MAX_PKCS12_ITERATIONS

from tests.test_module.test_mail.crypto_fixtures import get_test_ca

NOW = datetime.now(timezone.utc)
SMIME = ProviderSmime()
PGP = ProviderPgp()


def _inner() -> bytes:
    body = EmailMessage()
    body.set_content("Hello é\nThis is a test with a long line " + "x" * 120, cte="quoted-printable")
    body.add_attachment(b"\x00\x01binary", filename="data.bin", maintype="application", subtype="octet-stream")
    return body.as_bytes(policy=policy.SMTP)


def _parse(raw: bytes):
    return message_from_bytes(raw, policy=policy.default)


def _smime_ctx(from_email: str = "alice@example.org", anchors: list[str] | None = None, when: datetime = NOW) -> VerifyContext:
    return VerifyContext(from_email=from_email, reference_date=when,
                         trust_anchors=[get_test_ca().pem] if anchors is None else anchors, use_system_ca=False)


@pytest.fixture(scope="module")
def alice():
    return SMIME.load_own_key(get_test_ca().p12("alice@example.org"), "secret")


@pytest.fixture(scope="module")
def bob():
    return SMIME.load_own_key(get_test_ca().p12("bob@example.org"), "secret")


##########
# S/MIME #
##########

def test_smime_load_own_key(alice):
    assert alice.protocol == "smime"
    assert alice.emails == ["alice@example.org"]
    assert alice.can_encrypt is True
    assert alice.private_data is not None
    assert "BEGIN CERTIFICATE" in alice.public_data
    assert alice.public_data.count("BEGIN CERTIFICATE") == 2  # certificate + CA kept in the chain
    assert alice.metadata["email_protection"] is True


def test_smime_load_own_key_bad_password():
    with pytest.raises(CryptoError) as exc:
        SMIME.load_own_key(get_test_ca().p12("alice@example.org"), "wrong")
    assert exc.value.reason == "bad_password"


def test_smime_load_own_key_not_a_p12():
    with pytest.raises(CryptoError) as exc:
        SMIME.load_own_key(b"not a pkcs12 file", "secret")
    assert exc.value.reason == "bad_file"


def test_smime_load_own_key_without_private_key():
    cert, _ = get_test_ca().issue("alice@example.org")
    data = pkcs12.serialize_key_and_certificates(b"x", None, cert, None, serialization.BestAvailableEncryption(b"secret"))
    with pytest.raises(CryptoError) as exc:
        SMIME.load_own_key(data, "secret")
    assert exc.value.reason == "bad_file"


def test_smime_load_own_key_too_many_iterations_refused_fast():
    ca = get_test_ca()
    cert, key = ca.issue("alice@example.org")
    encryption = (serialization.PrivateFormat.PKCS12.encryption_builder()
                  .kdf_rounds(MAX_PKCS12_ITERATIONS + 1)
                  .key_cert_algorithm(pkcs12.PBES.PBESv2SHA256AndAES256CBC)
                  .hmac_hash(hashes.SHA256())
                  .build(b"secret"))
    data = pkcs12.serialize_key_and_certificates(b"x", key, cert, None, encryption)
    with pytest.raises(CryptoError) as exc:
        SMIME.load_own_key(data, "secret")
    assert exc.value.reason == "unsupported"


def test_smime_load_public_key_pem_and_der(alice):
    cert, _ = get_test_ca().issue("carol@example.org")
    pem = cert.public_bytes(serialization.Encoding.PEM)
    der = cert.public_bytes(serialization.Encoding.DER)
    assert SMIME.load_public_key(pem).emails == ["carol@example.org"]
    assert SMIME.load_public_key(der).private_data is None
    with pytest.raises(CryptoError):
        SMIME.load_public_key(b"garbage")


def test_smime_sign_verify_valid(alice):
    inner = _inner()
    signed = SMIME.sign(inner, alice)
    msg = _parse(signed)
    assert SMIME.detect(msg) == LAYER_SIGNED
    assert msg.get_param("micalg") == "sha-256"
    result, content = SMIME.verify(msg, signed, _smime_ctx())
    assert result.status == SIG_VALID
    assert result.signer["email"] == "alice@example.org"
    assert result.signer["fingerprint"] == alice.fingerprint
    assert content == inner


def test_smime_signature_survives_smtp_serialization(alice):
    """The message goes through smtplib (BytesGenerator) and IMAP APPEND: the signature must still verify."""
    signed = SMIME.sign(_inner(), alice)
    full = message_from_bytes(signed, _class=EmailMessage, policy=policy.default)
    full["From"] = "Alice <alice@example.org>"
    full["To"] = "bob@example.org"
    full["Subject"] = "A subject with accents é and a very long text " + "y" * 80
    buffer = io.BytesIO()
    BytesGenerator(buffer, policy=policy.SMTP).flatten(full)
    out = buffer.getvalue()
    assert SMIME.verify(_parse(out), out, _smime_ctx())[0].status == SIG_VALID
    # Same with the default serialization used by the IMAP APPEND (LF line endings)
    out = full.as_bytes()
    assert SMIME.verify(_parse(out), out, _smime_ctx())[0].status == SIG_VALID


def test_smime_verify_tampered(alice):
    signed = SMIME.sign(_inner(), alice)
    tampered = signed.replace(b"Hello", b"Hullo")
    assert SMIME.verify(_parse(tampered), tampered, _smime_ctx())[0].status == SIG_INVALID


def test_smime_verify_untrusted(alice):
    signed = SMIME.sign(_inner(), alice)
    assert SMIME.verify(_parse(signed), signed, _smime_ctx(anchors=[]))[0].status == SIG_UNTRUSTED


def test_smime_verify_sender_mismatch(alice):
    signed = SMIME.sign(_inner(), alice)
    assert SMIME.verify(_parse(signed), signed, _smime_ctx(from_email="mallory@example.org"))[0].status == SIG_SENDER_MISMATCH


def test_smime_verify_expired_at_reception_date(alice):
    signed = SMIME.sign(_inner(), alice)
    later = NOW + timedelta(days=800)
    assert SMIME.verify(_parse(signed), signed, _smime_ctx(when=later))[0].status == SIG_EXPIRED


def test_smime_verify_without_email_protection():
    key = SMIME.load_own_key(get_test_ca().p12("dan@example.org", email_protection=False), "secret")
    signed = SMIME.sign(_inner(), key)
    result = SMIME.verify(_parse(signed), signed, _smime_ctx(from_email="dan@example.org"))[0]
    assert result.status == SIG_INVALID
    assert result.reason == "no_email_protection"


def test_smime_ec_key_signs_but_can_not_encrypt():
    key = SMIME.load_own_key(get_test_ca().p12("erin@example.org", key_type="ec"), "secret")
    assert key.can_encrypt is False
    signed = SMIME.sign(_inner(), key)
    assert SMIME.verify(_parse(signed), signed, _smime_ctx(from_email="erin@example.org"))[0].status == SIG_VALID
    with pytest.raises(CryptoError) as exc:
        SMIME.encrypt(_inner(), [key])
    assert exc.value.reason == "unsupported"


def test_smime_encrypt_decrypt(alice, bob):
    inner = _inner()
    encrypted = SMIME.encrypt(inner, [bob, alice])
    msg = _parse(encrypted)
    assert SMIME.detect(msg) == LAYER_ENCRYPTED
    assert b"Hello" not in encrypted
    assert SMIME.decrypt(msg, [bob], 10**7, _smime_ctx()).content == inner
    # The sender can read its own copy (Sent folder)
    assert SMIME.decrypt(msg, [alice], 10**7, _smime_ctx()).content == inner


def test_smime_sign_then_encrypt(alice, bob):
    inner = _inner()
    encrypted = SMIME.encrypt(inner, [bob], signer=alice)
    decrypted = SMIME.decrypt(_parse(encrypted), [bob], 10**7, _smime_ctx()).content
    signed = _parse(decrypted)
    assert SMIME.detect(signed) == LAYER_SIGNED
    result, content = SMIME.verify(signed, decrypted, _smime_ctx())
    assert result.status == SIG_VALID
    assert content == inner


def test_smime_decrypt_without_matching_key(alice, bob):
    encrypted = SMIME.encrypt(_inner(), [bob])
    with pytest.raises(CryptoError) as exc:
        SMIME.decrypt(_parse(encrypted), [alice], 10**7, _smime_ctx())
    assert exc.value.reason == DECRYPT_NO_KEY


def test_smime_old_key_still_decrypts(bob):
    """After a renewal, the old key (still stored) reads the old mails."""
    new_bob = SMIME.load_own_key(get_test_ca().p12("bob@example.org"), "secret")
    inner = _inner()
    encrypted = SMIME.encrypt(inner, [bob])
    assert SMIME.decrypt(_parse(encrypted), [new_bob, bob], 10**7, _smime_ctx()).content == inner


def test_smime_decrypt_too_large(bob):
    encrypted = SMIME.encrypt(_inner(), [bob])
    with pytest.raises(CryptoError) as exc:
        SMIME.decrypt(_parse(encrypted), [bob], 100, _smime_ctx())
    assert exc.value.reason == "too_large"


###########
# OpenPGP #
###########

@pytest.fixture(scope="module")
def pgp_alice():
    key = PGP.generate_key("Alice", "alice@example.org")
    key.trusted = True
    return key


@pytest.fixture(scope="module")
def pgp_bob():
    return PGP.generate_key("Bob", "bob@example.org")


def _pgp_ctx(sender_keys, from_email="alice@example.org"):
    return VerifyContext(from_email=from_email, reference_date=NOW, sender_keys=sender_keys)


def _public(key):
    """Public view of a key (as stored for a correspondent)."""
    public = PGP.load_public_key(key.public_data.encode())
    public.trusted = key.trusted
    return public


def test_pgp_generate_key(pgp_alice):
    assert pgp_alice.protocol == "pgp"
    assert pgp_alice.emails == ["alice@example.org"]
    assert "BEGIN PGP PUBLIC KEY BLOCK" in pgp_alice.public_data
    assert b"PRIVATE KEY BLOCK" in pgp_alice.private_data


def test_pgp_import_own_key(pgp_alice):
    import json
    armored = json.loads(pgp_alice.private_data)["tsk"].encode()
    key = PGP.load_own_key(armored, "")
    assert key.fingerprint == pgp_alice.fingerprint
    with pytest.raises(CryptoError) as exc:
        PGP.load_own_key(b"-----BEGIN PGP PRIVATE KEY BLOCK-----\n\ngarbage\n-----END PGP PRIVATE KEY BLOCK-----", "")
    assert exc.value.reason == "bad_file"


def test_pgp_contact_key_must_be_public(pgp_alice):
    import json
    armored = json.loads(pgp_alice.private_data)["tsk"].encode()
    with pytest.raises(CryptoError):
        PGP.load_public_key(armored)


def test_pgp_sign_verify(pgp_alice):
    inner = _inner()
    signed = PGP.sign(inner, pgp_alice)
    msg = _parse(signed)
    assert PGP.detect(msg) == LAYER_SIGNED
    assert str(msg.get_param("micalg")).startswith("pgp-")
    result, content = PGP.verify(msg, signed, _pgp_ctx([_public(pgp_alice)]))
    assert result.status == SIG_VALID
    assert result.signer["fingerprint"] == pgp_alice.fingerprint
    assert content == inner


def test_pgp_verify_statuses(pgp_alice):
    signed = PGP.sign(_inner(), pgp_alice)
    msg = _parse(signed)
    untrusted = _public(pgp_alice)
    untrusted.trusted = False
    assert PGP.verify(msg, signed, _pgp_ctx([untrusted]))[0].status == SIG_UNTRUSTED
    assert PGP.verify(msg, signed, _pgp_ctx([]))[0].status == SIG_UNKNOWN_KEY
    assert PGP.verify(msg, signed, _pgp_ctx([_public(pgp_alice)], from_email="mallory@example.org"))[0].status == SIG_SENDER_MISMATCH
    tampered = signed.replace(b"Hello", b"Hullo")
    assert PGP.verify(_parse(tampered), tampered, _pgp_ctx([_public(pgp_alice)]))[0].status == SIG_INVALID


def test_pgp_encrypt_decrypt(pgp_alice, pgp_bob):
    inner = _inner()
    encrypted = PGP.encrypt(inner, [_public(pgp_bob), _public(pgp_alice)])
    msg = _parse(encrypted)
    assert PGP.detect(msg) == LAYER_ENCRYPTED
    result = PGP.decrypt(msg, [pgp_bob], 10**7, _pgp_ctx([]))
    assert result.content == inner
    assert result.signature is None  # not signed
    assert PGP.decrypt(msg, [pgp_alice], 10**7, _pgp_ctx([])).content == inner


def test_pgp_sign_and_encrypt_combined(pgp_alice, pgp_bob):
    inner = _inner()
    encrypted = PGP.encrypt(inner, [_public(pgp_bob)], signer=pgp_alice)
    result = PGP.decrypt(_parse(encrypted), [pgp_bob], 10**7, _pgp_ctx([_public(pgp_alice)]))
    assert result.content == inner
    assert result.signature is not None and result.signature.status == SIG_VALID
    # Signer unknown to the reader
    result = PGP.decrypt(_parse(encrypted), [pgp_bob], 10**7, _pgp_ctx([]))
    assert result.signature is not None and result.signature.status == SIG_UNKNOWN_KEY


def test_pgp_decrypt_without_matching_key(pgp_alice, pgp_bob):
    encrypted = PGP.encrypt(_inner(), [_public(pgp_bob)])
    with pytest.raises(CryptoError) as exc:
        PGP.decrypt(_parse(encrypted), [pgp_alice], 10**7, _pgp_ctx([]))
    assert exc.value.reason == DECRYPT_NO_KEY


def test_pgp_decrypt_too_large(pgp_bob):
    encrypted = PGP.encrypt(_inner(), [_public(pgp_bob)])
    with pytest.raises(CryptoError) as exc:
        PGP.decrypt(_parse(encrypted), [pgp_bob], 100, _pgp_ctx([]))
    assert exc.value.reason == "too_large"


def test_smime_describe_certificate_full_subject():
    """Every subject / issuer attribute is given, an unknown one with its OID."""
    from cryptography import x509
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID, ObjectIdentifier

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([
        x509.NameAttribute(NameOID.COUNTRY_NAME, "FR"),
        x509.NameAttribute(NameOID.LOCALITY_NAME, "Lyon"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Example SAS"),
        x509.NameAttribute(NameOID.ORGANIZATION_IDENTIFIER, "NTRFR-123 456 789"),
        x509.NameAttribute(ObjectIdentifier("1.2.3.4.5"), "custom"),
        x509.NameAttribute(NameOID.COMMON_NAME, "alice@example.org"),
        x509.NameAttribute(NameOID.EMAIL_ADDRESS, "alice@example.org"),
    ])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
            .serial_number(0x1F2E).not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1))
            .sign(key, hashes.SHA256()))
    described = ProviderSmime().describe_certificate(cert.public_bytes(serialization.Encoding.DER))
    assert [(a["name"], a["value"]) for a in described["subject"]] == [
        ("country_name", "FR"), ("locality_name", "Lyon"), ("organization_name", "Example SAS"),
        ("organization_identifier", "NTRFR-123 456 789"), ("1.2.3.4.5", "custom"),
        ("common_name", "alice@example.org"), ("email_address", "alice@example.org"),
    ]
    assert described["emails"] == ["alice@example.org"]
    assert described["serial_number"] == "1f2e"


def test_describe_certificate_bad_data():
    for provider in (ProviderSmime(), ProviderPgp()):
        with pytest.raises(CryptoError):
            provider.describe_certificate(b"not a certificate")
