"""Unit tests for DavAuthenticator - the auth interface, the login limiter and the settings are fakes."""
from dataclasses import replace

from base64 import b64encode
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.auth.User import User, UserAnonymous
from app.config.settings.DomainSettings import AuthSettings, CalendarContactSettings, UserModuleSettings
from app.config.settings.SystemSettings import SystemSettings
from app.dav.DavAuthenticator import DavAuthenticator
from app.dav.model.DavRequest import DavRequest
from app.manager.dav.protocol.model.enums.DavClient import DavClient
from app.utils import errors as err
from app.utils.exceptions import RequestException

USER_DOMAIN = {
    AuthSettings.subparent: {"SOGO_D_AUTH_TYPE": "plain", "SOGO_D_LOGIN_CHECK_MAX_ATTEMPT": 5},
    CalendarContactSettings.subparent: {"SOGO_D_CALDAV_ENABLED": True},
}
OPENID_DOMAIN = {AuthSettings.subparent: {"SOGO_D_AUTH_TYPE": "openid"}}
CACHE = SimpleNamespace()
AES_KEY = "process-aes-key"
SYSTEM = {SystemSettings.subparent: {}}


class FakeInterfaceAuthUser:
    def __init__(self):
        self.result = True
        self.domain = None
        self.checked = []
        self.onboarded = []

    def check_user(self, user):
        self.checked.append((user.uid, user.password))
        if not self.result:
            return False, UserAnonymous()
        found = User(user.uid, user.password)
        found.authenticated = True
        if self.domain is not None:
            found.domain = self.domain
        return True, found

    def onboard_user_and_fill_info(self, user, cache):
        self.onboarded.append((user.domain, cache))
        user.cn = "Alice"


class FakeLoginLimiter:
    def __init__(self):
        self.blocked = False
        self.checked = []
        self.failures = []

    def check_not_blocked(self, login, auth_settings):
        self.checked.append((login, auth_settings.SOGO_D_LOGIN_CHECK_MAX_ATTEMPT))
        if self.blocked:
            raise RequestException(error=err.ERROR_DAV_LOGIN_BLOCKED)

    def record_failure(self, login, password, auth_settings):
        self.failures.append((login, password, auth_settings.SOGO_D_LOGIN_CHECK_MAX_ATTEMPT))


class FakeLoginCache:
    def __init__(self):
        self.users = {}
        self.recorded = []

    def get_user(self, login, password):
        return self.users.get((login, password))

    def record_user(self, login, password, user):
        self.recorded.append((login, password, user.uid))


@pytest.fixture
def env():
    interface = FakeInterfaceAuthUser()
    limiter = FakeLoginLimiter()
    login_cache = FakeLoginCache()
    with (
        patch("app.dav.DavAuthenticator.InterfaceAuthUser", return_value=interface) as interface_class,
        patch("app.dav.DavAuthenticator.DavLoginLimiter", return_value=limiter) as limiter_class,
        patch("app.dav.DavAuthenticator.DavLoginCache", return_value=login_cache),
        patch("app.dav.DavAuthenticator.init_get_system_and_default_domain_settings", return_value=(SYSTEM, {})),
        patch("app.dav.DavAuthenticator.init_get_user_domain_settings", return_value=USER_DOMAIN),
    ):
        yield SimpleNamespace(
            interface=interface,
            interface_class=interface_class,
            limiter=limiter,
            limiter_class=limiter_class,
            login_cache=login_cache,
        )


def _authenticator(require_secure=True):
    return DavAuthenticator(SimpleNamespace(SOGO_AES_ENC_KEY=AES_KEY), require_secure=require_secure)


def _request(credentials="alice@example.org:secret", secure=True, root="/dav/"):
    headers = {}
    if credentials is not None:
        headers["authorization"] = "Basic " + b64encode(credentials.encode("utf-8")).decode("ascii")
    return DavRequest(method="PROPFIND", path="", root=root, headers=headers, secure=secure)


def _cached_account(domain="example.org"):
    user = User("alice@example.org", "secret", domain=domain)
    user.authenticated = True
    return user


# ========== Tests for the request checks ==========


def test_insecure_connection_refused(env):
    with pytest.raises(RequestException) as ex:
        _authenticator().authenticate(_request(secure=False), CACHE)
    assert ex.value.error is err.ERROR_DAV_INSECURE_CONNECTION
    assert not env.interface.checked


