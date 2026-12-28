"""
Check and change of SOGO_AES_ENC_KEY
"""
from copy import deepcopy
from unittest.mock import MagicMock

import pytest

from app.config.db import tables as tbl
from app.config.settings.DomainSettings import get_all_domain_schemas
from app.config.settings.SettingsSecrets import decrypt_secrets, encrypt_secrets
from app.module.admin import ModuleEncryptionKey as module_file
from app.module.admin.ModuleEncryptionKey import ModuleEncryptionKey
from app.module.mail.crypto.ModuleMailKeys import get_private_data_aad
from app.utils import errors as err
from app.utils.db.Condition import EqualCondition, IsNotNullCondition
from app.utils.exceptions import RequestException
from app.utils.maths.crypto_utils import create_key_check, decrypt_bytes, decrypt_password, encrypt_bytes, encrypt_password

OLD = "old-key-0123456789abcdef"
NEW = "new-key-0123456789abcdef"
OTHER = "other-key-0123456789abcdef"
SETTINGS = {"USER_SOURCE": {"ldap1": {"US_LDAP_BIND_DN_PWD": "ldap-pwd", "US_LDAP_BIND_DN": "cn=admin"}}}


class FakeDatabase:
    """In-memory tables: rows are dict column name -> value"""

    def __init__(self):
        self.rows = {table.name: [] for table in (tbl.TABLE_SETTINGS, tbl.TABLE_DOMAIN, tbl.TABLE_USER, tbl.TABLE_MAIL_KEYS)}
        self.fail_after = None
        self.unreadable_table = None

    def connect_if_needed(self):
        pass

    def close(self):
        pass

    def _find(self, table_name, condition):
        for row in self.rows[table_name]:
            if isinstance(condition, IsNotNullCondition):
                if row.get(condition.param_name) is not None:
                    yield row
            else:
                assert isinstance(condition, EqualCondition)
                if row.get(condition.param_name) == condition.param_value:
                    yield row

    def select_from_table(self, table, columns, condition, offset=0, limit=0, sort_by=None, strict=False):
        assert strict, "a failed query would look like an empty table"
        if table.name == self.unreadable_table:
            raise RequestException(error=err.ERROR_DB_QUERY_FAILED)
        rows = list(self._find(table.name, condition))
        if sort_by:
            rows.sort(key=lambda row: row[sort_by])
        rows = rows[offset:offset + limit] if limit else rows[offset:]
        return iter([tuple(deepcopy(row.get(column.name)) for column in columns) for row in rows])

    def update_in_table(self, table_name, column_tuple, values_list, condition):
        if self.fail_after is not None:
            if self.fail_after == 0:
                return 0 #The clients log the error and return 0
            self.fail_after -= 1
        rows = list(self._find(table_name, condition))
        assert len(rows) == 1
        rows[0].update(zip(column_tuple, deepcopy(values_list)))
        return 1

    def delete_row_in_table(self, table_name, condition, expected_row=0):
        rows = list(self._find(table_name, condition))
        assert len(rows) == expected_row
        if self.fail_after == 0:
            return 0 #The clients log the error and return 0
        if self.fail_after:
            self.fail_after -= 1
        self.rows[table_name].remove(rows[0])
        return 1


def _mail_key(owner, key_hash):
    aad = get_private_data_aad(owner, key_hash, "pgp")
    return {"hash": key_hash, "owner": owner, "protocol": "pgp", "private_data": encrypt_bytes(b"private", aad, OLD)}


@pytest.fixture
def database(monkeypatch):
    fake = FakeDatabase()
    stored = encrypt_secrets(SETTINGS, get_all_domain_schemas, OLD)
    fake.rows[tbl.TABLE_SETTINGS.name] = [{"settings_unique": 1, "settings_key_check": create_key_check(OLD),
                                           "settings_system": {}, "settings_domain_default": stored}]
    fake.rows[tbl.TABLE_DOMAIN.name] = [{"domain_name": "a.org", "domain_settings": stored},
                                        {"domain_name": "b.org", "domain_settings": {}}]
    fake.rows[tbl.TABLE_USER.name] = [
        {"uid": f"user{i}", "external_accounts": {"acc": {"mail_server": {"password": encrypt_password(f"imap{i}", OLD)},
                                                          "mail_outgoing": {"password": encrypt_password(f"smtp{i}", OLD)}}}}
        for i in range(5)] + [{"uid": "none", "external_accounts": None}, {"uid": "empty", "external_accounts": {}},
                              {"uid": "nopwd", "external_accounts": {"acc": {"mail_server": {"password": ""}}}}]
    fake.rows[tbl.TABLE_MAIL_KEYS.name] = [_mail_key("user1", "h1"), _mail_key("user2", "h2"),
                                           {"hash": "h3", "owner": "user1", "protocol": "pgp", "private_data": None}]
    monkeypatch.setattr(module_file, "get_sogo6_database", lambda _: fake)
    monkeypatch.setattr(module_file, "BATCH_SIZE", 2)
    return fake


