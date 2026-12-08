"""
ModuleUserSource.get_contact_info_for_mail_server_login: find the user of an IMAP ACL identifier (its IMAP login).
"""
from app.auth.User import User
from app.config.settings.DomainSettings import UserSourceSettingsObj
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.utils import errors as err
from app.utils import exceptions as exc


def _us(**settings) -> UserSourceSettingsObj:
    base = {"US_UID": "ldap", "US_TYPE": "ldap", "US_FIELD_UID": "uid", "US_FIELD_CN": "cn", "US_MAIL": ["mail", "alias"],
            "US_IS_ADDRESSBOOK": True}
    return UserSourceSettingsObj({**base, **settings})


class FakeClient:
    def __init__(self, result=None, raises=None):
        self.result = result or {}
        self.raises = raises
        self.conditions = []

    def get_user_info(self, uid, cond, username, domain, password):
        self.conditions.append(cond)
        if self.raises:
            raise self.raises
        return self.result


BOB = {"uid": ["bob"], "cn": ["Bob Smith"], "mail": ["bob.smith@acme.org"], "imaplogin": ["bsmith"]}


def _find(monkeypatch, us, client, login):
    module = ModuleUserSource({us.US_UID: us})
    monkeypatch.setattr(module, "_get_manager_for_user_source", lambda _: client)
    target = User(uid=login)
    module.get_contact_info_for_mail_server_login(User(uid="alice", domain="acme.org"), target, login)
    return target


def test_found_by_mail_fields_by_default(monkeypatch):
    client = FakeClient(BOB)
    target = _find(monkeypatch, _us(), client, "bob.smith@acme.org")

    assert (target.uid, target.source_id, target.cn, target.login_mail_server) == ("bob", "ldap", "Bob Smith", "bob.smith@acme.org")
    assert "EqualCondition(mail == 'bob.smith@acme.org') OR EqualCondition(alias == 'bob.smith@acme.org')" in repr(client.conditions[0])


def test_found_by_us_mail_server_login(monkeypatch):
    client = FakeClient(BOB)
    target = _find(monkeypatch, _us(US_MAIL_SERVER_LOGIN="imaplogin"), client, "bsmith")

    assert (target.uid, target.login_mail_server) == ("bob", "bsmith")
    assert repr(client.conditions[0]) == "EqualCondition(imaplogin == 'bsmith')"


def test_unknown_hidden_or_shared_login_is_not_resolved(monkeypatch):
    assert not _find(monkeypatch, _us(), FakeClient(), "ghost@acme.org").source_id
    assert not _find(monkeypatch, _us(US_HIDDEN_USER=["bob"]), FakeClient(BOB), "bob.smith@acme.org").source_id
    shared = FakeClient(raises=exc.AggravatedException("2 users", err.ERROR_US_NOT_UNIQUE_USER))
    target = _find(monkeypatch, _us(), shared, "team@acme.org")
    assert (target.uid, target.source_id) == ("team@acme.org", "")
