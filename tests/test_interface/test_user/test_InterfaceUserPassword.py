"""
Unit tests for InterfaceUserPassword: checks before the change, failed logins, sessions, audit log
"""
import logging

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from app.auth.User import User, UserAnonymous
from app.config.settings.DomainSettings import AuthSettingsObj
from app.config.settings.SystemSettings import SystemSettings
from app.interface.user import InterfaceUserPassword as mod
from app.interface.user.InterfaceUserPassword import InterfaceUserPassword
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.exceptions import PasswordChangeException, RequestException

OLD, NEW = "old-Secret1", "new-Secret2"


class FakeModuleAuth:
    """Records the calls in the order they are made"""
    enabled = True
    login_error: Exception | None = None
    session_error: Exception | None = None

    def __init__(self, *_):
        self.login_auth_settings = None
        self.calls: list[tuple] = []
        FakeModuleAuth.last = self

    def get_user_and_domain_user_sources(self, login, password, login_domain):
        if self.login_error:
            raise self.login_error
        self.login_auth_settings = AuthSettingsObj({"SOGO_D_PWD_CHANGE_ENABLED": self.enabled})
        return None, {"src": "settings"}

    def record_login_result(self, login, login_domain, success):
        self.calls.append(("record", login, login_domain, success))

    def save_user_session(self, user):
        if self.session_error:
            raise self.session_error
        self.calls.append(("save", user.password))
        return True

    def end_other_sessions(self, user):
        self.calls.append(("revoke", user.uid))
        return 2


class FakeModuleUserSource:
    error: Exception | None = None
    changes: list[tuple] = []

    def __init__(self, sources):
        assert sources == {"src": "settings"}

    def change_password(self, user, old_password, new_password):
        self.changes.append((user.uid, old_password, new_password))
        if self.error:
            raise self.error


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    monkeypatch.setattr(mod, "ModuleAuth", FakeModuleAuth)
    monkeypatch.setattr(mod, "ModuleUserSource", FakeModuleUserSource)
    monkeypatch.setattr(FakeModuleUserSource, "changes", [])
    return monkeypatch


def make_user() -> User:
    user = User("uid-1", OLD, domain="example.org")
    user.login, user.login_domain, user.source_id, user.authenticated = "bob@example.org", "example.org", "src", True
    return user


def call(user, old=OLD, new=NEW) -> tuple:
    body, status = InterfaceUserPassword(None, {SystemSettings.subparent: {}}, {"AUTH_SETTINGS": {}, "USER_SOURCE": {}}, user
                                         ).change_password(old, new, "1.2.3.4")
    return body["error_code"], status, body["data"]




def test_changed():
    user = make_user()
    assert call(user) == ("S000000", 200, None)
    assert FakeModuleUserSource.changes == [("uid-1", OLD, NEW)]
    # The new password is saved before the other sessions are revoked
    assert FakeModuleAuth.last.calls == [("record", "bob@example.org", "example.org", True), ("save", NEW), ("revoke", "uid-1")]


def test_wrong_current_password_not_sent_to_the_source():
    """A failed bind for each typing error could lock the account"""
    user = make_user()
    assert call(user, old="typo é")[:2] == ("S000932", 400)
    assert FakeModuleUserSource.changes == []
    assert FakeModuleAuth.last.calls == [("record", "bob@example.org", "example.org", False)]
    assert user.password == OLD


def test_anonymous_refused():
    assert call(UserAnonymous())[:2] == ("S000203", 401)


def test_sso_refused():
    user = make_user()
    user.auth_kind = "openid"
    assert user.auth_kind != cs.AUTH_KIND_PLAIN
    assert call(user)[:2] == ("S000931", 403)


def test_disabled(fakes):
    fakes.setattr(FakeModuleAuth, "enabled", False)
    assert call(make_user())[:2] == ("S000930", 403)
    assert FakeModuleUserSource.changes == []


def test_login_blocked(fakes):
    fakes.setattr(FakeModuleAuth, "login_error", RequestException(error=err.ERROR_LOGIN_BLOCKED))
    assert call(make_user())[:2] == ("S000233", 429)


@pytest.mark.parametrize("error, expected", [
    (PasswordChangeException(err.ERROR_PWD_POLICY, {"violations": ["len_min"]}), ("S000934", 400, {"violations": ["len_min"]})),
    (PasswordChangeException(err.ERROR_PWD_REFUSED_BY_LDAP, {"ppolicy": "passwordInHistory"}),
     ("S000935", 400, {"ppolicy": "passwordInHistory"})),
    (PasswordChangeException(err.ERROR_PWD_CHANGE_UNCERTAIN), ("S000938", 500, None)),
    # Raised before anything is written. A 401 of the ldap client would end the session in the UI
    (RequestException(error=err.ERROR_LDAP_BIND_WRONG_CRED), ("S000937", 500, None)),
])
def test_refused_or_failed(fakes, error, expected):
    fakes.setattr(FakeModuleUserSource, "error", error)
    user = make_user()
    assert call(user) == expected
    # Not a failed login, and the session keeps the old password
    assert FakeModuleAuth.last.calls == []
    assert user.password == OLD


def test_cache_down_after_the_change(fakes):
    fakes.setattr(FakeModuleAuth, "session_error", RedisConnectionError("down"))
    assert call(make_user())[:2] == ("S000000", 200)


def test_audit_without_password(fakes, caplog):
    with caplog.at_level(logging.DEBUG):
        call(make_user())
        fakes.setattr(FakeModuleUserSource, "error", PasswordChangeException(err.ERROR_PWD_POLICY, {"violations": ["len_min"]}))
        call(make_user())
    assert "event=password_changed uid=uid-1 ip=1.2.3.4 source=src" in caplog.text
    assert "event=password_change_refused uid=uid-1 ip=1.2.3.4 source=src error=S000934" in caplog.text
    assert OLD not in caplog.text and NEW not in caplog.text
