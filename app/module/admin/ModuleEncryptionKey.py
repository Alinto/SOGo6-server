from __future__ import annotations
from typing import TYPE_CHECKING, Any, Callable, Iterator

from app.config.db import tables as tbl
from app.config.settings.SettingsSecrets import reencrypt_secrets
from app.module.admin.ModuleAdminConfig import SCHEMAS_BY_COLUMN
from app.module.common_module import get_sogo6_database
from app.module.mail.crypto.ModuleMailKeys import get_private_data_aad
from app.utils import errors as err
from app.utils.db.Condition import EqualCondition, IsNotNullCondition
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger
from app.utils.maths.crypto_utils import (AAD_EXTERNAL_ACCOUNT, HKDF_INFO_MAIL_KEYS, HKDF_INFO_PASSWORDS, HKDF_INFO_SETTINGS,
                                          create_key_check, is_key_check_valid, reencrypt_bytes)

if TYPE_CHECKING:
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.manager.db.ClientSQL import ClientSQL
    from app.utils.db.Table import Column, Table

#Number of rows read at once
BATCH_SIZE = 500

#(value, associated data, usage of the key, kind of data, description) -> new value, empty to remove it
Convert = Callable[[str, bytes, bytes, str, dict[str, Any]], str]


class ModuleEncryptionKey:
    """
    Check that SOGO_AES_ENC_KEY is the key of the encrypted data, change the key of these data, or remove them if the
    key is lost.

    Anything stored with encrypt_bytes must be handled in _convert_all, or it is lost when the key changes.
    """

    def __init__(self, process_settings: ProcessSetting) -> None:
        """
        :param process_settings: the process settings
        :type process_settings: ProcessSetting
        """
        self._db: ClientSQL = get_sogo6_database(process_settings)
        self._key: str = process_settings.SOGO_AES_ENC_KEY
        self._old_key: str = ""
        self._converted = 0
        self._unreadable = 0
        self._lost: dict[str, list[dict[str, Any]]] = {}
        self._is_read_only = False

    def close(self) -> None:
        """
        Close the connection to the database
        """
        self._db.close()

    def _get_key_check(self) -> tuple[bool, str | None]:
        """
        Return if SOGo has settings, and the stored key check
        """
        self._db.connect_if_needed()
        rows = list(self._db.select_from_table(tbl.TABLE_SETTINGS, [tbl.COL_SETTINGS_KEY_CHECK],
                                               EqualCondition(tbl.COL_SETTINGS_UNIQUE.name, 1), strict=True))
        return bool(rows), rows[0][0] if rows else None

    def _store_key_check(self) -> None:
        """
        Store the key check of the current key
        """
        self._update_row(tbl.TABLE_SETTINGS, tbl.COL_SETTINGS_UNIQUE, 1, [tbl.COL_SETTINGS_KEY_CHECK], [create_key_check(self._key)])

    def is_key_valid(self) -> bool:
        """
        Tell if SOGO_AES_ENC_KEY is the key of the encrypted data

        :raises RequestException: SOGO_AES_ENC_KEY is not set or too short, or the database can't be read
        :return: False if the key has changed. True if SOGo is not configured yet: nothing is encrypted
        :rtype: bool
        """
        is_configured, key_check = self._get_key_check()
        if not is_configured:
            return True
        if not key_check:
            #Settings stored before the key check existed
            self._store_key_check()
            return True
        return is_key_check_valid(key_check, self._key)

    def change_key(self, old_key: str) -> dict[str, int]:
        """
        Encrypt again with SOGO_AES_ENC_KEY all the data encrypted with the old key.

        Each row is saved on its own. The key check is updated last: if this is interrupted, SOGo stays blocked
        and this must be run again, the values already converted are skipped.

        :param old_key: previous value of SOGO_AES_ENC_KEY
        :type old_key: str
        :raises RequestException: SOGo is not configured, the key has not changed, the old key is wrong or a query failed
        :return: number of values converted, and of values that none of the keys can read (left as they are)
        :rtype: dict[str, int]
        """
        _, key_check = self._get_key_check()
        if not key_check:
            raise RequestException(error=err.ERROR_SOGO_INIT)
        if is_key_check_valid(key_check, self._key):
            raise RequestException(error=err.ERROR_ENCRYPTION_KEY_UNCHANGED)
        if not is_key_check_valid(key_check, old_key):
            raise RequestException(error=err.ERROR_ENCRYPTION_KEY_WRONG_OLD)

        self._old_key = old_key
        self._converted = 0
        self._unreadable = 0
        self._convert_all(self._reencrypt)
        self._store_key_check()
        logger.warning("SOGO_AES_ENC_KEY changed: %s values converted, %s unreadable. SOGo must be restarted",
                       self._converted, self._unreadable)
        return {"converted": self._converted, "unreadable": self._unreadable}

    def reset(self, confirm: bool) -> dict[str, Any]:
        """
        The key is lost: remove the data that the current SOGO_AES_ENC_KEY can't decrypt, so SOGo can start again.
        This can't be undone.

        * a secret setting is emptied. It is not removed: a domain would then use the secret of the default domain
        * the password of an external account is emptied
        * a mail key is deleted with its public part, or the other users would still encrypt mails for it

        The key check is updated last: if this is interrupted, SOGo stays blocked and this must be run again.

        :param confirm: False: only return what would be lost, nothing is changed
        :type confirm: bool
        :raises RequestException: SOGo is not configured, SOGO_AES_ENC_KEY is the key of the data or a query failed
        :return: is_reset (False if not confirmed), and what is lost: settings, external_accounts and mail_keys
        :rtype: dict[str, Any]
        """
        _, key_check = self._get_key_check()
        if not key_check:
            raise RequestException(error=err.ERROR_SOGO_INIT)
        if is_key_check_valid(key_check, self._key):
            raise RequestException(error=err.ERROR_ENCRYPTION_KEY_UNCHANGED)

        self._lost = {"settings": [], "external_accounts": [], "mail_keys": []}
        self._is_read_only = not confirm
        self._convert_all(self._clear)
        if confirm:
            self._store_key_check()
            logger.warning("SOGO_AES_ENC_KEY reset: %s settings, %s passwords of external accounts and %s mail keys lost. "
                           "SOGo must be restarted", *(len(lost) for lost in self._lost.values()))
        return {"is_reset": confirm, **self._lost}

    def _convert_all(self, convert: Convert) -> None:
        """
        Apply convert to every encrypted value. A value converted to an empty string is removed
        """
        self._convert_settings(convert, tbl.TABLE_SETTINGS, tbl.COL_SETTINGS_UNIQUE,
                               [tbl.COL_SETTINGS_SYSTEM, tbl.COL_SETTINGS_DOMAIN_DEFAULT])
        self._convert_settings(convert, tbl.TABLE_DOMAIN, tbl.COL_DOMAIN_NAME, [tbl.COL_DOMAIN_SETTINGS])
        self._convert_external_accounts(convert)
        self._convert_mail_keys(convert)

    def _reencrypt(self, value: str, aad: bytes, info: bytes, kind: str, item: dict[str, Any]) -> str:
        """
        Change the key of one value. An unreadable value is logged and returned as is
        """
        try:
            new_value = reencrypt_bytes(value, aad, self._old_key, self._key, info)
        except RequestException:
            logger.error("Change of SOGO_AES_ENC_KEY: cannot decrypt %s %s", kind, item)
            self._unreadable += 1
            return value
        if new_value != value:
            self._converted += 1
        return new_value

    def _clear(self, value: str, aad: bytes, info: bytes, kind: str, item: dict[str, Any]) -> str:
        """
        Return the value if the current key can decrypt it, else an empty string
        """
        try:
            return reencrypt_bytes(value, aad, self._key, self._key, info)
        except RequestException:
            self._lost[kind].append(item)
            if not self._is_read_only:
                logger.warning("Reset of SOGO_AES_ENC_KEY: %s lost %s", kind, item)
            return ""

    def _iterate_rows(self, table: Table, key_column: Column, columns: list[Column]) -> Iterator[tuple[Any, ...]]:
        """
        Yield (key, values...) for the rows where the last column is not NULL. Rows are read by batch and in a
        stable order, so they can be updated meanwhile
        """
        offset = 0
        while True:
            rows = list(self._db.select_from_table(table, [key_column, *columns], IsNotNullCondition(columns[-1].name),
                                                   offset=offset, limit=BATCH_SIZE, sort_by=key_column.name, strict=True))
            yield from rows
            if len(rows) < BATCH_SIZE:
                return
            offset += BATCH_SIZE

    def _update_row(self, table: Table, key_column: Column, key: Any, columns: list[Column], values: list[Any]) -> None:
        """
        Update one row. A failure must stop the change of the key: once the key check is updated, a value
        still encrypted with the old key is lost

        :raises RequestException: the row was not updated
        """
        if self._is_read_only:
            return
        updated = self._db.update_in_table(table.name, tuple(column.name for column in columns), values,
                                           EqualCondition(key_column.name, key))
        if updated != 1:
            logger.error("Cannot store the encrypted values of %s in %s, rows updated: %s", key, table.name, updated)
            raise RequestException(f"Cannot update the table {table.name}", err.ERROR_DB_QUERY_FAILED)

    def _convert_settings(self, convert: Convert, table: Table, key_column: Column, columns: list[Column]) -> None:
        """
        Secrets of the settings
        """
        for key, *stored in self._iterate_rows(table, key_column, columns):
            domain = key if table is tbl.TABLE_DOMAIN else None

            def _convert(value: str, aad: bytes, path: str, domain: str | None = domain) -> str:
                return convert(value, aad, HKDF_INFO_SETTINGS, "settings", {"domain": domain, "setting": path})

            changed = [reencrypt_secrets(value or {}, SCHEMAS_BY_COLUMN[column.name], _convert)
                       for column, value in zip(columns, stored)]
            if changed != stored:
                self._update_row(table, key_column, key, columns, changed)

    def _convert_external_accounts(self, convert: Convert) -> None:
        """
        Passwords of the external accounts of the users
        """
        columns = [tbl.COL_USER_EXTERNAL_ACCOUNTS]
        for uid, accounts in self._iterate_rows(tbl.TABLE_USER, tbl.COL_USER_UID, columns):
            has_changed = False
            for account_id, account in (accounts or {}).items():
                for part in ("mail_server", "mail_outgoing"):
                    server = account.get(part) or {}
                    if password := server.get("password"):
                        server["password"] = convert(password, AAD_EXTERNAL_ACCOUNT, HKDF_INFO_PASSWORDS, "external_accounts",
                                                     {"uid": uid, "account_id": account_id, "server": part})
                        has_changed = has_changed or server["password"] != password
            if has_changed:
                self._update_row(tbl.TABLE_USER, tbl.COL_USER_UID, uid, columns, [accounts])

    def _convert_mail_keys(self, convert: Convert) -> None:
        """
        Private keys used to sign and decrypt mails
        """
        to_delete = []
        for key_hash, owner, protocol, email, fingerprint, private_data in self._iterate_rows(
                tbl.TABLE_MAIL_KEYS, tbl.COL_HASH, [tbl.COL_MK_OWNER, tbl.COL_MK_PROTOCOL, tbl.COL_MK_EMAIL,
                                                    tbl.COL_MK_FINGERPRINT, tbl.COL_MK_PRIVATE_DATA]):
            changed = convert(private_data, get_private_data_aad(owner, key_hash, protocol), HKDF_INFO_MAIL_KEYS, "mail_keys",
                              {"uid": owner, "protocol": protocol, "email": email, "fingerprint": fingerprint})
            if not changed:
                to_delete.append(key_hash)
            elif changed != private_data:
                self._update_row(tbl.TABLE_MAIL_KEYS, tbl.COL_HASH, key_hash, [tbl.COL_MK_PRIVATE_DATA], [changed])
        if self._is_read_only:
            return
        #Once all the rows are read: a deleted row would shift the next batches
        for key_hash in to_delete:
            deleted = self._db.delete_row_in_table(tbl.TABLE_MAIL_KEYS.name, EqualCondition(tbl.COL_HASH.name, key_hash), expected_row=1)
            if deleted != 1:
                logger.error("Cannot delete the mail key %s, rows deleted: %s", key_hash, deleted)
                raise RequestException(f"Cannot delete from the table {tbl.TABLE_MAIL_KEYS.name}", err.ERROR_DB_QUERY_FAILED)
