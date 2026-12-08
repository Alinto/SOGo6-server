"""
User identity at login (specs LOGIN_IDENTITY D-ID-1): the password is checked with the typed login,
the identity (user.uid, key of all the user data) is the US_FIELD_UID value of the record.
"""
from app.auth.User import User
from app.config.settings.DomainSettings import UserSourceSettingsObj
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.utils import constants as cs

RECORD = {"uid": ["john"], "cn": ["John Doe"], "mail": ["john.doe@acme.org"]}


class FakeClient:
    """Accepts the logins of RECORD (uid or mail, case ignored as LDAP does), records the logins checked."""

    def __init__(self):
        self.logins = []
        self.known_dns = []

    def check_login(self, login, password, domain, known_dn=""):
        self.logins.append(login)
        self.known_dns.append(known_dn)
        known = {"john", "john.doe@acme.org"}
        if login.lower() in known and password == "secret":
            return True, {"dn": "uid=john,ou=users,dc=acme,dc=org"}, RECORD
        return False, {}, {}


def _module(monkeypatch, client, can_auth=True) -> ModuleUserSource:
    us = UserSourceSettingsObj({"US_UID": "ldap", "US_TYPE": "ldap", "US_FIELD_UID": "uid", "US_FIELD_CN": "cn",
                                "US_MAIL": ["mail"], "US_CAN_AUTH": can_auth})
    module = ModuleUserSource({"ldap": us})
    monkeypatch.setattr(module, "_get_manager_for_user_source", lambda settings: client)
    return module


def test_every_login_of_a_record_gives_the_same_identity(monkeypatch):
    for typed in ("john", "john.doe@acme.org", "JOHN"):
        client = FakeClient()
        user = User(typed, "secret")

        assert _module(monkeypatch, client).check_login(user)
        assert user.uid == "john"
        assert user.login == typed
        assert client.logins == [typed]          # the password is checked with what was typed


def test_wrong_password_keeps_the_typed_login(monkeypatch):
    user = User("john.doe@acme.org", "bad")

    assert not _module(monkeypatch, FakeClient()).check_login(user)
    assert user.uid == "john.doe@acme.org"


def test_session_keeps_the_login_for_the_next_checks(monkeypatch):
    user = User("john.doe@acme.org", "secret")
    _module(monkeypatch, FakeClient()).check_login(user)

    session_user = User.init_from_user_session(user.get_user_session())
    client = FakeClient()

    assert (session_user.uid, session_user.login) == ("john", "john.doe@acme.org")
    assert _module(monkeypatch, client).check_login(session_user)
    assert client.logins == ["john.doe@acme.org"]


def test_session_without_login_uses_the_uid():
    """Sessions created before USER_LOGIN existed"""
    session = User("john", "secret").get_user_session()
    del session[cs.USER_LOGIN]

    assert User.init_from_user_session(session).login == "john"


def test_registered_source_that_cannot_authenticate_anymore_refuses(monkeypatch):
    user = User("john", "secret")
    user.source_id = "ldap"
    client = FakeClient()

    assert not _module(monkeypatch, client, can_auth=False).check_login(user)
    assert client.logins == []


def test_ldap_dn_is_kept_in_the_session_and_reused(monkeypatch):
    user = User("john.doe@acme.org", "secret")
    first = FakeClient()
    _module(monkeypatch, first).check_login(user)
    assert first.known_dns == [""]                       # first login: no DN known yet
    assert user.ldap_dn == "uid=john,ou=users,dc=acme,dc=org"

    session_user = User.init_from_user_session(user.get_user_session())
    client = FakeClient()
    assert _module(monkeypatch, client).check_login(session_user)
    assert client.known_dns == ["uid=john,ou=users,dc=acme,dc=org"]


def test_session_without_ldap_dn():
    """Sessions created before USER_LDAP_DN existed: the DN is searched as before"""
    session = User("john", "secret").get_user_session()
    del session[cs.USER_LDAP_DN]

    assert User.init_from_user_session(session).ldap_dn == ""