def _module(key):
    return ModuleEncryptionKey(MagicMock(SOGO_AES_ENC_KEY=key))


def _assert_everything_readable(database, key):
    for row, column in ((database.rows[tbl.TABLE_SETTINGS.name][0], "settings_domain_default"),
                        (database.rows[tbl.TABLE_DOMAIN.name][0], "domain_settings")):
        assert decrypt_secrets(row[column], get_all_domain_schemas, key) == SETTINGS
    for i in range(5):
        account = database.rows[tbl.TABLE_USER.name][i]["external_accounts"]["acc"]
        assert decrypt_password(account["mail_server"]["password"], key) == f"imap{i}"
        assert decrypt_password(account["mail_outgoing"]["password"], key) == f"smtp{i}"
    for row in database.rows[tbl.TABLE_MAIL_KEYS.name][:2]:
        assert decrypt_bytes(row["private_data"], get_private_data_aad(row["owner"], row["hash"], "pgp"), key) == b"private"


def test_is_key_valid(database):
    assert _module(OLD).is_key_valid() is True
    assert _module(NEW).is_key_valid() is False


def test_is_key_valid_not_configured(database):
    database.rows[tbl.TABLE_SETTINGS.name] = []
    assert _module(NEW).is_key_valid() is True


def test_is_key_valid_stores_a_missing_check(database):
    database.rows[tbl.TABLE_SETTINGS.name][0]["settings_key_check"] = None
    assert _module(OLD).is_key_valid() is True
    assert _module(NEW).is_key_valid() is False


def test_change_key(database):
    #2 settings, 5 users with 2 passwords, 2 mail keys
    assert _module(NEW).change_key(OLD) == {"converted": 14, "unreadable": 0}
    _assert_everything_readable(database, NEW)
    assert _module(NEW).is_key_valid() is True
    assert _module(OLD).is_key_valid() is False


@pytest.mark.parametrize("fail_after", range(10))
def test_change_key_interrupted_then_run_again(database, fail_after):
    """10 updates: settings, domain, 5 users, 2 mail keys, key check. The check is the last one"""
    database.fail_after = fail_after
    with pytest.raises(RequestException) as exc:
        _module(NEW).change_key(OLD)
    assert exc.value.error is err.ERROR_DB_QUERY_FAILED
    assert _module(NEW).is_key_valid() is False
    database.fail_after = None
    assert _module(NEW).change_key(OLD)["unreadable"] == 0
    _assert_everything_readable(database, NEW)
    assert _module(NEW).is_key_valid() is True


@pytest.mark.parametrize("table", [tbl.TABLE_DOMAIN, tbl.TABLE_USER, tbl.TABLE_MAIL_KEYS])
def test_change_key_stops_if_a_table_cannot_be_read(database, table):
    """Otherwise its values would be lost: the key check would tell that everything is converted"""
    database.unreadable_table = table.name
    with pytest.raises(RequestException):
        _module(NEW).change_key(OLD)
    assert database.rows[tbl.TABLE_SETTINGS.name][0]["settings_key_check"]
    assert _module(NEW).is_key_valid() is False
    database.unreadable_table = None
    _module(NEW).change_key(OLD)
    _assert_everything_readable(database, NEW)


def test_is_key_valid_database_error(database):
    database.unreadable_table = tbl.TABLE_SETTINGS.name
    with pytest.raises(RequestException):
        _module(OLD).is_key_valid()


@pytest.mark.parametrize("key, old_key, error", [(NEW, OTHER, err.ERROR_ENCRYPTION_KEY_WRONG_OLD),
                                                 (OLD, OLD, err.ERROR_ENCRYPTION_KEY_UNCHANGED),
                                                 (OLD, OTHER, err.ERROR_ENCRYPTION_KEY_UNCHANGED)])
def test_change_key_refused(database, key, old_key, error):
    before = deepcopy(database.rows)
    with pytest.raises(RequestException) as exc:
        _module(key).change_key(old_key)
    assert exc.value.error is error
    assert database.rows == before


