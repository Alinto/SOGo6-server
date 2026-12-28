"""
ModuleAdminConfig: the secrets are encrypted in the database and plain everywhere else
"""
from copy import deepcopy
from unittest.mock import MagicMock

import pytest

from app.config.db import tables as tbl
from app.module.admin import ModuleAdminConfig as module_file
from app.module.admin.ModuleAdminConfig import ModuleAdminConfig
from app.utils.api.paginate_sort_filter import CollectionPaginateArgs
from app.utils.exceptions import UnreadableSecretException

KEY = "0123456789abcdef0123456789abcdef"
OTHER_KEY = "fedcba9876543210fedcba9876543210"
DOMAIN = "example.com"
LDAP = {"US_UID": "ldap1", "US_TYPE": "ldap", "US_CAN_AUTH": True, "US_FIELD_UID": "uid", "US_FIELD_CN": "cn", "US_MAIL": ["mail"],
        "US_LDAP_HOSTNAME": "ldap", "US_LDAP_BIND_DN": "cn=admin", "US_LDAP_BIND_DN_PWD": "default-pwd",
        "US_LDAP_BASE_DN": "dc=example", "US_LDAP_ID": "uid"}


class FakeDatabase:
    """In-memory settings tables: rows are dict column name -> value. A condition is not evaluated"""

    def __init__(self):
        self.rows = {tbl.TABLE_SETTINGS.name: [], tbl.TABLE_DOMAIN.name: []}

    def connect(self):
        pass

    def connect_if_needed(self):
        pass

    def select_from_table(self, table, columns, condition=None, **_):
        return iter([tuple(deepcopy(row.get(c.name)) for c in columns) for row in self.rows[table.name]])

    def insert_in_table(self, table_name, column_tuple, values_tuple):
        self.rows[table_name] += [dict(zip(column_tuple, deepcopy(values))) for values in values_tuple]
        return len(values_tuple)

    def update_in_table(self, table_name, column_tuple, values_list, condition=None):
        for row in self.rows[table_name]:
            row.update(zip(column_tuple, deepcopy(values_list)))
        return len(self.rows[table_name])

    def count_row_in_table(self, table_name, condition=None):
        return len(self.rows[table_name])


@pytest.fixture
def database(monkeypatch):
    fake = FakeDatabase()
    monkeypatch.setattr(module_file, "get_sogo6_database", lambda _: fake)
    #The real schemas are used, but the required settings of the other categories don't matter here
    monkeypatch.setattr(module_file, "check_data_for_sogo_schemas", lambda data, _: deepcopy(data))
    return fake


def _module(key=KEY, **kwargs):
    return ModuleAdminConfig(MagicMock(SOGO_AES_ENC_KEY=key), **kwargs)


def _init_default():
    return _module().update_domain_default_settings({"USER_SOURCE": {"ldap1": LDAP}})[1]


def _password(settings):
    return settings["USER_SOURCE"]["ldap1"]["US_LDAP_BIND_DN_PWD"]


def test_default_domain_insert_then_update(database):
    assert _password(_init_default()) == "default-pwd"
    assert "default-pwd" not in str(database.rows)
    _, returned = _module().update_domain_default_settings({"USER_SOURCE": {"ldap1": {"US_LDAP_BIND_DN_PWD": "new-pwd"}}})
    assert _password(returned) == "new-pwd"
    assert "-pwd" not in str(database.rows)
    assert _password(_module().get_default_domain_settings()) == "new-pwd"
    assert _password(_module().get_request_settings()[1]) == "new-pwd"


def test_domain_create_read_and_list(database):
    _init_default()
    patch = {"USER_SOURCE": {"ldap1": {"US_LDAP_BIND_DN_PWD": "domain-pwd"}}}
    _, created = _module().create_domain_settings({"domain_name": DOMAIN, "domain_description": "", "settings": patch})
    assert _password(created["settings"]) == "domain-pwd"
    assert "-pwd" not in str(database.rows)
    assert _module().get_one_domain_setting_diff(DOMAIN) == patch
    assert _password(_module().get_one_domain_setting(DOMAIN)["settings"]) == "domain-pwd"
    param = CollectionPaginateArgs(page=1, page_size=20, sort_by=None, sort_order=None, fields=None, fields_action=None)
    assert _module().get_all_domains_settings(param)[1][0]["domain_settings"] == patch


def test_domain_update_does_not_store_an_unchanged_default_secret(database):
    """The same password has a different encrypted value each time: the diff must compare plain values"""
    _init_default()
    _module().create_domain_settings({"domain_name": DOMAIN, "domain_description": "", "settings": {}})
    _module().update_one_domain_settings(DOMAIN, {"settings": {"USER_SOURCE": {"ldap1": {"US_FIELD_CN": "sn"}}}})
    assert _module().get_one_domain_setting_diff(DOMAIN) == {"USER_SOURCE": {"ldap1": {"US_FIELD_CN": "sn"}}}
    origin = _module().get_one_domain_setting(DOMAIN)["origin"]
    assert origin["USER_SOURCE"]["ldap1"]["US_LDAP_BIND_DN_PWD"] == "default"


def test_changed_key_admin_can_set_the_secret_again(database):
    _init_default()
    with pytest.raises(UnreadableSecretException):
        _module(OTHER_KEY).get_request_settings()

    admin = _module(OTHER_KEY, keep_unreadable_secrets=True)
    assert _password(admin.get_default_domain_settings()).startswith("enc:")
    #Another setting is changed: the secret is kept, the previous key can still read it
    admin.update_domain_default_settings({"USER_SOURCE": {"ldap1": {"US_FIELD_CN": "sn"}}})
    assert _password(_module().get_default_domain_settings()) == "default-pwd"
    #The secret is set again
    admin.update_domain_default_settings({"USER_SOURCE": {"ldap1": {"US_LDAP_BIND_DN_PWD": "again"}}})
    assert _password(_module(OTHER_KEY).get_request_settings()[1]) == "again"
