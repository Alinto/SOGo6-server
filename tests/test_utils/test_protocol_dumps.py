"""
The protocol dumps of imaplib, python-ldap and smtplib write to stdout/stderr, outside logging, and hold
passwords and mail contents. They must stay off whatever the SOGo logger levels or user traces.
"""
from logging import DEBUG
from unittest.mock import MagicMock, patch

import imaplib

import app.manager.ldap.ClientLdap as ldap_mod
import app.manager.mail.ClientImap  # noqa: F401  # pylint: disable=unused-import  # sets imaplib.Debug on import
from app.manager.ldap.ClientLdap import ClientLdap
from app.manager.outgoing.ClientSmtp import ClientSmtp
from app.utils import constants as cs
from app.utils.logger.logger import LOGGERS, set_logger_levels


def setup_function():
    set_logger_levels({name: DEBUG for name in LOGGERS})


def teardown_function():
    set_logger_levels({})


def test_imaplib_dump_off():
    assert imaplib.Debug == 0  # type: ignore[attr-defined]


def test_ldap_trace_off():
    client = ClientLdap(ldap_host="ldap.example.org", ldap_port=389, ldap_enc="none",
                        ldap_bind_dn="cn=admin,dc=example,dc=org", ldap_bind_pwd="secret",
                        ldap_base_dn="ou=users,dc=example,dc=org", ldap_scope=cs.LDAP_SCOPE_SUB,
                        ldap_uid="uid", ldap_id="uid", ldap_cn="cn", ldap_mails=["mail"])
    with patch.object(ldap_mod.ldap, "initialize", return_value=MagicMock()) as init:
        client.connect()
    assert init.call_args.kwargs["trace_level"] == 0


def test_smtp_debug_off():
    conn = MagicMock()
    with patch("app.manager.outgoing.ClientSmtp.smtplib.SMTP", return_value=conn):
        ClientSmtp(server="smtp.example.com", port=25, encryption=cs.SOCKET_ENC_PLAIN, auth_mech="plain").connect()
    conn.set_debuglevel.assert_not_called()
