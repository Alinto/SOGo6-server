"""
Tests of SogoSchema.case_insensitive (auth mechanisms of MailSettings, US_PWD_ALGO of the user sources)
"""
import logging

import pytest
from marshmallow import ValidationError

from app.config.settings.DomainSettings import MailSettings, MailSettingsObj, UserSourceSettings, UserSourceSettingsObj


@pytest.mark.parametrize("field, given, stored", [
    ("SOGO_D_SMTP_AUTH_MECH", "PLAIN", "plain"),
    ("SOGO_D_SMTP_AUTH_MECH", "Plain", "plain"),
    ("SOGO_D_SMTP_AUTH_MECH", "plain", "plain"),
    ("SOGO_D_SMTP_AUTH_MECH", "none", "None"),
    ("SOGO_D_SMTP_AUTH_MECH", "OAuthBearer", "oauthbearer"),
    ("SOGO_D_IMAP_AUTH_MECH", "LOGIN", "login"),
    ("SOGO_D_IMAP_AUTH_MECH", "XOAuth2", "xoauth2"),
    ("SOGO_D_SIEVE_AUTH_MECH", "NONE", "None"),
    ("SOGO_D_SIEVE_AUTH_MECH", "Plain", "plain"),
])
def test_auth_mech_is_case_insensitive(field, given, stored):
    """Any case is accepted, the canonical spelling is stored (the clients compare it as is)"""
    assert MailSettings().load({field: given})[field] == stored


@pytest.mark.parametrize("field, given", [
    ("SOGO_D_SMTP_AUTH_MECH", "cram-md5"),
    ("SOGO_D_IMAP_AUTH_MECH", "None"),      # not a choice for IMAP
    ("SOGO_D_SIEVE_AUTH_MECH", "login"),    # not a choice for Sieve
])
def test_auth_mech_unknown_value_still_rejected(field, given):
    with pytest.raises(ValidationError) as e:
        MailSettings().load({field: given})
    assert field in e.value.messages


def test_other_fields_stay_case_sensitive():
    """Only the listed fields are normalized: SOGO_D_SIEVE_FOLDER_ENCODING keeps its strict check"""
    with pytest.raises(ValidationError):
        MailSettings().load({"SOGO_D_SIEVE_FOLDER_ENCODING": "UTF-8"})


# --------------------------------------------------------------------------- #
# US_PWD_ALGO (user sources)
# --------------------------------------------------------------------------- #

LDAP_SOURCE = {
    "US_UID": "ldap1", "US_NAME": "LDAP", "US_TYPE": "ldap",
    "US_CAN_AUTH": True, "US_IS_ADDRESSBOOK": False, "US_HAS_RESOURCE": False, "US_MAIL": ["mail"],
    "US_LDAP_HOSTNAME": "ldap.example.org", "US_LDAP_BIND_DN": "cn=admin,dc=example,dc=org",
    "US_LDAP_BIND_DN_PWD": "secret", "US_LDAP_BASE_DN": "dc=example,dc=org",
}

DB_SOURCE = {
    "US_UID": "db1", "US_NAME": "DB", "US_TYPE": "db",
    "US_CAN_AUTH": True, "US_IS_ADDRESSBOOK": False, "US_HAS_RESOURCE": False, "US_MAIL": ["mail"],
    "US_DB_TYPE": "postgresql", "US_DB_NAME": "sogo", "US_DB_TABLE": "users", "US_DB_USER": "sogo",
    "US_DB_PASS": "sogo", "US_DB_HOST": "db.example.org",
}


@pytest.mark.parametrize("given, stored", [
    ("SHA256.HEX", "sha256.hex"), ("PBKDF2", "pbkdf2"), ("Argon2id", "argon2id"), ("SSHA", "ssha"),
])
def test_pwd_algo_case_insensitive(given, stored):
    data = UserSourceSettings().load({**DB_SOURCE, "US_PWD_ALGO": given})
    assert data["US_PWD_ALGO"] == stored


