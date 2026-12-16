"""
ModuleUserSource visibility rules (hidden users, unit, domain partition) and is_email_known,
used by the forward / notify address constraints (SOGO_D_FORWARD_SCOPE, SOGO_D_NOTIFY_SCOPE).
"""
import pytest

from app.config.settings.DomainSettings import UserSourceSettingsObj
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.utils import errors as err
from app.utils import exceptions as exc
from app.utils.db import Condition


def _us(**settings) -> UserSourceSettingsObj:
    base = {"US_UID": "ldap", "US_TYPE": "ldap", "US_FIELD_UID": "uid", "US_MAIL": ["mail"],
            "US_IS_ADDRESSBOOK": True}
    return UserSourceSettingsObj({**base, **settings})


class FakeUser:
    uid = "alice"
    domain = "acme.org"
    password = "secret"

    def __init__(self, unit=""):
        self.unit = unit


# ---------- Visibility conditions ----------

def test_several_hidden_users_are_all_excluded():
    # Used to be an OR of "uid != x", always true: hidden users were visible again
    cond = ModuleUserSource({})._build_condition_for_search("bob", FakeUser(), _us(US_HIDDEN_USER=["noreply", "admin"]))

    assert "OR NotEqualCondition" not in repr(cond)
    assert "NotEqualCondition(uid != 'noreply') AND NotEqualCondition(uid != 'admin')" in repr(cond)


def test_several_not_visible_domains_are_all_excluded():
    # Used to be an OR of "mail not like x", always true: the domains were visible
    cond = ModuleUserSource({})._build_condition_for_match(
        "bob", FakeUser(), _us(US_DOMAIN_NOT_VISIBLE=["a.org", "b.org"]))

    assert repr(cond).count("NotLikeCondition") == 2
    assert " OR " not in repr(cond)


def test_partition_one_keeps_own_and_visible_domains():
    cond = ModuleUserSource({})._build_condition_for_match(
        "bob", FakeUser(), _us(US_DOMAIN_PARTITION=1, US_DOMAIN_VISIBLE=["partner.org"]))

    assert "LikeCondition(mail LIKE '*acme.org') OR LikeCondition(mail LIKE '*partner.org')" in repr(cond)


def test_partition_minus_one_without_visible_domain_sees_nobody():
    assert ModuleUserSource({})._build_condition_for_match("bob", FakeUser(), _us(US_DOMAIN_PARTITION=-1)) is None


def test_unit_field_restricts_to_the_same_unit_and_needs_a_unit():
    us = _us(US_UNIT_FIELD="ou")

    assert "EqualCondition(ou == 'sales')" in repr(ModuleUserSource({})._build_condition_for_match("bob", FakeUser("sales"), us))
    assert ModuleUserSource({})._build_condition_for_match("bob", FakeUser(), us) is None


# ---------- is_email_known ----------

class FakeClient:
    """Fake user source client: records the conditions, returns the configured result."""

    def __init__(self, result=None, raises=None):
        self.result = result or {}
        self.raises = raises
        self.conditions = []

    def get_user_info(self, uid, cond, username, domain, password):
        self.conditions.append(cond)
        if self.raises:
            raise self.raises
        return self.result


def _module(monkeypatch, sources: dict, clients: dict) -> ModuleUserSource:
    module = ModuleUserSource(sources)
    monkeypatch.setattr(module, "_get_manager_for_user_source", lambda us: clients[us.US_UID])
    return module


def test_is_email_known_matches_every_mail_field_and_visibility(monkeypatch):
    client = FakeClient({"uid": ["bob"]})
    module = _module(monkeypatch, {"ldap": _us(US_MAIL=["mail", "alias"], US_UNIT_FIELD="ou")}, {"ldap": client})

    assert module.is_email_known(FakeUser("sales"), "bob@acme.org", visible_only=True)
    cond = repr(client.conditions[0])
    assert "EqualCondition(mail == 'bob@acme.org') OR EqualCondition(alias == 'bob@acme.org')" in cond
    assert "EqualCondition(ou == 'sales')" in cond


def test_is_email_known_user_sources_scope_ignores_visibility_and_addressbook_flag(monkeypatch):
    client = FakeClient({"uid": ["ceo"]})
    us = _us(US_UID="hidden", US_IS_ADDRESSBOOK=False, US_UNIT_FIELD="ou", US_HIDDEN_USER=["ceo"])
    module = _module(monkeypatch, {"hidden": us}, {"hidden": client})

    # No unit for the user: with visibility it would see nobody
    assert not module.is_email_known(FakeUser(), "ceo@acme.org", visible_only=True)
    assert module.is_email_known(FakeUser(), "ceo@acme.org", visible_only=False)
    assert isinstance(client.conditions[0], Condition.EqualCondition)


def test_is_email_known_unknown_and_shared_addresses(monkeypatch):
    shared = FakeClient(raises=exc.AggravatedException("2 users", err.ERROR_US_NOT_UNIQUE_USER))
    module = _module(monkeypatch, {"ldap": _us()}, {"ldap": FakeClient()})
    assert not module.is_email_known(FakeUser(), "nobody@acme.org", visible_only=False)

    module = _module(monkeypatch, {"ldap": _us()}, {"ldap": shared})
    assert module.is_email_known(FakeUser(), "team@acme.org", visible_only=False)


def test_is_email_known_other_errors_are_raised(monkeypatch):
    failing = FakeClient(raises=exc.AggravatedException("down", err.ERROR_LDAP_BIND_WRONG_CRED))
    module = _module(monkeypatch, {"ldap": _us()}, {"ldap": failing})

    with pytest.raises(exc.AggravatedException):
        module.is_email_known(FakeUser(), "bob@acme.org", visible_only=False)
