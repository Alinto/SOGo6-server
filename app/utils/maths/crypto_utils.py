"""
Utility module for AES-256 encryption/decryption of sensitive data
"""
import os
import base64
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import padding
from app.utils.errors import ERROR_INVALID_ENCRYPTED_DATA
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger

def get_encryption_key(aes_key: str) -> bytes:
    """
    Turn the configured AES key (SOGO_AES_ENC_KEY of process.conf) into the 32 bytes AES-256 needs

    :param aes_key: base64 encoded key, or a raw string (padded / cut to 32 bytes)
    :type aes_key: str
    :return: 32 bytes key for AES-256
    :rtype: bytes
    :raises ValueError: if the key is empty
    """
    if not aes_key:
        raise ValueError("Encryption key SOGO_AES_ENC_KEY is not set")
    try:
        return base64.b64decode(aes_key)
    except Exception:
        # If it's a raw string, convert it
        return aes_key.encode('utf-8').ljust(32)[:32]


def encrypt_password(password: str, aes_key: str) -> str:
    """
    Encrypt a password using AES-256-CBC

    :param password: Plain text password
    :type password: str
    :param aes_key: SOGO_AES_ENC_KEY of the process settings
    :type aes_key: str
    :return: Base64 encoded encrypted password with IV prepended
    :rtype: str
    """
    if not password:
        return ""

    # Generate a random 16-byte IV
    iv = os.urandom(16)

    # Get encryption key
    key = get_encryption_key(aes_key)

    # Create cipher
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv), backend=default_backend())
    encryptor = cipher.encryptor()

    # PKCS7 padding to align with AES block size (128 bits = 16 bytes)
    padder = padding.PKCS7(128).padder()
    padded_data = padder.update(password.encode('utf-8')) + padder.finalize()

    # Encrypt
    encrypted = encryptor.update(padded_data) + encryptor.finalize()

    # Return IV + encrypted data in base64
    return base64.b64encode(iv + encrypted).decode('utf-8')


def decrypt_password(encrypted_password: str, aes_key: str, account_id: str | None = None) -> str:
    """
    Decrypt a password using AES-256-CBC

    :param encrypted_password: Base64 encoded encrypted password with IV prepended
    :type encrypted_password: str
    :param aes_key: SOGO_AES_ENC_KEY of the process settings
    :type aes_key: str
    :param account_id: Optional identifier of the account being decrypted, used for logging
    :type account_id: str | None
    :return: Plain text password
    :rtype: str
    """
    if not encrypted_password:
        return ""

    try:
        encrypted_data = base64.b64decode(encrypted_password, validate=True)
    except Exception as e:
        account_info = f" for account '{account_id}'" if account_id else ""
        logger.error("Failed to base64 decode encrypted password%s: %s", account_info, e)
        raise RequestException(error=ERROR_INVALID_ENCRYPTED_DATA) from e

    try:
        # Extract IV (first 16 bytes)
        iv = encrypted_data[:16]
        encrypted = encrypted_data[16:]

        # Get encryption key
        key = get_encryption_key(aes_key)

        # Create cipher
        cipher = Cipher(algorithms.AES(key), modes.CBC(iv), backend=default_backend())
        decryptor = cipher.decryptor()

        # Decrypt
        decrypted_padded = decryptor.update(encrypted) + decryptor.finalize()

        # Remove padding
        unpadder = padding.PKCS7(128).unpadder()
        decrypted = unpadder.update(decrypted_padded) + unpadder.finalize()

        return decrypted.decode('utf-8')
    except Exception as e:
        # In case of decryption error, we can log but not return the password
        raise ValueError(f"Failed to decrypt password: {e}") from e