def test_insecure_connection_allowed_in_dev(env):
    context = _authenticator(require_secure=False).authenticate(_request(secure=False), CACHE)
    assert context.account.user.authenticated


def test_missing_credentials(env):
    with pytest.raises(RequestException) as ex:
        _authenticator().authenticate(_request(credentials=None), CACHE)
    assert ex.value.error is err.ERROR_AUTHENTICATED_ROUTE


@pytest.mark.parametrize("header", ["Bearer abc", "Basic !!!", "Basic " + b64encode(b"no-colon").decode("ascii")])
def test_malformed_credentials(env, header):
    request = DavRequest(method="PROPFIND", path="", headers={"authorization": header}, secure=True)
    with pytest.raises(RequestException) as ex:
        _authenticator().authenticate(request, CACHE)
    assert ex.value.error is err.ERROR_WRONG_AUTHORIZATION_TYPE


def test_password_split_on_first_colon(env):
    _authenticator().authenticate(_request(credentials="alice@example.org:pa:ss"), CACHE)
    assert env.interface.checked == [("alice@example.org", "pa:ss")]


def test_empty_password_refused(env):
    with pytest.raises(RequestException) as ex:
        _authenticator().authenticate(_request(credentials="alice@example.org:"), CACHE)
    assert ex.value.error is err.ERROR_LOGIN_FAILED
    assert not env.interface.checked


@pytest.mark.parametrize(
    "login",
    [
        "a*@example.org",
        "alice)(uid=*@example.org",
        "uid=alice,dc=org",
        "alice@example.org@other.org",
        "ali\x00ce@example.org",
        "alice\u200b@example.org",
        "alice@example.org ",
        "alice @example.org",
        "#616c696365@example.org",
        "ali/ce@example.org",
    ],
)
def test_login_altering_queries_refused(env, login):
    with pytest.raises(RequestException) as ex:
        _authenticator().authenticate(_request(credentials=login + ":secret"), CACHE)
    assert ex.value.error is err.ERROR_LOGIN_FAILED
    assert not env.interface.checked


@pytest.mark.parametrize(
    "system, login",
    [
        ({}, "alice"),
        ({"SOGO_S_REJECT_UNKNOWN_DOMAIN": True, "SOGO_S_KNOWN_DOMAIN": ["example.com"]}, "alice@example.org"),
    ],
)
def test_login_refused_by_domain_rules(env, system, login):
    with patch(
        "app.dav.DavAuthenticator.init_get_system_and_default_domain_settings",
        return_value=({SystemSettings.subparent: system}, {}),
    ):
        with pytest.raises(RequestException) as ex:
            _authenticator().authenticate(_request(credentials=login + ":secret"), CACHE)
    assert ex.value.error is err.ERROR_LOGIN_FAILED
    assert not env.interface.checked


def test_known_domain_with_other_case_allowed(env):
    system = {"SOGO_S_REJECT_UNKNOWN_DOMAIN": True, "SOGO_S_KNOWN_DOMAIN": ["Example.ORG"]}
    with patch(
        "app.dav.DavAuthenticator.init_get_system_and_default_domain_settings",
        return_value=({SystemSettings.subparent: system}, {}),
    ):
        _authenticator().authenticate(_request(credentials="alice@example.org:secret"), CACHE)
    assert env.interface.checked == [("alice@example.org", "secret")]


def test_domainless_login_allowed(env):
    with patch(
        "app.dav.DavAuthenticator.init_get_system_and_default_domain_settings",
        return_value=({SystemSettings.subparent: {"SOGO_S_DOMAINLESS_LOGIN": True}}, {}),
    ):
        _authenticator().authenticate(_request(credentials="alice:secret"), CACHE)
    assert env.interface.checked == [("alice", "secret")]


def test_login_domain_lowered(env):
    _authenticator().authenticate(_request(credentials="Alice+tag@Example.ORG:secret"), CACHE)
    assert env.interface.checked == [("Alice+tag@example.org", "secret")]


# ========== Tests for the login limiter ==========


def test_blocked_login_refused(env):
    env.limiter.blocked = True
    with pytest.raises(RequestException) as ex:
        _authenticator().authenticate(_request(), CACHE)
    assert ex.value.error is err.ERROR_DAV_LOGIN_BLOCKED
    assert not env.interface.checked


