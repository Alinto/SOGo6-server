"""
Utility module for AES-256-GCM encryption/decryption of the sensitive data stored in the database
"""
import os
import base64
from functools import lru_cache
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from app.utils.errors import ERROR_CONFIG_ERROR, ERROR_INVALID_ENCRYPTED_DATA
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger

# Every value is encrypted with AES-256-GCM, which detects a tampered value or a wrong key. The key is derived by
# HKDF from SOGO_AES_ENC_KEY, a different one per usage. Associated data bind a value to its place (row or setting):
# copied somewhere else (e.g. a private key into the row of another user), it can't be decrypted.

BYTES_ENC_VERSION = "v1"
BYTES_ENC_KID = "0" #Id of the master key, to allow a future rotation without breaking old values
# One HKDF info per usage, so each has its own key. Changing a value makes the stored data unreadable
HKDF_INFO_MAIL_KEYS = b"sogo6-mail-keys"
HKDF_INFO_SETTINGS = b"sogo6-settings"
HKDF_INFO_PASSWORDS = b"sogo6-passwords"

_AAD_EXTERNAL_ACCOUNT = b"external_account"


@lru_cache(maxsize=16)
def _get_bytes_encryption_key(aes_key: str, kid: str = BYTES_ENC_KID, info: bytes = HKDF_INFO_MAIL_KEYS) -> bytes:
    """
    Derive the AES-256-GCM key from SOGO_AES_ENC_KEY with HKDF-SHA256.

    HKDF is applied to the raw value of the setting, whatever its format and length.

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


def encrypt_password(password: str, aes_key: str) -> str:
    """
    Encrypt the password of an external account

    :param password: Plain text password
    :type password: str
    :param aes_key: SOGO_AES_ENC_KEY of the process settings
    :type aes_key: str
    :raises RequestException: SOGO_AES_ENC_KEY is not set or too short
    :return: the encrypted password, see encrypt_bytes. Empty if the password is
    :rtype: str
    """
    if not password:
        return ""
    return encrypt_bytes(password.encode("utf-8"), _AAD_EXTERNAL_ACCOUNT, aes_key, HKDF_INFO_PASSWORDS)


def decrypt_password(encrypted_password: str, aes_key: str, account_id: str | None = None) -> str:
    """
    Decrypt the password of an external account

    :param encrypted_password: value returned by encrypt_password
    :type encrypted_password: str
    :param aes_key: SOGO_AES_ENC_KEY of the process settings
    :type aes_key: str
    :param account_id: Optional identifier of the account being decrypted, used for logging
    :type account_id: str | None
    :raises RequestException: the value is altered or was encrypted with another key
    :return: Plain text password
    :rtype: str
    """
    if not encrypted_password:
        return ""
    try:
        return decrypt_bytes(encrypted_password, _AAD_EXTERNAL_ACCOUNT, aes_key, HKDF_INFO_PASSWORDS).decode("utf-8")
    except RequestException:
        logger.error("Cannot decrypt the password of the external account %s", account_id or "")
        raise
