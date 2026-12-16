"""Unit tests for DavLoginCache - the cache is a fake."""

import json
from unittest.mock import patch

import pytest

from app.auth.User import User
from app.dav.DavLoginCache import DavLoginCache

AES_KEY = "process-aes-key"


class FakeCache:
    def __init__(self):
        self.keys = {}
        self.ttls = {}

    def get(self, key, expected_type):
        return self.keys.get(key)

    def set(self, key, value, ttl):
        self.keys[key] = value
        self.ttls[key] = ttl
        return True


@pytest.fixture(autouse=True)
def encryption_key():
    with patch("app.dav.DavLoginCache.get_encryption_key", return_value=b"k" * 32):
        yield


def _account():
    user = User("alice@example.org", "secret", cn="Alice Martin")
    user.authenticated = True
    user.source_id = "ldap"
    user.mail = "alice@example.org"
    user.login_mail_outgoing = "alice-smtp"
    return user


# ========== Tests for get_user and record_user ==========


def test_unknown_password_missed():
    assert DavLoginCache(FakeCache(), aes_key=AES_KEY).get_user(login="alice@example.org", password="secret") is None


def test_recorded_account_found():
    login_cache = DavLoginCache(FakeCache(), aes_key=AES_KEY)
    login_cache.record_user(login="alice@example.org", password="secret", user=_account())
    user = login_cache.get_user(login="alice@example.org", password="secret")
    assert (user.uid, user.domain, user.cn, user.login_mail_outgoing) == (
        "alice@example.org",
        "example.org",
        "Alice Martin",
        "alice-smtp",
    )
    assert user.password == "secret"
    assert user.authenticated


@pytest.mark.parametrize("login, password", [("alice@example.org", "other"), ("bob@example.org", "secret")])
def test_other_credentials_missed(login, password):
    login_cache = DavLoginCache(FakeCache(), aes_key=AES_KEY)
    login_cache.record_user(login="alice@example.org", password="secret", user=_account())
    assert login_cache.get_user(login=login, password=password) is None


def test_password_kept_nowhere():
    cache = FakeCache()
    DavLoginCache(cache, aes_key=AES_KEY).record_user(login="alice@example.org", password="secret", user=_account())
    [(key, value)] = cache.keys.items()
    assert key.startswith("dav_login_checked:")
    assert "secret" not in key and "alice" not in key
    assert "secret" not in json.dumps(value)
    assert cache.ttls[key] == 300


def test_fingerprint_keyed_by_the_encryption_key_given():
    with patch("app.dav.DavLoginCache.get_encryption_key", return_value=b"k" * 32) as derive:
        DavLoginCache(FakeCache(), aes_key="process-aes-key").get_user(login="alice@example.org", password="secret")
    derive.assert_called_with("process-aes-key")
