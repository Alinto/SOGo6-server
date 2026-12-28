"""
Encryption of the secret settings before they are stored
"""
from copy import deepcopy

import pytest

from app.config.settings.DomainSettings import get_all_domain_schemas
from app.config.settings.SettingsSecrets import ENCRYPTED_PREFIX, decrypt_secrets, encrypt_secrets
from app.config.settings.SystemSettings import get_all_system_schemas
from app.utils.exceptions import RequestException, UnreadableSecretException

KEY = "0123456789abcdef0123456789abcdef"
OTHER_KEY = "fedcba9876543210fedcba9876543210"

SETTINGS = {
    "AUTH_SETTINGS": {"SOGO_D_AUTH_TYPE": "openid", "SOGO_D_OPENID_CLIENT_SECRET": "oidc-secret"},
    "USER_SOURCE": {
        "ldap1": {"US_TYPE": "ldap", "US_LDAP_BIND_DN": "cn=admin", "US_LDAP_BIND_DN_PWD": "pàss wörd"},
        "db1": {"US_TYPE": "db", "US_DB_PASS": "db-pass", "US_SIM_KEY_VALUE": "sym-key"},
    },
}


def _encrypt(settings, key=KEY):
    return encrypt_secrets(settings, get_all_domain_schemas, key)


def test_every_secret_is_a_known_field():
    for schema in get_all_domain_schemas() + get_all_system_schemas():
        assert schema.is_secret <= set(schema().fields), schema.__name__


def test_round_trip_encrypts_only_the_secrets():
    original = deepcopy(SETTINGS)
    stored = _encrypt(SETTINGS)
    assert SETTINGS == original
    for secret in ("oidc-secret", "pàss wörd", "db-pass", "sym-key"):
        assert secret not in str(stored)
    assert stored["USER_SOURCE"]["ldap1"]["US_LDAP_BIND_DN"] == "cn=admin"
    assert decrypt_secrets(stored, get_all_domain_schemas, KEY) == original


def test_encrypt_twice_keeps_the_stored_value():
    stored = _encrypt(SETTINGS)
    assert _encrypt(stored) == stored


@pytest.mark.parametrize("settings", [
    {}, {"USER_SOURCE": None}, {"USER_SOURCE": {"ldap1": None}},
    {"USER_SOURCE": {"ldap1": {"US_LDAP_BIND_DN_PWD": None}}},
    {"USER_SOURCE": {"ldap1": {"US_LDAP_BIND_DN_PWD": ""}}},
    {"UNKNOWN": {"US_LDAP_BIND_DN_PWD": "x"}},
])
def test_nothing_to_encrypt(settings):
    assert _encrypt(settings) == settings
    assert decrypt_secrets(settings, get_all_domain_schemas, KEY) == settings


def test_plain_value_is_still_readable():
    assert decrypt_secrets(SETTINGS, get_all_domain_schemas, KEY) == SETTINGS


def test_changed_key():
    stored = _encrypt(SETTINGS)
    with pytest.raises(UnreadableSecretException):
        decrypt_secrets(stored, get_all_domain_schemas, OTHER_KEY)
    assert decrypt_secrets(stored, get_all_domain_schemas, OTHER_KEY, keep_unreadable=True) == stored


def test_value_moved_to_another_setting_is_unreadable():
    stored = _encrypt(SETTINGS)
    stored["USER_SOURCE"]["ldap1"]["US_LDAP_BIND_DN_PWD"] = stored["USER_SOURCE"]["db1"]["US_DB_PASS"]
    with pytest.raises(UnreadableSecretException):
        decrypt_secrets(stored, get_all_domain_schemas, KEY)


def test_key_not_set():
    with pytest.raises(RequestException):
        _encrypt(SETTINGS, "")


def test_prefix():
    assert _encrypt(SETTINGS)["USER_SOURCE"]["db1"]["US_DB_PASS"].startswith(ENCRYPTED_PREFIX + "v1:0:")
