"""
US_MODULE_ACCESS (allow logic, as SOGo 5 ModulesConstraints) and the record fields copied on the user
by ModuleUserSource.fill_user_with_source_info; enforcement by is_module_disabled and the profile.
"""
import pytest
from flask import Flask, g

from app.auth.User import User
from app.config.settings.DomainSettings import UserModuleSettings, UserSourceSettingsObj
from app.interface.user.InterfaceUserProfile import InterfaceUserProfile
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.utils.api.module_access import is_module_disabled


def _fill(record: dict, **settings) -> User:
    us = UserSourceSettingsObj({"US_UID": "ldap", "US_TYPE": "ldap", "US_FIELD_UID": "uid", "US_MAIL": ["mail"], **settings})
    user = User("bob", domain="acme.org")
    user.source_id = "ldap"
    user.mail = "bob@acme.org"
    ModuleUserSource({"ldap": us}).fill_user_with_source_info(user, record)
    return user


# ---------- US_MODULE_ACCESS ----------

def test_no_constraint_allows_every_module():
    access = _fill({"ou": ["staff"]}).access
    assert (access.mail, access.calendar, access.contact) == (True, True, True)


@pytest.mark.parametrize("record, allowed", [
    ({"ou": ["Employees"]}, True),                 # case ignored
    ({"ou": ["interns", "employees"]}, True),      # one value of a multi-valued field is enough
    ({"ou": ["interns"]}, False),
    ({}, False),                                   # no value: refused
])
def test_listed_module_needs_a_matching_value(record, allowed):
    access = _fill(record, US_MODULE_ACCESS={"Calendar": {"ou": "employees"}}).access
    assert access.calendar is allowed
    assert access.mail is True                    # not listed


def test_every_constraint_of_a_module_must_match():
    constraints = {"Mail": {"ou": "employees", "mail": "*@acme.org"}}
    assert _fill({"ou": ["employees"], "mail": ["bob@acme.org"]}, US_MODULE_ACCESS=constraints).access.mail is True
    assert _fill({"ou": ["employees"], "mail": ["bob@other.org"]}, US_MODULE_ACCESS=constraints).access.mail is False


def test_sql_values_are_compared_as_strings():
    assert _fill({"c_calendar": [1]}, US_MODULE_ACCESS={"Calendar": {"c_calendar": "1"}}).access.calendar is True


# ---------- Single value fields (records hold lists) ----------

def test_mail_logins_and_hosts_take_the_first_value():
    user = _fill({"uid": ["bob"], "imap": ["imaps://imap2.acme.org"], "sieve": ["sieve2.acme.org"]},
                 US_MAIL_SERVER_LOGIN="uid", US_MAIL_OUTGOING_LOGIN="uid", US_MAIL_FILTERING_LOGIN="uid",
                 US_IMAP_HOST_FIELDNAME="imap", US_SIEVE_HOST_FIELDNAME="sieve")

    assert (user.login_mail_server, user.login_mail_outgoing, user.login_mail_filtering) == ("bob", "bob", "bob")
    assert user.imap_host == "imaps://imap2.acme.org"
    assert user.sieve_host == "sieve2.acme.org"


def test_missing_fields_fall_back_to_mail_and_empty_host():
    user = _fill({}, US_MAIL_SERVER_LOGIN="uid", US_IMAP_HOST_FIELDNAME="imap")
    assert user.login_mail_server == "bob@acme.org"
    assert user.imap_host == ""


# ---------- Enforcement ----------

@pytest.fixture(name="flask_app")
def fixture_flask_app() -> Flask:
    return Flask(__name__)


def test_is_module_disabled_by_the_user_source(flask_app):
    with flask_app.app_context():
        g.user_domain_settings = {UserModuleSettings.subparent: {"SOGO_D_MODULE_ACCESS": ["mail", "calendar", "contact"]}}
        g.user = _fill({"ou": ["interns"]}, US_MODULE_ACCESS={"Calendar": {"ou": "employees"}})

        assert is_module_disabled("calendar") is True
        assert is_module_disabled("mail") is False


def test_profile_lists_only_the_modules_the_user_can_use(monkeypatch):
    class FakeProfileModule:
        def list_accounts(self, user):
            return []

        def get_user_preferences(self, uid):
            return {}

    monkeypatch.setattr("app.interface.user.InterfaceUserProfile.ModuleUserProfile", lambda *args, **kwargs: FakeProfileModule())
    monkeypatch.setattr("app.interface.user.InterfaceUserProfile.get_all_domain_schemas", lambda: [UserModuleSettings])
    user = _fill({"ou": ["interns"]}, US_MODULE_ACCESS={"Calendar": {"ou": "employees"}})
    domain = {UserModuleSettings.subparent: {"SOGO_D_MODULE_ACCESS": ["mail", "calendar", "contact"]}}

    result, _ = InterfaceUserProfile(process_settings={}, user_domain=domain, user=user).get_user_profile()

    assert result["data"]["ui"]["SOGO_D_MODULE_ACCESS"] == ["mail", "contact"]
