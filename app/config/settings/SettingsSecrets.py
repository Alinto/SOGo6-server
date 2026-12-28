"""
Encryption of the secret settings (is_secret of the SogoSchema) stored in the database.

Only ModuleAdminConfig uses it, just before writing and just after reading: the rest of the code
always sees plain values.

A stored secret is ``enc:`` followed by the value of encrypt_bytes. The prefix tells an encrypted value
from a plain one written by a version of SOGo that did not encrypt them.
"""
from __future__ import annotations
from typing import Any, Callable, Type
from functools import lru_cache

from app.config.settings.SogoSchema import SogoSchema
from app.utils.errors import ERROR_CONFIG_ERROR
from app.utils.exceptions import RequestException, UnreadableSecretException
from app.utils.logger.logger import logger
from app.utils.maths.crypto_utils import HKDF_INFO_SETTINGS, decrypt_bytes, encrypt_bytes

ENCRYPTED_PREFIX = "enc:"

GetSchemas = Callable[[], list[Type[SogoSchema]]]


@lru_cache(maxsize=None)
def _get_secret_names(get_schemas: GetSchemas) -> tuple[tuple[str, bool, tuple[str, ...]], ...]:
    """
    Return where the secrets are: (subparent, is_duplicable, names of the secrets).
    Computed once, the settings are read on every request
    """
    return tuple((schema.subparent, schema.is_duplicable, tuple(sorted(schema.is_secret)))
                 for schema in get_schemas() if schema.is_secret)


def _transform_secrets(settings: dict, get_schemas: GetSchemas, transform: Callable[[str, str, str, str | None], str]) -> dict:
    """
    Return the settings with transform(value, subparent, name, uid) applied to each secret. The uid is the one
    of the block for the duplicable settings (e.g. the user sources), else None.
    The given settings are not modified, only the changed levels are copied.
    """
    result = settings
    for subparent, is_duplicable, names in _get_secret_names(get_schemas):
        category = settings.get(subparent)
        if not isinstance(category, dict):
            continue
        blocks: dict[Any, Any] = category if is_duplicable else {None: category}
        new_blocks: dict[Any, dict] = {}
        for uid, block in blocks.items():
            if not isinstance(block, dict):
                continue
            changes = {name: transform(block[name], subparent, name, uid) for name in names
                       if isinstance(block.get(name), str) and block[name]}
            if changes:
                new_blocks[uid] = {**block, **changes}
        if new_blocks:
            if result is settings:
                result = dict(settings)
            result[subparent] = {**category, **new_blocks} if is_duplicable else new_blocks[None]
    return result


def _get_aad(subparent: str, name: str) -> bytes:
    """
    Associated data: an encrypted value can only be read as the setting it was written for
    """
    return f"{subparent}\x00{name}".encode("utf-8")


def encrypt_secrets(settings: dict, get_schemas: GetSchemas, aes_key: str) -> dict:
    """
    Return a copy of the settings with their secrets encrypted. A secret already encrypted is kept as is.

    :param settings: settings, full or partial (diff of a domain)
    :type settings: dict
    :param get_schemas: function returning the schemas of these settings
    :type get_schemas: GetSchemas
    :param aes_key: SOGO_AES_ENC_KEY of the process settings
    :type aes_key: str
    :raises RequestException: SOGO_AES_ENC_KEY is not set or too short
    :return: the settings to store
    :rtype: dict
    """
    def _encrypt(value: str, subparent: str, name: str, _uid: str | None) -> str:
        if value.startswith(ENCRYPTED_PREFIX):
            return value
        return ENCRYPTED_PREFIX + encrypt_bytes(value.encode("utf-8"), _get_aad(subparent, name), aes_key, HKDF_INFO_SETTINGS)

    return _transform_secrets(settings, get_schemas, _encrypt)


def reencrypt_secrets(settings: dict, get_schemas: GetSchemas, reencrypt: Callable[[str, bytes, str], str]) -> dict:
    """
    Return a copy of the settings with reencrypt(value, associated data, path of the setting) applied to the secrets.
    A secret stored in plain is kept as is.

    :param settings: settings read from the database, full or partial (diff of a domain)
    :type settings: dict
    :param get_schemas: function returning the schemas of these settings
    :type get_schemas: GetSchemas
    :param reencrypt: function changing the key of a value, made by encrypt_bytes with HKDF_INFO_SETTINGS.
                      It returns an empty string to empty the setting
    :type reencrypt: Callable[[str, bytes, str], str]
    :return: the settings to store
    :rtype: dict
    """
    def _reencrypt(value: str, subparent: str, name: str, uid: str | None) -> str:
        if not value.startswith(ENCRYPTED_PREFIX):
            return value
        path = ".".join(part for part in (subparent, uid, name) if part)
        new_value = reencrypt(value[len(ENCRYPTED_PREFIX):], _get_aad(subparent, name), path)
        return ENCRYPTED_PREFIX + new_value if new_value else ""

    return _transform_secrets(settings, get_schemas, _reencrypt)


def decrypt_secrets(settings: dict, get_schemas: GetSchemas, aes_key: str, keep_unreadable: bool = False) -> dict:
    """
    Return a copy of the settings with their secrets in plain. A secret stored in plain is kept as is.

    :param settings: settings read from the database, full or partial (diff of a domain)
    :type settings: dict
    :param get_schemas: function returning the schemas of these settings
    :type get_schemas: GetSchemas
    :param aes_key: SOGO_AES_ENC_KEY of the process settings
    :type aes_key: str
    :param keep_unreadable: leave a secret that can't be decrypted encrypted instead of raising
    :type keep_unreadable: bool
    :raises UnreadableSecretException: a secret can't be decrypted
    :return: the settings to use
    :rtype: dict
    """
    def _decrypt(value: str, subparent: str, name: str, _uid: str | None) -> str:
        if not value.startswith(ENCRYPTED_PREFIX):
            return value
        try:
            return decrypt_bytes(value[len(ENCRYPTED_PREFIX):], _get_aad(subparent, name), aes_key, HKDF_INFO_SETTINGS).decode("utf-8")
        except RequestException as e:
            logger.error("Cannot decrypt the setting %s of %s. Has SOGO_AES_ENC_KEY changed? "
                         "Put the previous key back or set this setting again with the admin API", name, subparent)
            if keep_unreadable:
                return value
            raise UnreadableSecretException(f"Cannot decrypt the setting {name}", ERROR_CONFIG_ERROR) from e

    return _transform_secrets(settings, get_schemas, _decrypt)
