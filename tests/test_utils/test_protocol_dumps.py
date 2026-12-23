"""
Protocol logs of imaplib, smtplib, sievelib and python-ldap: off by default, written through the SOGo loggers
when they are at DEBUG, never during the authentication (credentials).
"""
from logging import DEBUG, Handler, LogRecord
from pprint import pformat
from unittest.mock import MagicMock, patch

import imaplib
import pytest
from sievelib.managesieve import Client

import app.manager.ldap.ClientLdap as ldap_mod
from app.manager.ldap.ClientLdap import ClientLdap, _log_entries
from app.manager.mail.ClientImap import ClientImap
from app.manager.mail.ClientSieve import _TlsSieveClient
from app.manager.outgoing.ClientSmtp import ClientSmtp
from app.utils import constants as cs
from app.utils.logger.logger import (PROTOCOL_LINE_MAX, log_protocol, logger_imap, logger_ldap,
                                     logger_mail_outgoing, logger_sieve, set_logger_levels)
from app.utils.strings import SecretString


class _ListHandler(Handler):
    def __init__(self) -> None:
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record: LogRecord) -> None:
        if record.levelno == DEBUG: #Protocol lines only, not the INFO lines of the clients
            self.messages.append(record.getMessage())


@pytest.fixture
def captured():
    """Messages written by the protocol loggers"""
    handler = _ListHandler()
    for log in (logger_imap, logger_ldap, logger_mail_outgoing, logger_sieve):
        log.addHandler(handler)
    yield handler.messages
    for log in (logger_imap, logger_ldap, logger_mail_outgoing, logger_sieve):
        log.removeHandler(handler)
    set_logger_levels({})


def _debug_on():
    set_logger_levels({"imap": DEBUG, "ldap": DEBUG, "mailoutgoing": DEBUG, "sieve": DEBUG})


def _ldap_client() -> ClientLdap:
    return ClientLdap(ldap_host="ldap.example.org", ldap_port=389, ldap_enc="none",
                      ldap_bind_dn="cn=admin,dc=example,dc=org", ldap_bind_pwd="secret",
                      ldap_base_dn="ou=users,dc=example,dc=org", ldap_scope=cs.LDAP_SCOPE_SUB,
                      ldap_uid="uid", ldap_id="uid", ldap_cn="cn", ldap_mails=["mail"])


def _imap_client() -> ClientImap:
    return ClientImap(server="imap.example.org", port=143, encryption=cs.SOCKET_ENC_PLAIN, auth_mech="login",
                      folders_map={})


def _smtp_client() -> ClientSmtp:
    return ClientSmtp(server="smtp.example.com", port=25, encryption=cs.SOCKET_ENC_PLAIN, auth_mech="plain")


# --------------------------------------------------------------------------- default levels: everything off

def test_default_all_off(captured):
    assert imaplib.Debug == 0  # type: ignore[attr-defined]

    imap_conn = MagicMock(debug=0)
    with patch("app.manager.mail.ClientImap.imaplib.IMAP4", return_value=imap_conn):
        _imap_client().connect()
    assert imap_conn.debug == 0

    smtp_conn = MagicMock()
    with patch("app.manager.outgoing.ClientSmtp.smtplib.SMTP", return_value=smtp_conn):
        _smtp_client().connect()
    smtp_conn.set_debuglevel.assert_not_called()

    with patch.object(ldap_mod.ldap, "initialize", return_value=MagicMock()) as init:
        _ldap_client().connect()
    assert init.call_args.kwargs["trace_level"] == 0

    sieve = _TlsSieveClient("sieve.example.org", 4190, MagicMock())
    sieve._Client__dprint(b"Command: LISTSCRIPTS")  # pylint: disable=protected-access
    _log_entries([("uid=jdoe", {"cn": [b"John"]})])
    assert not captured


# --------------------------------------------------------------------------- DEBUG: through the SOGo loggers

