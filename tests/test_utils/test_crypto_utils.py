"""
Unit tests for crypto_utils module (AES-256 encryption/decryption)
"""
import os
import base64
import pytest
from unittest.mock import patch

import app.utils.maths.crypto_utils as crypto_utils
from app.utils.maths.crypto_utils import (
    encrypt_password,
    decrypt_password
)


@pytest.fixture
def mock_encryption_key():
    """Fixture to provide a valid 32-byte encryption key"""
    return base64.b64encode(os.urandom(32)).decode('utf-8')


@pytest.fixture
def setup_encryption_key(mock_encryption_key):
    """Fixture to set up encryption key in environment"""
    with patch.object(crypto_utils, 'SOGO_AES_ENC_KEY', mock_encryption_key):
        yield mock_encryption_key


class TestEncryptDecryptIntegration:
    """Integration tests for encrypt and decrypt functions"""

    def test_encrypt_decrypt(self, setup_encryption_key):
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
            encrypted = encrypt_password(password)
            decrypted = decrypt_password(encrypted)
            assert decrypted == password, f"Failed for password: {password}"


class TestEncryptBytes:
    """AES-256-GCM helpers used for the private mail keys"""

    def test_round_trip(self, setup_encryption_key):
        token = crypto_utils.encrypt_bytes(b"\x00private key\xff", b"alice\x00hash\x00smime")
        assert token.startswith("v1:0:")
        assert crypto_utils.decrypt_bytes(token, b"alice\x00hash\x00smime") == b"\x00private key\xff"

    def test_random_nonce(self, setup_encryption_key):
        assert crypto_utils.encrypt_bytes(b"data", b"aad") != crypto_utils.encrypt_bytes(b"data", b"aad")

    def test_wrong_associated_data(self, setup_encryption_key):
        token = crypto_utils.encrypt_bytes(b"data", b"alice")
        with pytest.raises(crypto_utils.RequestException):
            crypto_utils.decrypt_bytes(token, b"mallory")

    def test_tampered(self, setup_encryption_key):
        token = crypto_utils.encrypt_bytes(b"data", b"aad")
        raw = bytearray(base64.b64decode(token.split(":", 2)[2]))
        raw[-1] ^= 1
        tampered = "v1:0:" + base64.b64encode(bytes(raw)).decode()
        with pytest.raises(crypto_utils.RequestException):
            crypto_utils.decrypt_bytes(tampered, b"aad")

    def test_unknown_version_or_kid(self, setup_encryption_key):
        token = crypto_utils.encrypt_bytes(b"data", b"aad")
        with pytest.raises(crypto_utils.RequestException):
            crypto_utils.decrypt_bytes("v9" + token[2:], b"aad")
        with pytest.raises(crypto_utils.RequestException):
            crypto_utils.decrypt_bytes(token.replace("v1:0:", "v1:7:"), b"aad")

    def test_key_not_set(self):
        with patch.object(crypto_utils, "SOGO_AES_ENC_KEY", None), \
             patch.object(crypto_utils.process_config, "SOGO_AES_ENC_KEY", ""):
            with pytest.raises(crypto_utils.RequestException) as exc:
                crypto_utils.encrypt_bytes(b"data", b"aad")
            assert exc.value.error is crypto_utils.ERROR_CONFIG_ERROR

    def test_key_from_process_settings(self):
        """In production the key comes from process.conf, not from the environment."""
        with patch.object(crypto_utils, "SOGO_AES_ENC_KEY", None), \
             patch.object(crypto_utils.process_config, "SOGO_AES_ENC_KEY", "a-key-from-process-conf-0123456789"):
            token = crypto_utils.encrypt_bytes(b"data", b"aad")
            assert crypto_utils.decrypt_bytes(token, b"aad") == b"data"

    def test_gcm_key_differs_from_cbc_key(self, setup_encryption_key):
        """The GCM key is derived with HKDF, never the raw master key used by encrypt_password."""
        assert crypto_utils._get_bytes_encryption_key() != crypto_utils.get_encryption_key()  # pylint: disable=protected-access
