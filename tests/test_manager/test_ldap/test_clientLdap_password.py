"""
ClientLdap.change_password: choice of the case, answers of the servers, secrets in the logs.
The errors are the ones given by real servers (OpenLDAP 2.6 with ppolicy, Samba 4 AD).
"""
from unittest.mock import MagicMock

import ldap
import ldap.controls.ppolicy
import pytest

import app.manager.ldap.ClientLdap as mod
from app.manager.ldap.ClientLdap import AD_CAPABILITY_OID, ClientLdap, to_unicode_pwd
from app.utils import constants as cs
from app.utils import errors as err
from app.utils import exceptions as exc

DN = "uid=bob,ou=users,dc=example,dc=org"
OLD, NEW = "old-Secret1", "new-Secrét2"
PPOLICY_OID = ldap.controls.ppolicy.PasswordPolicyControl.controlType


def ldap_error(cls, info="", ppolicy_code=None):
    ctrls = [(PPOLICY_OID, 0, bytes([0x30, 3, 0x81, 1, ppolicy_code]))] if ppolicy_code is not None else []
    return cls({"desc": "x", "info": info, "ctrls": ctrls})


class Server:
    """Two connections: the one bound as the user (conn), and the one checking the new password (check)"""
    def __init__(self, monkeypatch, is_ad=False):
        self.conn, self.check = MagicMock(name="conn"), MagicMock(name="check")
        capabilities = {"supportedCapabilities": [AD_CAPABILITY_OID]} if is_ad else {}
        self.conn.search_s.return_value = [("", capabilities)]
        monkeypatch.setattr(mod.ldap, "initialize", lambda *_, **__: self.check)

    def client(self, **overrides) -> ClientLdap:
        params = {"ldap_host": "ldap", "ldap_port": 389, "ldap_enc": cs.SOCKET_ENC_PLAIN, "ldap_bind_dn": "cn=admin",
                  "ldap_bind_pwd": "x", "ldap_base_dn": "ou=users,dc=example,dc=org", "ldap_scope": cs.LDAP_SCOPE_SUB,
                  "ldap_uid": "uid", "ldap_id": "uid", "ldap_cn": "cn", "ldap_mails": ["mail"], "ldap_check_cert": cs.CERT_LEGACY}
        client = ClientLdap(**{**params, **overrides})
        client.ldap_conn, client.connected = self.conn, True
        return client


@pytest.fixture
def server(monkeypatch):
    return Server(monkeypatch)


@pytest.fixture
def ad_server(monkeypatch):
    return Server(monkeypatch, is_ad=True)


def change(client, old=OLD, new=NEW, known_dn=DN):
    client.change_password("bob", old, new, "example.org", known_dn=known_dn)


def refused(client, **kwargs) -> tuple:
    with pytest.raises(exc.PasswordChangeException) as e:
        change(client, **kwargs)
    return e.value.error, e.value.data


# ---- current password

def test_empty_password_is_never_sent(server):
    assert refused(server.client(), old="")[0] is err.ERROR_PWD_WRONG_CURRENT
    server.conn.simple_bind_s.assert_not_called()


def test_dn_built_when_unknown(server):
    change(server.client(), known_dn="")
    assert server.conn.simple_bind_s.call_args.args[0] == DN


@pytest.mark.parametrize("error, expected", [
    (ldap_error(ldap.INVALID_CREDENTIALS), (err.ERROR_PWD_WRONG_CURRENT, None)),
    (ldap_error(ldap.INVALID_CREDENTIALS, "80090308: LdapErr: DSID-0C0903A9, data 52e, v1db1"), (err.ERROR_PWD_WRONG_CURRENT, None)),
    (ldap_error(ldap.INVALID_CREDENTIALS, ppolicy_code=1), (err.ERROR_PWD_REFUSED_BY_LDAP, {"ppolicy": "accountLocked"})),
    (ldap_error(ldap.INVALID_CREDENTIALS, "80090308: LdapErr: DSID-0C0903A9, data 775, v1db1"),
     (err.ERROR_PWD_REFUSED_BY_LDAP, {"ppolicy": "accountLocked"})),
])
def test_bind_refused(server, error, expected):
    server.conn.simple_bind_s.side_effect = error
    assert refused(server.client()) == expected
    server.conn.passwd.assert_not_called()


