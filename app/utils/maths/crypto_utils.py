"""
Utility module for AES-256 encryption/decryption of sensitive data
"""
import os
import base64
from functools import lru_cache
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.backends import default_backend
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from app.utils.errors import ERROR_CONFIG_ERROR, ERROR_INVALID_ENCRYPTED_DATA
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


#############################################
# AES-256-GCM for binary secrets (mail keys) #
#############################################
# encrypt_password above is AES-CBC without integrity: a tampered value is not detected.
# Private mail keys and secret settings use AES-GCM with a key derived by HKDF from SOGO_AES_ENC_KEY (never the raw
# key itself, so the same bytes are not used both in CBC and GCM) and with associated data binding
# the ciphertext to its row (owner, hash, protocol): copying a private key into another user's row
# makes the decryption fail.

BYTES_ENC_VERSION = "v1"
BYTES_ENC_KID = "0" #Id of the master key, to allow a future rotation without breaking old values
# One HKDF info per usage, so each has its own key. Changing a value makes the stored data unreadable
HKDF_INFO_MAIL_KEYS = b"sogo6-mail-keys"
HKDF_INFO_SETTINGS = b"sogo6-settings"


@lru_cache(maxsize=16)
def _get_bytes_encryption_key(aes_key: str, kid: str = BYTES_ENC_KID, info: bytes = HKDF_INFO_MAIL_KEYS) -> bytes:
    """
    Derive the AES-256-GCM key from SOGO_AES_ENC_KEY with HKDF-SHA256.

    HKDF is applied to the raw value of the setting (whatever its format), so there is no
    padding or truncation like in get_encryption_key.

    :param aes_key: SOGO_AES_ENC_KEY of the process settings
    :type aes_key: str
    :param kid: id of the master key, only "0" exists for now
    :type kid: str
    :param info: usage of the key (HKDF_INFO_...)
    :type info: bytes
    :raises ValueError: the kid is unknown
    :raises RequestException: SOGO_AES_ENC_KEY is not set or too short (configuration error)
    :return: 32 bytes key
    :rtype: bytes
    """
    if kid != BYTES_ENC_KID:
        raise ValueError(f"Unknown encryption key id '{kid}'")
    if not aes_key or len(aes_key) < 16:
        logger.error("SOGO_AES_ENC_KEY is not set or too short (16 characters min)")
        raise RequestException("SOGO_AES_ENC_KEY is not set or too short", error=ERROR_CONFIG_ERROR)
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(aes_key.encode("utf-8"))


def encrypt_bytes(data: bytes, aad: bytes, aes_key: str, info: bytes = HKDF_INFO_MAIL_KEYS) -> str:
    """
    Encrypt bytes with AES-256-GCM.

    Format: ``v1:<kid>:<base64(nonce 12 bytes || ciphertext || tag)>``

    :param data: plain data
    :type data: bytes
    :param aad: associated data, must be given again to decrypt
    :type aad: bytes
    :param aes_key: SOGO_AES_ENC_KEY of the process settings
    :type aes_key: str
    :param info: usage of the key (HKDF_INFO_...)
    :type info: bytes
    :return: the encrypted string
    :rtype: str
    """
    nonce = os.urandom(12)
    encrypted = AESGCM(_get_bytes_encryption_key(aes_key, info=info)).encrypt(nonce, data, aad)
    return f"{BYTES_ENC_VERSION}:{BYTES_ENC_KID}:{base64.b64encode(nonce + encrypted).decode('ascii')}"


def decrypt_bytes(token: str, aad: bytes, aes_key: str, info: bytes = HKDF_INFO_MAIL_KEYS) -> bytes:
    """
    Decrypt a value made by encrypt_bytes.

    :param token: value returned by encrypt_bytes
    :type token: str
    :param aad: same associated data as the ones given to encrypt_bytes
    :type aad: bytes
    :param aes_key: SOGO_AES_ENC_KEY of the process settings
    :type aes_key: str
    :param info: same usage as the one given to encrypt_bytes
    :type info: bytes
    :raises RequestException: format unknown, data altered or wrong associated data
    :return: plain data
    :rtype: bytes
    """
    try:
        version, kid, b64_data = token.split(":", 2)
        if version != BYTES_ENC_VERSION:
            raise ValueError(f"Unknown format version '{version}'")
        raw = base64.b64decode(b64_data, validate=True)
        return AESGCM(_get_bytes_encryption_key(aes_key, kid, info)).decrypt(raw[:12], raw[12:], aad)
    except (ValueError, InvalidTag) as e:
        logger.error("Failed to decrypt bytes: %s", type(e).__name__)
        raise RequestException(error=ERROR_INVALID_ENCRYPTED_DATA) from e