def test_wrong_password_recorded(env):
    env.interface.result = False
    with pytest.raises(RequestException) as ex:
        _authenticator().authenticate(_request(credentials="alice@Example.org:wrong"), CACHE)
    assert ex.value.error is err.ERROR_LOGIN_FAILED
    assert env.limiter.failures == [("alice@example.org", "wrong", 5)]
    assert not env.interface.onboarded


def test_right_password_not_recorded(env):
    _authenticator().authenticate(_request(), CACHE)
    assert env.limiter_class.call_args.args == (CACHE,)
    assert env.limiter.checked == [("alice@example.org", 5)]
    assert not env.limiter.failures


# ========== Tests for the user source check ==========


def test_context_with_filled_user(env):
    context = _authenticator().authenticate(_request(), CACHE)
    assert context.account.user.cn == "Alice"
    assert context.account.user.password == "secret"
    assert context.user_domain_settings is USER_DOMAIN
    assert context.cache is CACHE
    assert context.account.alias is None
    assert context.account.root == "/dav/"
    assert env.interface.onboarded == [("example.org", CACHE)]
    assert env.interface_class.call_args.kwargs["default_domain"] is USER_DOMAIN


def test_context_with_the_client_of_the_request(env):
    request = _request()
    request.headers["user-agent"] = "CalDavSynchronizer/4.7"
    assert _authenticator().authenticate(request, CACHE).client == DavClient.OUTLOOK
    assert _authenticator().authenticate(_request(), CACHE).client == DavClient.GENERIC


def test_identity_provider_domain_refused(env):
    with patch("app.dav.DavAuthenticator.init_get_user_domain_settings", return_value=OPENID_DOMAIN):
        with pytest.raises(RequestException) as ex:
            _authenticator().authenticate(_request(), CACHE)
    assert ex.value.error is err.ERROR_DAV_PASSWORD_LOGIN_DISABLED
    assert not env.limiter.checked
    assert not env.interface.checked


def test_identity_provider_domain_of_account_refused(env):
    env.interface.domain = "sso.example.org"
    with patch(
        "app.dav.DavAuthenticator.init_get_user_domain_settings", side_effect=[USER_DOMAIN, OPENID_DOMAIN]
    ) as settings:
        with pytest.raises(RequestException) as ex:
            _authenticator().authenticate(_request(), CACHE)
    assert ex.value.error is err.ERROR_LOGIN_FAILED
    assert settings.call_args.args[0].domain == "sso.example.org"
    assert env.limiter.failures == [("alice@example.org", "secret", 5)]
    assert not env.interface.onboarded


def test_caldav_disabled_domain_refused(env):
    disabled = {**USER_DOMAIN, CalendarContactSettings.subparent: {"SOGO_D_CALDAV_ENABLED": False}}
    with patch("app.dav.DavAuthenticator.init_get_user_domain_settings", return_value=disabled):
        with pytest.raises(RequestException) as ex:
            _authenticator().authenticate(_request(), CACHE)
    assert ex.value.error is err.ERROR_DAV_CALDAV_DISABLED
    assert not env.limiter.checked
    assert not env.interface.checked


def test_caldav_disabled_domain_of_account_refused(env):
    env.interface.domain = "other.example.org"
    disabled = {**USER_DOMAIN, CalendarContactSettings.subparent: {"SOGO_D_CALDAV_ENABLED": False}}
    with patch(
        "app.dav.DavAuthenticator.init_get_user_domain_settings", side_effect=[USER_DOMAIN, disabled]
    ) as settings:
        with pytest.raises(RequestException) as ex:
            _authenticator().authenticate(_request(), CACHE)
    assert ex.value.error is err.ERROR_LOGIN_FAILED
    assert settings.call_args.args[0].domain == "other.example.org"
    assert env.limiter.failures == [("alice@example.org", "secret", 5)]
    assert not env.interface.onboarded


