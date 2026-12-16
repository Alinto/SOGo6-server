"""
Unit tests for crypto_utils module (AES-256 encryption/decryption)
"""
import os
import base64
import pytest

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

    def test_decrypt_with_another_key_fails(self, aes_key):
        encrypted = encrypt_password("secret", aes_key)
        other_key = base64.b64encode(os.urandom(32)).decode('utf-8')
        try:
            decrypted = decrypt_password(encrypted, other_key)
        except ValueError:  # bad padding: the usual outcome
            return
        assert decrypted != "secret"  # padding valid by chance: garbage

    @pytest.mark.parametrize("function", [encrypt_password, decrypt_password])
    def test_empty_key_raises(self, function):
        with pytest.raises(ValueError, match="SOGO_AES_ENC_KEY is not set"):
            function("c2VjcmV0c2VjcmV0c2VjcmV0c2VjcmV0", "")
