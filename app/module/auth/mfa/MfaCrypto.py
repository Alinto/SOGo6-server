from __future__ import annotations
from typing import TYPE_CHECKING
from base64 import urlsafe_b64encode
import hashlib

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.utils import errors as err
from app.utils.exceptions import AggravatedException, BugException
from app.utils.logger.logger import logger_mfa

if TYPE_CHECKING:
    from app.config.settings.ProcessSetting import ProcessSetting


#Changing this value makes every stored MFA secret unreadable
_HKDF_INFO = b"sogo6-mfa-secret-v1"

#Warnings logged only once per process
_warned = {"no_mfa_key": False}


def _derive_fernet(key_material: str) -> Fernet:
    """
    Fernet key derived (HKDF-SHA256) from a key of the settings, with the MFA `info`
    """
    hkdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_HKDF_INFO)
    return Fernet(urlsafe_b64encode(hkdf.derive(key_material.encode("utf-8"))))


class MfaCrypto:
    """
    Encrypt/decrypt the MFA secrets stored in the database or in the cache.

    The key comes from SOGO_P_MFA_KEY, independent from SOGO_P_VOUCHER_SECRET: rotating the
    voucher secret after an incident does not make the stored secrets unreadable.
    Rotation of the MFA key: put the old key in SOGO_P_MFA_KEY_PREVIOUS (comma separated) and the
    new one in SOGO_P_MFA_KEY. New secrets are encrypted with the new key, the old ones stay readable.

    If SOGO_P_MFA_KEY is empty, the key is derived from SOGO_P_VOUCHER_SECRET (development only).
    In every case the Fernet key is derived (HKDF-SHA256) with its own `info`, so it is never
    the same key as the one used for the sessions.
    """

    def __init__(self, process_settings: ProcessSetting):
        mfa_key: str = getattr(process_settings, "SOGO_P_MFA_KEY", "") or ""
        if not mfa_key:
            mfa_key = process_settings.SOGO_P_VOUCHER_SECRET
            if not mfa_key:
                raise AggravatedException("SOGO_P_MFA_KEY and SOGO_P_VOUCHER_SECRET are empty, cannot derive the MFA key")
            if not _warned["no_mfa_key"]:
                _warned["no_mfa_key"] = True
                logger_mfa.warning("SOGO_P_MFA_KEY is not set: the MFA key is derived from SOGO_P_VOUCHER_SECRET. "
                                   "Set SOGO_P_MFA_KEY in production.")
        previous_raw: str = getattr(process_settings, "SOGO_P_MFA_KEY_PREVIOUS", "") or ""
        previous = [key.strip() for key in previous_raw.split(",") if key.strip()]
        #The first key encrypts, all of them decrypt
        self._fernet = MultiFernet([_derive_fernet(mfa_key)] + [_derive_fernet(key) for key in previous])

    def encrypt(self, clear: str) -> str:
        """
        Encrypt a string

        :param clear: value to encrypt
        :type clear: str
        :return: Fernet token
        :rtype: str
        """
        return self._fernet.encrypt(clear.encode("utf-8")).decode("utf-8")

    def decrypt(self, token: str) -> str:
        """
        Decrypt a Fernet token

        :param token: Fernet token created by encrypt()
        :type token: str
        :raises BugException: the token can't be decrypted (key changed or data corrupted)
        :return: the clear value
        :rtype: str
        """
        try:
            return self._fernet.decrypt(token.encode("utf-8")).decode("utf-8")
        except (InvalidToken, ValueError, AttributeError) as e:
            logger_mfa.error("Cannot decrypt an MFA secret. Has SOGO_P_MFA_KEY changed without keeping the old one "
                             "in SOGO_P_MFA_KEY_PREVIOUS?")
            raise BugException(err.ERROR_MFA_SECRET_UNREADABLE.m, err.ERROR_MFA_SECRET_UNREADABLE) from e

    @staticmethod
    def fingerprint(value: str) -> str:
        """
        Short, non reversible identifier of a value (e.g. an encrypted secret), usable in a cache key.

        :param value: value to fingerprint
        :type value: str
        :return: 16 hex chars
        :rtype: str
        """
        return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]