def test_account_domain_reloaded_lowercased(env):
    env.interface.domain = "Other.Example.org"
    other_domain = {
        AuthSettings.subparent: {"SOGO_D_AUTH_TYPE": "plain"},
        CalendarContactSettings.subparent: {"SOGO_D_CALDAV_ENABLED": True},
    }
    with patch(
        "app.dav.DavAuthenticator.init_get_user_domain_settings", side_effect=[USER_DOMAIN, other_domain]
    ) as settings:
        context = _authenticator().authenticate(_request(), CACHE)
    assert settings.call_args.args[0].domain == "other.example.org"
    assert context.user_domain_settings is other_domain
    assert env.interface_class.call_args.kwargs["default_domain"] is other_domain
    assert env.interface.onboarded == [("other.example.org", CACHE)]


def test_account_domain_with_other_case_not_reloaded(env):
    env.interface.domain = "Example.org"
    with patch("app.dav.DavAuthenticator.init_get_user_domain_settings", return_value=USER_DOMAIN) as settings:
        _authenticator().authenticate(_request(), CACHE)
    assert settings.call_count == 1
    assert env.interface_class.call_count == 1


# ========== Tests for the account alias ==========


def test_account_alias(env):
    context = _authenticator().authenticate(_request(credentials="alice@Example.org!Work:secret"), CACHE)
    assert env.interface.checked == [("alice@example.org", "secret")]
    assert context.account.alias == "Work"


def test_account_alias_failure_counted_for_login(env):
    env.interface.result = False
    with pytest.raises(RequestException):
        _authenticator().authenticate(_request(credentials="alice@example.org!work:wrong"), CACHE)
    assert env.limiter.checked == [("alice@example.org", 5)]
    assert env.limiter.failures == [("alice@example.org", "wrong", 5)]


def test_account_alias_split_on_first_separator(env):
    with patch(
        "app.dav.DavAuthenticator.init_get_system_and_default_domain_settings",
        return_value=({SystemSettings.subparent: {"SOGO_S_DOMAINLESS_LOGIN": True}}, {}),
    ):
        context = _authenticator().authenticate(_request(credentials="alice!x@example.org:secret"), CACHE)
    assert env.interface.checked == [("alice", "secret")]
    assert context.account.alias == "x@example.org"


@pytest.mark.parametrize("login", ["alice@example.org!", "!work", "alice@example.org!wo/rk", "alice@example.org!wo rk"])
def test_malformed_account_alias_refused(env, login):
    with pytest.raises(RequestException) as ex:
        _authenticator().authenticate(_request(credentials=login + ":secret"), CACHE)
    assert ex.value.error is err.ERROR_LOGIN_FAILED
    assert not env.interface.checked


# ========== Tests for the root ==========


def test_sogo5_root_kept(env):
    context = _authenticator().authenticate(_request(root="/SOGo/dav/"), CACHE)
    assert context.account.root == "/SOGo/dav/"


# ========== Tests for the login cache ==========


def test_password_cached_not_checked_again(env):
    env.login_cache.users[("alice@example.org", "secret")] = _cached_account()
    context = _authenticator().authenticate(_request(), CACHE)
    assert not env.interface.checked
    assert not env.login_cache.recorded
    assert context.account.user.password == "secret"
    assert env.interface.onboarded == [("example.org", CACHE)]


def test_password_checked_cached(env):
    _authenticator().authenticate(_request(), CACHE)
    assert env.interface.checked == [("alice@example.org", "secret")]
    assert env.login_cache.recorded == [("alice@example.org", "secret", "alice@example.org")]


def test_wrong_password_not_cached(env):
    env.interface.result = False
    with pytest.raises(RequestException):
        _authenticator().authenticate(_request(), CACHE)
    assert not env.login_cache.recorded


def test_blocked_login_refused_with_password_cached(env):
    env.login_cache.users[("alice@example.org", "secret")] = _cached_account()
    env.limiter.blocked = True
    with pytest.raises(RequestException) as ex:
        _authenticator().authenticate(_request(), CACHE)
    assert ex.value.error is err.ERROR_DAV_LOGIN_BLOCKED


def test_account_domain_refusal_with_password_cached(env):
    env.login_cache.users[("alice@example.org", "secret")] = _cached_account(domain="other.example.org")
    disabled = {**USER_DOMAIN, CalendarContactSettings.subparent: {"SOGO_D_CALDAV_ENABLED": False}}
    with patch("app.dav.DavAuthenticator.init_get_user_domain_settings", side_effect=[USER_DOMAIN, disabled]):
        with pytest.raises(RequestException) as ex:
            _authenticator().authenticate(_request(), CACHE)
    assert ex.value.error is err.ERROR_LOGIN_FAILED
    assert not env.interface.checked
    assert not env.interface.onboarded