@pytest.mark.parametrize("given", ["plain-md5", "md4", "sha.hexsha256"])
def test_pwd_algo_rejected(given):
    with pytest.raises(ValidationError):
        UserSourceSettings().load({**DB_SOURCE, "US_PWD_ALGO": given})


def test_unsafe_pwd_algo_logs_warning(caplog):
    with caplog.at_level(logging.WARNING):
        UserSourceSettings().load({**DB_SOURCE, "US_PWD_ALGO": "plain"})
    assert "US_PWD_ALGO plain is not safe" in caplog.text


def test_safe_pwd_algo_no_warning(caplog):
    with caplog.at_level(logging.WARNING):
        UserSourceSettings().load({**DB_SOURCE, "US_PWD_ALGO": "argon2id"})
    assert "is not safe" not in caplog.text


def test_sim_key_passed_to_sql_client():
    obj = UserSourceSettingsObj({**DB_SOURCE, "US_PWD_ALGO": "sym-aes-128-cbc",
                                 "US_SIM_KEY_TYPE": "path", "US_SIM_KEY_VALUE": "/etc/sogo/key"})
    args = obj.get_user_source_settings("db")
    assert (args["db_sim_key_type"], args["db_sim_key_value"]) == ("path", "/etc/sogo/key")


# --------------------------------------------------------------------------- #
# SOGO_D_SIEVE_HEADER / SOGO_D_SIEVE_FOOTER (structural check only)
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("field", ["SOGO_D_SIEVE_HEADER", "SOGO_D_SIEVE_FOOTER"])
def test_admin_sieve_script_any_extension_accepted(field):
    script = 'require "include";\ninclude :global "spam";'
    assert MailSettings().load({field: script})[field] == script


@pytest.mark.parametrize("field", ["SOGO_D_SIEVE_HEADER", "SOGO_D_SIEVE_FOOTER"])
def test_admin_sieve_script_broken_rejected(field):
    with pytest.raises(ValidationError) as e:
        MailSettings().load({field: 'if true { fileinto "Junk";'})
    assert "is not a valid Sieve script: line 1: '{' is never closed" in str(e.value.messages[field])


def test_admin_sieve_scripts_passed_to_client():
    args = MailSettingsObj({"SOGO_D_SIEVE_HEADER": "keep;", "SOGO_D_SIEVE_FOOTER": "stop;"}) \
        .get_mail_filtering_settings_for_type("sieve")
    assert (args["admin_header"], args["admin_footer"]) == ("keep;", "stop;")


def test_resources_need_an_address_book():
    """Resources are found by the address book search: US_HAS_RESOURCE needs US_IS_ADDRESSBOOK"""
    with pytest.raises(ValidationError) as e:
        UserSourceSettings().load({**DB_SOURCE, "US_PWD_ALGO": "plain", "US_HAS_RESOURCE": True})
    assert "US_HAS_RESOURCE" in e.value.messages
    data = UserSourceSettings().load({**DB_SOURCE, "US_PWD_ALGO": "plain", "US_HAS_RESOURCE": True,
                                      "US_IS_ADDRESSBOOK": True})
    assert data["US_HAS_RESOURCE"] is True


@pytest.mark.parametrize("source, warned", [
    ({**DB_SOURCE, "US_PWD_ALGO": "crypt"}, True),
    ({**DB_SOURCE, "US_PWD_ALGO": "pbkdf2"}, False),
    ({**LDAP_SOURCE, "US_PWD_ALGO": "pbkdf2"}, True),
    ({**LDAP_SOURCE, "US_PWD_ALGO": "pbkdf2", "US_LDAP_PWD_POLICY": True}, False),
    ({**LDAP_SOURCE, "US_PWD_ALGO": "blf-crypt"}, False),
    (LDAP_SOURCE, False),
])
def test_unwritable_pwd_algo_logs_warning(caplog, source, warned):
    """Accepted, or SOGo would not start anymore with the settings of an existing database"""
    with caplog.at_level("WARNING"):
        UserSourceSettings().load(source)
    assert ("cannot write passwords with US_PWD_ALGO" in caplog.text) is warned
