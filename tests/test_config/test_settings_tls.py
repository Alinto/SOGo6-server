"""
Tests of the TLS certificate check settings (*_CHECK_CERT / *_CA_PATH)
"""
import os

import pytest
from marshmallow import ValidationError

from app.config.settings.DomainSettings import (
    MailSettings, MailSettingsObj, UserSourceSettings, UserSourceSettingsObj,
)
from app.config.settings.ProcessSetting import process_config
from app.utils import constants as cs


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


@pytest.fixture(name="ca_file")
def fixture_ca_file(tmp_path) -> str:
    path = tmp_path / "ca.pem"
    path.write_text("not checked by the settings, only by the TLS library")
    return str(path)


# --------------------------------------------------------------------------- #
# User sources
# --------------------------------------------------------------------------- #

def test_user_source_defaults_are_trusted():
    ldap_data = UserSourceSettings().load(LDAP_SOURCE)
    db_data = UserSourceSettings().load(DB_SOURCE)
    assert ldap_data["US_LDAP_CHECK_CERT"] == cs.CERT_TRUSTED
    assert db_data["US_DB_CHECK_CERT"] == cs.CERT_TRUSTED


@pytest.mark.parametrize("field, source", [("US_LDAP_CA_PATH", LDAP_SOURCE), ("US_DB_CA_PATH", DB_SOURCE)])
def test_user_source_ca_path_existing_file(ca_file, field, source):
    """Was a TypeError with marshmallow 4 (validator without data_key) for US_LDAP_CA_PATH"""
    data = UserSourceSettings().load({**source, field: ca_file})
    assert data[field] == ca_file


@pytest.mark.parametrize("field, source", [("US_LDAP_CA_PATH", LDAP_SOURCE), ("US_DB_CA_PATH", DB_SOURCE)])
def test_user_source_ca_path_missing_file(field, source):
    with pytest.raises(ValidationError) as e:
        UserSourceSettings().load({**source, field: "/nonexistent/ca.pem"})
    assert field in e.value.messages


def test_user_source_ca_path_normalized_to_absolute(ca_file, monkeypatch):
    monkeypatch.chdir(os.path.dirname(ca_file))
    data = UserSourceSettings().load({**LDAP_SOURCE, "US_LDAP_CA_PATH": os.path.basename(ca_file)})
    assert data["US_LDAP_CA_PATH"] == ca_file


def test_user_source_bad_check_cert():
    with pytest.raises(ValidationError):
        UserSourceSettings().load({**LDAP_SOURCE, "US_LDAP_CHECK_CERT": "maybe"})


def test_db_source_required_fields_checked():
    """US_DB_* dependencies used to point to US_TYPE == "sql", a value US_TYPE never takes"""
    data = dict(DB_SOURCE)
    del data["US_DB_HOST"]
    with pytest.raises(ValidationError) as e:
        UserSourceSettings().load(data)
    assert "US_DB_HOST" in e.value.messages


def test_user_source_settings_passed_to_clients():
    ldap_obj = UserSourceSettingsObj({**LDAP_SOURCE, "US_LDAP_CHECK_CERT": cs.CERT_NONE, "US_LDAP_CA_PATH": "/ca.pem"})
    ldap_args = ldap_obj.get_user_source_settings("ldap")
    assert ldap_args["ldap_check_cert"] == cs.CERT_NONE
    assert ldap_args["ldap_ca_path"] == "/ca.pem"

    db_obj = UserSourceSettingsObj({**DB_SOURCE, "US_DB_ENCRYPTION": True, "US_DB_CA_PATH": "/ca.pem"})
    db_param = db_obj.get_user_source_settings("db")["db_param"]
    assert db_param["db_ssl"] is True
    assert db_param["db_check_cert"] == cs.CERT_TRUSTED
    assert db_param["db_ca_path"] == "/ca.pem"


# --------------------------------------------------------------------------- #
# Mail settings
# --------------------------------------------------------------------------- #

def test_mail_defaults_are_trusted():
    data = MailSettings().load({})
    for service in ("IMAP", "SIEVE", "SMTP"):
        assert data[f"SOGO_D_{service}_CHECK_CERT"] == cs.CERT_TRUSTED


@pytest.mark.parametrize("field", ["SOGO_D_IMAP_CA_PATH", "SOGO_D_SIEVE_CA_PATH", "SOGO_D_SMTP_CA_PATH"])
def test_mail_ca_path_validated(ca_file, field):
    assert MailSettings().load({field: ca_file})[field] == ca_file
    with pytest.raises(ValidationError) as e:
        MailSettings().load({field: "/nonexistent/ca.pem"})
    assert field in e.value.messages


def test_mail_settings_passed_to_clients():
    obj = MailSettingsObj({
        "SOGO_D_IMAP_CHECK_CERT": cs.CERT_NONE, "SOGO_D_IMAP_CA_PATH": "/imap.pem",
        "SOGO_D_SIEVE_CHECK_CERT": cs.CERT_LEGACY, "SOGO_D_SIEVE_CA_PATH": "/sieve.pem",
    })
    imap_args = obj.get_mail_server_settings_for_type("imap")
    assert (imap_args["check_cert"], imap_args["ca_path"]) == (cs.CERT_NONE, "/imap.pem")
    sieve_args = obj.get_mail_filtering_settings_for_type("sieve")
    assert (sieve_args["check_cert"], sieve_args["ca_path"]) == (cs.CERT_LEGACY, "/sieve.pem")


# --------------------------------------------------------------------------- #
# Process settings (SOGo database)
# --------------------------------------------------------------------------- #

def test_process_db_settings_include_cert_check():
    db_settings = process_config.get_db_settings()
    assert db_settings["db_check_cert"] in cs.CERT_OPTIONS
    assert "db_ca_path" in db_settings
