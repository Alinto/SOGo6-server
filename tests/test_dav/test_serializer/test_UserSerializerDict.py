"""Unit tests for UserSerializerDict - the account found by a password check, without the password."""

import json

from app.auth.User import User
from app.dav.serializer.UserSerializerDict import UserSerializerDict


def _user():
    user = User("alice@example.org", "secret", cn="Alice Martin")
    user.source_id = "ldap"
    user.mail = "alice@example.org"
    user.extra_mail = ["a.martin@example.org"]
    user.unit = "team"
    user.login_mail_server = "alice"
    user.login_mail_outgoing = "alice-smtp"
    user.login_mail_filtering = "alice-sieve"
    user.access.mail = False
    user.extra_info = {"telephone": ["+33 1 23 45 67 89"]}
    return user


# ========== Tests for serialize ==========


def test_account_without_password():
    data = UserSerializerDict().serialize(_user())
    assert data == {
        "login": "alice@example.org",
        "is_domainless": False,
        "domain": "example.org",
        "source_id": "ldap",
        "full_name": "Alice Martin",
        "mail": "alice@example.org",
        "aliases": ["a.martin@example.org"],
        "unit": "team",
        "login_mail_server": "alice",
        "login_mail_outgoing": "alice-smtp",
        "login_mail_filtering": "alice-sieve",
        "imap_host": "",
        "access": {"calendar": True, "mail": False, "contact": True},
    }
    assert "secret" not in json.dumps(data)