def test_bind_other_error_is_not_a_wrong_password(server):
    server.conn.simple_bind_s.side_effect = ldap.SERVER_DOWN()
    with pytest.raises(exc.RequestException) as e:
        change(server.client())
    assert e.value.error is err.ERROR_LDAP_CANNOT_BIND


# ---- Password Modify

@pytest.mark.parametrize("settings, with_control", [({}, False), ({"ldap_pwd_policy": True}, True),
                                                    ({"ldap_pwd_policy": True, "ldap_pwd_algo": "ssha"}, True)])
def test_password_modify(server, settings, with_control):
    change(server.client(**settings))
    assert server.conn.passwd.call_args.args == (DN, OLD, NEW)
    assert bool(server.conn.passwd.call_args.kwargs["serverctrls"]) is with_control
    server.conn.modify_s.assert_not_called()
    assert server.check.simple_bind_s.call_args.args == (DN, NEW)


@pytest.mark.parametrize("error, expected", [
    *[(ldap_error(ldap.CONSTRAINT_VIOLATION, ppolicy_code=code), (err.ERROR_PWD_REFUSED_BY_LDAP, {"ppolicy": name}))
      for code, name in mod.PPOLICY_ERRORS.items()],
    # passwordModNotAllowed comes with an access error
    (ldap_error(ldap.INSUFFICIENT_ACCESS, ppolicy_code=3), (err.ERROR_PWD_REFUSED_BY_LDAP, {"ppolicy": "passwordModNotAllowed"})),
    (ldap_error(ldap.CONSTRAINT_VIOLATION), (err.ERROR_PWD_REFUSED_BY_LDAP, {"ppolicy": "insufficientPasswordQuality"})),
    (ldap_error(ldap.INSUFFICIENT_ACCESS), (err.ERROR_PWD_CHANGE_FAILED, None)),
    (ldap_error(ldap.UNWILLING_TO_PERFORM), (err.ERROR_PWD_CHANGE_FAILED, None)),
    (ldap_error(ldap.SERVER_DOWN), (err.ERROR_PWD_CHANGE_UNCERTAIN, None)),
    (ldap.TIMEOUT(), (err.ERROR_PWD_CHANGE_UNCERTAIN, None)),
])
def test_password_modify_refused(server, error, expected):
    server.conn.result3.side_effect = error
    assert refused(server.client(ldap_pwd_policy=True)) == expected


# ---- userPassword hashed by SOGo

def test_hashed_password(server):
    change(server.client(ldap_pwd_algo="ssha"))
    dn, [(operation, attribute, [value])] = server.conn.modify_s.call_args.args
    assert (dn, operation, attribute) == (DN, ldap.MOD_REPLACE, "userPassword")
    assert value.startswith(b"{SSHA}")
    server.conn.passwd.assert_not_called()


def test_hashed_password_not_writable(server):
    assert refused(server.client(ldap_pwd_algo="pbkdf2"))[0] is err.ERROR_PWD_ALGO_NOT_WRITABLE
    assert refused(server.client(ldap_pwd_algo="blf-crypt"), new="x" * 73) == (err.ERROR_PWD_POLICY, {"violations": ["len_max_bytes"]})
    server.conn.modify_s.assert_not_called()


def test_hash_unknown_by_the_server_is_undone(server):
    """The user must not be locked out by a hash that its server cannot read"""
    server.check.simple_bind_s.side_effect = [ldap_error(ldap.INVALID_CREDENTIALS), None]
    assert refused(server.client(ldap_pwd_algo="argon2id"))[0] is err.ERROR_PWD_CHANGE_FAILED
    assert server.conn.passwd.call_args.args == (DN, None, OLD)
    assert server.check.simple_bind_s.call_args.args == (DN, OLD)


def test_hash_unknown_by_the_server_not_undone(server):
    server.check.simple_bind_s.side_effect = ldap_error(ldap.INVALID_CREDENTIALS)
    server.conn.passwd.side_effect = ldap_error(ldap.INSUFFICIENT_ACCESS)
    assert refused(server.client(ldap_pwd_algo="argon2id"))[0] is err.ERROR_PWD_CHANGE_UNCERTAIN


# ---- check of the new password

