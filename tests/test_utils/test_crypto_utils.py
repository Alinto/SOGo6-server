"""
Unit tests for crypto_utils module (AES-256 encryption/decryption)
"""
import os
import base64
import pytest

from app.utils.maths import crypto_utils
from app.utils.maths.crypto_utils import (
    encrypt_password,
    decrypt_password
)


@pytest.fixture
def aes_key():
    """A valid base64 encoded 32-byte key, as SOGO_AES_ENC_KEY holds it"""
    return base64.b64encode(os.urandom(32)).decode('utf-8')


class TestEncryptDecryptIntegration:
    """Integration tests for encrypt and decrypt functions"""

    def test_encrypt_decrypt(self, aes_key):
        """Test full encryption-decryption round trip"""
        passwords = [
            "simple",
            "Complex!P@ssw0rd#123",
            "Пароль",
            "日本語パスワード",
            "a" * 100,
            "!@#$%^&*()_+-=[]{}|;':\",./<>?",
            " leading",
            "trailing ",
            " both ",
            "middle   spaces",
            "\ttabs\t",
            "\nnewlines\n",
        ]

        for password in passwords:
            encrypted = encrypt_password(password, aes_key)
            decrypted = decrypt_password(encrypted, aes_key)
            assert decrypted == password, f"Failed for password: {password}"

    def test_empty_password(self, aes_key):
        assert encrypt_password("", aes_key) == ""
        assert decrypt_password("", aes_key) == ""

    def test_decrypt_with_another_key_fails(self, aes_key):
        encrypted = encrypt_password("secret", aes_key)
        other_key = base64.b64encode(os.urandom(32)).decode('utf-8')
        with pytest.raises(crypto_utils.RequestException):
            decrypt_password(encrypted, other_key)

    @pytest.mark.parametrize("value", ["not encrypted", "c2VjcmV0c2VjcmV0c2VjcmV0c2VjcmV0", "v1:0:####"])
    def test_decrypt_an_invalid_value_fails(self, aes_key, value):
        with pytest.raises(crypto_utils.RequestException):
            decrypt_password(value, aes_key)

    def test_empty_key_raises(self):
        with pytest.raises(crypto_utils.RequestException, match="SOGO_AES_ENC_KEY is not set"):
            encrypt_password("secret", "")


class TestEncryptBytes:
    """AES-256-GCM helpers used for the private mail keys"""

    def test_round_trip(self, aes_key):
        token = crypto_utils.encrypt_bytes(b"\x00private key\xff", b"alice\x00hash\x00smime", aes_key)
        assert token.startswith("v1:0:")
        assert crypto_utils.decrypt_bytes(token, b"alice\x00hash\x00smime", aes_key) == b"\x00private key\xff"

    def test_random_nonce(self, aes_key):
        assert crypto_utils.encrypt_bytes(b"data", b"aad", aes_key) != crypto_utils.encrypt_bytes(b"data", b"aad", aes_key)

    def test_wrong_associated_data(self, aes_key):
        token = crypto_utils.encrypt_bytes(b"data", b"alice", aes_key)
        with pytest.raises(crypto_utils.RequestException):
            crypto_utils.decrypt_bytes(token, b"mallory", aes_key)

    def test_tampered(self, aes_key):
        token = crypto_utils.encrypt_bytes(b"data", b"aad", aes_key)
        raw = bytearray(base64.b64decode(token.split(":", 2)[2]))
        raw[-1] ^= 1
        tampered = "v1:0:" + base64.b64encode(bytes(raw)).decode()
        with pytest.raises(crypto_utils.RequestException):
            crypto_utils.decrypt_bytes(tampered, b"aad", aes_key)

    def test_unknown_version_or_kid(self, aes_key):
        token = crypto_utils.encrypt_bytes(b"data", b"aad", aes_key)
        with pytest.raises(crypto_utils.RequestException):
            crypto_utils.decrypt_bytes("v9" + token[2:], b"aad", aes_key)
        with pytest.raises(crypto_utils.RequestException):
            crypto_utils.decrypt_bytes(token.replace("v1:0:", "v1:7:"), b"aad", aes_key)

    @pytest.mark.parametrize("bad_key", ["", "too-short"])
    def test_key_not_set(self, bad_key):
        with pytest.raises(crypto_utils.RequestException) as exc:
            crypto_utils.encrypt_bytes(b"data", b"aad", bad_key)
        assert exc.value.error is crypto_utils.ERROR_CONFIG_ERROR

    def test_another_key_fails(self, aes_key):
        token = crypto_utils.encrypt_bytes(b"data", b"aad", aes_key)
        with pytest.raises(crypto_utils.RequestException):
            crypto_utils.decrypt_bytes(token, b"aad", "another-key-0123456789")

    def test_one_key_per_usage(self, aes_key):
        """A value encrypted for a usage can't be read as another one"""
        token = crypto_utils.encrypt_bytes(b"data", b"aad", aes_key, crypto_utils.HKDF_INFO_SETTINGS)
        with pytest.raises(crypto_utils.RequestException):
            crypto_utils.decrypt_bytes(token, b"aad", aes_key, crypto_utils.HKDF_INFO_PASSWORDS)