def test_change_key_not_configured(database):
    database.rows[tbl.TABLE_SETTINGS.name] = []
    with pytest.raises(RequestException) as exc:
        _module(NEW).change_key(OLD)
    assert exc.value.error is err.ERROR_SOGO_INIT


def test_change_key_keeps_unreadable_values(database):
    unreadable = encrypt_password("lost", OTHER)
    database.rows[tbl.TABLE_USER.name][0]["external_accounts"]["acc"]["mail_server"]["password"] = unreadable
    assert _module(NEW).change_key(OLD) == {"converted": 13, "unreadable": 1}
    assert database.rows[tbl.TABLE_USER.name][0]["external_accounts"]["acc"]["mail_server"]["password"] == unreadable
    assert _module(NEW).is_key_valid() is True


SECRET_PATH = "USER_SOURCE.ldap1.US_LDAP_BIND_DN_PWD"


def _assert_reset(database):
    emptied = {"USER_SOURCE": {"ldap1": {"US_LDAP_BIND_DN_PWD": "", "US_LDAP_BIND_DN": "cn=admin"}}}
    assert database.rows[tbl.TABLE_SETTINGS.name][0]["settings_domain_default"] == emptied
    assert database.rows[tbl.TABLE_DOMAIN.name][0]["domain_settings"] == emptied
    for row in database.rows[tbl.TABLE_USER.name][:5]:
        assert row["external_accounts"] == {"acc": {"mail_server": {"password": ""}, "mail_outgoing": {"password": ""}}}
    #The contact key, without private part, is kept
    assert [row["hash"] for row in database.rows[tbl.TABLE_MAIL_KEYS.name]] == ["h3"]
    assert _module(NEW).is_key_valid() is True


def test_reset(database):
    #More keys than a batch: none is skipped when the others are deleted
    database.rows[tbl.TABLE_MAIL_KEYS.name] += [_mail_key("user3", f"k{i}") for i in range(5)]
    ret = _module(NEW).reset(confirm=True)
    assert ret["is_reset"] is True
    assert ret["settings"] == [{"domain": None, "setting": SECRET_PATH}, {"domain": "a.org", "setting": SECRET_PATH}]
    assert len(ret["external_accounts"]) == 10
    assert ret["external_accounts"][0] == {"uid": "user0", "account_id": "acc", "server": "mail_server"}
    assert [key["uid"] for key in ret["mail_keys"]] == ["user1", "user2"] + ["user3"] * 5
    _assert_reset(database)


def test_reset_not_confirmed(database):
    before = deepcopy(database.rows)
    ret = _module(NEW).reset(confirm=False)
    assert ret["is_reset"] is False
    assert [len(ret[kind]) for kind in ("settings", "external_accounts", "mail_keys")] == [2, 10, 2]
    assert database.rows == before


@pytest.mark.parametrize("fail_after", range(10))
def test_reset_interrupted_then_run_again(database, fail_after):
    database.fail_after = fail_after
    with pytest.raises(RequestException):
        _module(NEW).reset(confirm=True)
    assert _module(NEW).is_key_valid() is False
    database.fail_after = None
    _module(NEW).reset(confirm=True)
    _assert_reset(database)


def test_reset_keeps_what_the_current_key_can_read(database):
    """E.g. a change of key was interrupted, then the old key was lost"""
    database.fail_after = 4 #settings, domain, 2 users
    with pytest.raises(RequestException):
        _module(NEW).change_key(OLD)
    database.fail_after = None
    ret = _module(NEW).reset(confirm=True)
    assert ret["settings"] == []
    assert {account["uid"] for account in ret["external_accounts"]} == {"user2", "user3", "user4"}
    assert decrypt_secrets(database.rows[tbl.TABLE_DOMAIN.name][0]["domain_settings"], get_all_domain_schemas, NEW) == SETTINGS
    password = database.rows[tbl.TABLE_USER.name][0]["external_accounts"]["acc"]["mail_server"]["password"]
    assert decrypt_password(password, NEW) == "imap0"


@pytest.mark.parametrize("key, configured, error", [(OLD, True, err.ERROR_ENCRYPTION_KEY_UNCHANGED),
                                                    (NEW, False, err.ERROR_SOGO_INIT),
                                                    ("short", True, err.ERROR_CONFIG_ERROR)])
def test_reset_refused(database, key, configured, error):
    if not configured:
        database.rows[tbl.TABLE_SETTINGS.name] = []
    before = deepcopy(database.rows)
    with pytest.raises(RequestException) as exc:
        _module(key).reset(confirm=True)
    assert exc.value.error is error
    assert database.rows == before