def test_new_password_refused_after_the_change(server):
    server.check.simple_bind_s.side_effect = ldap_error(ldap.INVALID_CREDENTIALS)
    assert refused(server.client())[0] is err.ERROR_PWD_CHANGE_UNCERTAIN


def test_new_password_not_checked_is_a_success(server):
    """The server answered that the password is changed: losing it afterwards changes nothing"""
    server.check.simple_bind_s.side_effect = ldap.SERVER_DOWN()
    client = server.client()
    change(client)
    assert client.ldap_conn is server.conn


# ---- Active Directory

@pytest.mark.parametrize("enc", [cs.SOCKET_ENC_IMPLICIT_TLS, cs.SOCKET_ENC_EXPLICIT_TLS])
def test_ad(ad_server, enc):
    change(ad_server.client(ldap_enc=enc, ldap_pwd_policy=True, ldap_pwd_algo="ssha", ldap_pwd_update_samba=True))
    ad_server.conn.modify_s.assert_called_once_with(DN, [(ldap.MOD_DELETE, "unicodePwd", [f'"{OLD}"'.encode("utf-16-le")]),
                                                         (ldap.MOD_ADD, "unicodePwd", [f'"{NEW}"'.encode("utf-16-le")])])
    ad_server.conn.passwd.assert_not_called()


def test_ad_needs_tls(ad_server):
    assert refused(ad_server.client())[0] is err.ERROR_PWD_CHANGE_FAILED
    ad_server.conn.modify_s.assert_not_called()


@pytest.mark.parametrize("error, expected", [
    (ldap_error(ldap.CONSTRAINT_VIOLATION, "0000052D: Constraint violation - check_password_restrictions: too short"),
     (err.ERROR_PWD_REFUSED_BY_LDAP, {"ppolicy": "insufficientPasswordQuality"})),
    (ldap_error(ldap.UNWILLING_TO_PERFORM, "0000052D: SvcErr: DSID-031A12D2, problem 5003 (WILL_NOT_PERFORM), data 0"),
     (err.ERROR_PWD_REFUSED_BY_LDAP, {"ppolicy": "insufficientPasswordQuality"})),
    (ldap_error(ldap.CONSTRAINT_VIOLATION, "00000056: Constraint violation - The old password specified doesn't match!"),
     (err.ERROR_PWD_WRONG_CURRENT, None)),
    (ldap_error(ldap.UNWILLING_TO_PERFORM, "0000001F: SvcErr"), (err.ERROR_PWD_CHANGE_FAILED, None)),
])
def test_ad_refused(ad_server, error, expected):
    ad_server.conn.modify_s.side_effect = error
    assert refused(ad_server.client(ldap_enc=cs.SOCKET_ENC_IMPLICIT_TLS)) == expected


def test_root_dse_not_readable_is_not_ad(server):
    server.conn.search_s.side_effect = ldap_error(ldap.INSUFFICIENT_ACCESS)
    change(server.client())
    server.conn.passwd.assert_called_once()


# ---- Samba 3 attributes

def test_samba(server):
    change(server.client(ldap_pwd_update_samba=True), new="password")
    _, changes = server.conn.modify_s.call_args.args
    values = {attribute: value for _, attribute, value in changes}
    assert values["sambaNTPassword"] == [b"8846F7EAEE8FB117AD06BDD830B7586C"]
    assert values["sambaLMPassword"] is None
    assert values["sambaPwdLastSet"][0].isdigit()


def test_samba_failure_is_not_a_failed_change(server):
    server.conn.modify_s.side_effect = ldap_error(ldap.OBJECT_CLASS_VIOLATION)
    change(server.client(ldap_pwd_update_samba=True))


# ---- secrets

@pytest.mark.parametrize("settings", [{}, {"ldap_pwd_algo": "plain"}, {"ldap_pwd_update_samba": True}])
def test_values_given_to_python_ldap_are_hidden(server, settings):
    """python-ldap writes the repr of its arguments at DEBUG"""
    change(server.client(**settings))
    calls = repr(server.conn.mock_calls) + repr(server.check.mock_calls)
    assert OLD not in calls and NEW not in calls and ascii(NEW)[1:-1] not in calls
    assert mod.samba_nt_hash(NEW) not in calls
    assert repr(to_unicode_pwd(NEW)) == "SecretBytes('***')"