def test_origin_kept(env):
    request = replace(_request(), origin="https://dav.example.org")
    assert _authenticator().authenticate(request, CACHE).account.origin == "https://dav.example.org"


# ========== Tests for public_context ==========

PUBLIC_DOMAIN = {
    **USER_DOMAIN,
    CalendarContactSettings.subparent: {"SOGO_D_CALDAV_ENABLED": True, "SOGO_D_CALDAV_PUBLIC_ACCESS_ENABLE": True},
}


def test_public_context_anonymous_of_the_domain(env):
    """No credentials: the anonymous user of the domain of the address, which opens its public access."""
    with patch("app.dav.DavAuthenticator.init_get_user_domain_settings", return_value=PUBLIC_DOMAIN) as settings:
        context = _authenticator().public_context(
            request=_request(credentials=None, secure=False), address="Bob@Example.ORG", cache=CACHE
        )
    assert settings.call_args.args[0].domain == "example.org"
    assert isinstance(context.account.user, UserAnonymous) and not context.account.user.authenticated
    assert context.account.user.domain == "example.org"
    assert (context.user_domain_settings, context.cache, context.account.root) == (PUBLIC_DOMAIN, CACHE, "/dav/")
    assert not env.interface.checked and not env.limiter.checked


@pytest.mark.parametrize(
    "calendar",
    [{"SOGO_D_CALDAV_ENABLED": True}, {"SOGO_D_CALDAV_ENABLED": False, "SOGO_D_CALDAV_PUBLIC_ACCESS_ENABLE": True}],
)
def test_public_context_closed_domain_not_found(env, calendar):
    closed = {**USER_DOMAIN, CalendarContactSettings.subparent: calendar}
    with patch("app.dav.DavAuthenticator.init_get_user_domain_settings", return_value=closed):
        with pytest.raises(RequestException) as ex:
            _authenticator().public_context(request=_request(credentials=None), address="bob@example.org", cache=CACHE)
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND


@pytest.mark.parametrize("address", ["*@example.org", "bob@a@example.org", "#bob@example.org", "bob"])
def test_public_context_address_refused_not_found(env, address):
    """An address refused as a login (wildcard of the user sources, no domain) is unknown, before any setting."""
    with patch("app.dav.DavAuthenticator.init_get_user_domain_settings") as settings:
        with pytest.raises(RequestException) as ex:
            _authenticator().public_context(request=_request(credentials=None), address=address, cache=CACHE)
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND
    settings.assert_not_called()


# ========== Tests for the encryption key ==========


def test_login_cache_and_limiter_given_the_encryption_key(env):
    with patch("app.dav.DavAuthenticator.DavLoginCache", return_value=env.login_cache) as login_cache_class:
        _authenticator().authenticate(_request(), CACHE)
    assert env.limiter_class.call_args.kwargs["aes_key"] == AES_KEY
    assert login_cache_class.call_args.kwargs["aes_key"] == AES_KEY


# ========== Tests for the module access ==========


def _access(account):
    return (account.access.mail, account.access.calendar, account.access.contact)


def test_account_modules_of_the_domain(env):
    """The account reaches the modules its domain gives (SOGO_D_MODULE_ACCESS), as over the REST API: all of them by
    default."""
    assert _access(_authenticator().authenticate(_request(), CACHE).account) == (True, True, True)
    domain = {**USER_DOMAIN, UserModuleSettings.subparent: {"SOGO_D_MODULE_ACCESS": ["mail", "contact"]}}
    with patch("app.dav.DavAuthenticator.init_get_user_domain_settings", return_value=domain):
        assert _access(_authenticator().authenticate(_request(), CACHE).account) == (True, False, True)


def test_account_modules_refused_by_the_user_source(env):
    """A module the user source refuses to the user (US_MODULE_ACCESS) is out of reach, the account being found by
    the user source or by the login cache."""
    user = _cached_account()
    user.access.calendar = False
    env.login_cache.users[("alice@example.org", "secret")] = user
    assert _access(_authenticator().authenticate(_request(), CACHE).account) == (True, False, True)
