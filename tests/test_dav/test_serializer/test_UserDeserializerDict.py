"""Unit tests for UserDeserializerDict - the account of a password check read back, without password."""

from app.dav.serializer.UserDeserializerDict import UserDeserializerDict

ACCOUNT = {
    "login": "alice",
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
    "imap_host": "imap.example.org",
    "access": {"calendar": True, "mail": False, "contact": True},
}

# ========== Tests for deserialize ==========


def test_account_authenticated_without_password():
    user = UserDeserializerDict().deserialize(ACCOUNT)
    assert (user.uid, user.domain, user.is_domainless, user.source_id) == ("alice", "example.org", False, "ldap")
    assert (user.cn, user.mail, user.extra_mail, user.unit) == (
        "Alice Martin",
        "alice@example.org",
        ["a.martin@example.org"],
        "team",
    )
    assert (user.login_mail_server, user.login_mail_outgoing, user.login_mail_filtering, user.imap_host) == (
        "alice",
        "alice-smtp",
        "alice-sieve",
        "imap.example.org",
    )
    assert (user.access.calendar, user.access.mail, user.access.contact) == (True, False, True)
    assert user.authenticated
    assert user.password == ""


def test_empty_domain_kept():
    # User() takes the domain of the uid when it is given none: the domain the user source found stays empty
    user = UserDeserializerDict().deserialize({**ACCOUNT, "login": "alice@example.org", "domain": ""})
    assert user.domain == ""
