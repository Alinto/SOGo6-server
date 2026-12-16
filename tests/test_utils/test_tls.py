"""
Tests for app.utils.tls
"""
import datetime
import ssl

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from app.utils import constants as cs
from app.utils.tls import create_ssl_context


@pytest.fixture(name="ca_file")
def fixture_ca_file(tmp_path) -> str:
    """Write a self-signed CA certificate (PEM) and return its path"""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "SOGo test CA")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    path = tmp_path / "ca.pem"
    path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return str(path)


def test_trusted_verifies_cert_and_hostname():
    context = create_ssl_context(cs.CERT_TRUSTED)
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True


def test_trusted_with_ca_path_trusts_only_that_bundle(ca_file):
    """With a CA path, the context holds that CA only (not the system CAs)"""
    context = create_ssl_context(cs.CERT_TRUSTED, ca_file)
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    assert context.cert_store_stats()["x509_ca"] == 1


def test_trusted_with_missing_ca_path_raises():
    with pytest.raises(FileNotFoundError):
        create_ssl_context(cs.CERT_TRUSTED, "/nonexistent/ca.pem")


@pytest.mark.parametrize("check_cert", [cs.CERT_NONE, cs.CERT_LEGACY])
def test_none_and_legacy_do_not_verify(check_cert):
    context = create_ssl_context(check_cert, "/ignored/ca.pem")
    assert context.verify_mode == ssl.CERT_NONE
    assert context.check_hostname is False


def test_unknown_policy_raises():
    with pytest.raises(ValueError):
        create_ssl_context("whatever")
