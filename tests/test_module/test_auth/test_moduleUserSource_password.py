"""
ModuleUserSource.change_password: source of the user and SQL policy
"""
import pytest

from app.auth.User import User
from app.config.settings.DomainSettings import UserSourceSettingsObj
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.utils import errors as err
from app.utils.exceptions import PasswordChangeException


class FakeClient:
    def __init__(self):
        self.calls: list[tuple] = []

    def change_password(self, username, old_password, new_password, domain, known_dn=""):
        self.calls.append((username, old_password, new_password, domain, known_dn))


@pytest.fixture
def fake_client(monkeypatch):
    fake = FakeClient()
    monkeypatch.setattr(ModuleUserSource, "_get_manager_for_user_source", lambda *_: fake)
    return fake


def make_module(**settings) -> ModuleUserSource:
    return ModuleUserSource({"src": UserSourceSettingsObj({"US_CAN_AUTH": True, "US_TYPE": "db", **settings})})


def make_user(source_id="src") -> User:
    user = User("uid-1", "old", domain="example.org")
    user.login, user.source_id, user.ldap_dn = "bob@example.org", source_id, "uid=bob,dc=org"
    return user


def refused(module, user, new) -> tuple:
    with pytest.raises(PasswordChangeException) as e:
        module.change_password(user, "old", new)
    return e.value.error, e.value.data


def test_uses_the_login_and_the_dn_of_the_session(fake_client):
    make_module().change_password(make_user(), "old", "new")
    assert fake_client.calls == [("bob@example.org", "old", "new", "example.org", "uid=bob,dc=org")]


def test_refused_before_the_source_is_called(fake_client):
    assert refused(make_module(), make_user("gone"), "new")[0] is err.ERROR_PWD_CHANGE_DISABLED
    assert refused(make_module(US_CAN_AUTH=False), make_user(), "new")[0] is err.ERROR_PWD_CHANGE_DISABLED
    assert refused(make_module(), make_user(), "old")[0] is err.ERROR_PWD_SAME
    module = make_module(US_DB_PWD_POLICY=True, US_DB_PWD_LEN_MIN=5, US_DB_PWD_DIGITS_MIN=1)
    assert refused(module, make_user(), "new") == (err.ERROR_PWD_POLICY, {"violations": ["len_min", "digits_min"]})
    assert not fake_client.calls


def test_sql_policy_ignored_for_ldap(fake_client):
    make_module(US_TYPE="ldap", US_DB_PWD_POLICY=True, US_DB_PWD_LEN_MIN=5).change_password(make_user(), "old", "new")
    assert len(fake_client.calls) == 1