def test_imap_protocol_log(captured):
    _debug_on()
    imap_conn = MagicMock(debug=0)
    with patch("app.manager.mail.ClientImap.imaplib.IMAP4", return_value=imap_conn):
        _imap_client().connect()
    assert imap_conn.debug == 4
    imap_conn._mesg("> b'ABCD1 SELECT INBOX'")  # pylint: disable=protected-access
    assert captured == ["> b'ABCD1 SELECT INBOX'"]


def test_smtp_protocol_log_off_during_auth(captured):
    _debug_on()
    smtp_conn = MagicMock(debuglevel=0)
    smtp_conn.set_debuglevel.side_effect = lambda level: setattr(smtp_conn, "debuglevel", level)
    levels_at_auth = []
    smtp_conn.docmd.side_effect = lambda *args: levels_at_auth.append(smtp_conn.debuglevel) or (235, b"OK")
    client = _smtp_client()
    with patch("app.manager.outgoing.ClientSmtp.smtplib.SMTP", return_value=smtp_conn):
        client.connect()
    assert smtp_conn.debuglevel == 1
    smtp_conn._print_debug("send:", "'MAIL FROM:<jdoe@example.org>'")  # pylint: disable=protected-access
    assert captured == ["send: 'MAIL FROM:<jdoe@example.org>'"]

    client.login("jdoe", "topsecret")
    assert levels_at_auth == [0]
    assert smtp_conn.debuglevel == 1


def test_sieve_protocol_log_off_during_auth(captured, monkeypatch):
    _debug_on()
    sieve = _TlsSieveClient("sieve.example.org", 4190, MagicMock())

    def fake_authenticate(self, *args, **kwargs):
        self._Client__dprint(b'Command: AUTHENTICATE "PLAIN" "dG9wc2VjcmV0"')  # pylint: disable=protected-access
        return True
    monkeypatch.setattr(Client, "_Client__authenticate", fake_authenticate)

    sieve._Client__dprint(b"Command: LISTSCRIPTS")  # pylint: disable=protected-access
    assert sieve._Client__authenticate("jdoe", "topsecret")  # pylint: disable=protected-access
    sieve._Client__dprint(b"Command: LOGOUT")  # pylint: disable=protected-access
    assert captured == ["Command: LISTSCRIPTS", "Command: LOGOUT"]


def test_ldap_protocol_log_hides_secrets(captured):
    _debug_on()
    with patch.object(ldap_mod.ldap, "initialize", return_value=MagicMock()) as init:
        _ldap_client().connect()
    assert init.call_args.kwargs["trace_level"] == 1
    #What python-ldap writes for simple_bind (trace level 1): the password is a SecretString
    init.call_args.kwargs["trace_file"].write(pformat((("cn=admin,dc=example,dc=org", SecretString("topsecret")), {})))
    _log_entries([("uid=jdoe", {"cn": [b"John"], "userPassword": [b"{SSHA}hash"]})])
    assert len(captured) == 2
    assert all("topsecret" not in line and "hash" not in line for line in captured)
    assert "John" in captured[1]


def test_long_protocol_line_is_cut(captured):
    _debug_on()
    log_protocol(logger_imap, "x" * (PROTOCOL_LINE_MAX + 10))
    assert captured == ["x" * PROTOCOL_LINE_MAX + f"... ({PROTOCOL_LINE_MAX + 10} chars)"]


def test_imap_protocol_log_off_during_login():
    client = _imap_client()
    conn = MagicMock(debug=4, state="NONAUTH")
    levels_at_login = []
    conn.login.side_effect = lambda *args: levels_at_login.append(conn.debug) or ("OK", [b"Logged in"])
    client.connection = conn
    client.connected = True
    try:
        client.login("jdoe", "topsecret")
    except Exception:  # pylint: disable=broad-exception-caught
        pass #What follows the login (capabilities...) is not the point here
    assert levels_at_login == [0]
