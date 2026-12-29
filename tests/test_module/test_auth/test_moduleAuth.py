"""
Tests unitaires pour ModuleAuth (Module layer).
Ces tests utilisent des fakes pour tester la logique métier du module.
"""
import pytest
from unittest import mock

from app.module.auth.ModuleAuth import ModuleAuth, IDENTITY_PROVIDERS, build_ui_redirect_url
from app.module.auth import ModuleAuth as ma
from app.module.auth.IdentityProvider import IdentityProviderTokens, IdentityProviderUserInfo
from app.utils.exceptions import RequestException
from app.utils import constants as cs
from app.utils import errors as err


class FakeClientSQL:
    """Fake ClientSQL for testing ModuleAuth."""

    def __init__(self):
        self.connect_called = False
        self.select_result = []
        self.select_calls = []

    def connect(self):
        """Simulate database connection."""
        self.connect_called = True

    def select_from_table(self, table, columns, condition=None):
        """Simulate selecting from table."""
        self.select_calls.append({
            'table': table,
            'columns': columns,
            'condition': condition
        })
        # Return iterator over results (each row is a tuple of column values)
        return iter(self.select_result)


class FakeProcessSettings:
    """Fake ProcessSetting for testing."""

    def __init__(self):
        self.SOGO_P_DB_TYPE = "MySQL"
        self.SOGO_P_VOUCHER_SECRET = "a" * 32

    def get_db_settings(self):
        """Return fake DB settings."""
        return {
            'host': 'localhost',
            'port': 3306,
            'user': 'test',
            'password': 'test',
            'database': 'test'
        }


class FakeSystemSettings:
    """Fake SystemSettingsObj for testing."""

    def __init__(self):
        self.SOGO_S_DO_DOMAIN = True
        self.SOGO_S_DOMAINLESS_LOGIN = False
        self.SOGO_S_KNOWN_DOMAIN = ["example.com", "test.com"]
        self.SOGO_S_REJECT_UNKNOWN_DOMAIN = True
        self.SOGO_S_LOGIN_DOMAINS = []


class FakeAuthSettings:
    """Fake AuthSettingsObj for testing."""

    def __init__(self, auth_type="plain", pwd_recovery=False, refresh_enable=True):
        self.SOGO_D_AUTH_TYPE = auth_type
        self.SOGO_D_PWD_RECOVERY = pwd_recovery
        self.SOGO_D_OPENID_REFRESH_ENABLE = refresh_enable
        self.SOGO_D_OPENID_ALLOW_REDIRECT = ["http://localhost:3001", "https://mail.example.com/"]
        self.SOGO_D_LOGIN_CHECK_MAX_ATTEMPT = 0
        self.SOGO_D_LOGIN_CHECK_TIME_SPAN = 600
        self.SOGO_D_LOGIN_CHECK_BLOCK_TIME = 300


class FakeUserSourceSettings:
    """Fake UserSourceSettingsObj for testing."""

    def __init__(self, source_data=None):
        self.data = source_data or {}


class FakeUser:
    """Fake User for testing."""

    def __init__(self, uid='testuser@example.com', password='password'):
        self.uid = uid
        self.password = password
        self.domain = None
        self.is_domainless = False

    def get_user_session(self):
        """Return fake user session."""
        return {
            'uid': self.uid,
            'domain': self.domain,
            'session_id': 'fake-session-id'
        }


class FakeVoucherUserService:
    """Fake VoucherUserService for testing."""

    def __init__(self, process_settings):
        self.process_settings = process_settings

    def generate_voucher_from_user(self, user):
        """Generate fake voucher."""
        return "fake-jwt-token-12345"


def patch_import_manager(monkeypatch, fake_client):
    """Patch get_sogo6_database to return fake client."""
    monkeypatch.setattr(
        "app.module.auth.ModuleAuth.get_sogo6_database",
        lambda process_settings: fake_client
    )


def get_default_auth_settings():
    """Return default auth settings for testing."""
    return FakeAuthSettings(auth_type="plain")


def get_default_user_sources():
    """Return default user sources for testing."""
    return {
        "source1": FakeUserSourceSettings({"type": "ldap", "host": "ldap.example.com"})
    }


# ========== Tests for initialization ==========

def test_module_init_success():
    """Test ModuleAuth initialization."""
    process = FakeProcessSettings()
    system = FakeSystemSettings()
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    assert module.process_settings == process
    assert module.do_domains is True
    assert module.domainless is False
    assert module.known_domains == {"example.com", "test.com"}
    assert module.reject_unknown is True
    assert module.default_auth == auth_settings
    assert module.default_us == user_sources


def test_module_init_domainless_enabled():
    """Test ModuleAuth initialization with domainless login enabled."""
    process = FakeProcessSettings()
    system = FakeSystemSettings()
    system.SOGO_S_DOMAINLESS_LOGIN = True
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    assert module.domainless is True


# ========== Tests for _check_domain ==========

def test_check_domain_domainless_enabled():
    """Test _check_domain when domainless login is enabled."""
    process = FakeProcessSettings()
    system = FakeSystemSettings()
    system.SOGO_S_DOMAINLESS_LOGIN = True
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    result = module._check_domain("user@example.com")
    assert result == ""


def test_check_domain_with_valid_domain():
    """Test _check_domain with valid domain."""
    process = FakeProcessSettings()
    system = FakeSystemSettings()
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    result = module._check_domain("user@example.com")
    assert result == "example.com"


def test_check_domain_no_domain_given():
    """Test _check_domain when no domain is given but required."""
    process = FakeProcessSettings()
    system = FakeSystemSettings()
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    with pytest.raises(RequestException, match="No domain given for auth when this is required"):
        module._check_domain("username")


def test_check_domain_unknown_domain_rejected():
    """Test _check_domain when unknown domain is rejected."""
    process = FakeProcessSettings()
    system = FakeSystemSettings()
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    with pytest.raises(RequestException, match="Domain given for auth is not registered"):
        module._check_domain("user@unknown.com")


def test_check_domain_unknown_domain_allowed():
    """Test _check_domain when unknown domain is allowed."""
    process = FakeProcessSettings()
    system = FakeSystemSettings()
    system.SOGO_S_REJECT_UNKNOWN_DOMAIN = False
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    result = module._check_domain("user@unknown.com")
    assert result == "unknown.com"


@pytest.mark.parametrize("uid", ["user@Example.COM", "USER@EXAMPLE.COM"])
def test_check_domain_lower_case(uid):
    """The domain does not depend on the case typed: same settings and same SSO callback url"""
    module = ModuleAuth(FakeProcessSettings(), FakeSystemSettings(), get_default_auth_settings(), get_default_user_sources())
    assert module._check_domain(uid) == "example.com"


def test_check_domain_known_domains_lower_case():
    """SOGO_S_KNOWN_DOMAIN written with upper case letters"""
    system = FakeSystemSettings()
    system.SOGO_S_KNOWN_DOMAIN = ["Example.COM"]
    module = ModuleAuth(FakeProcessSettings(), system, get_default_auth_settings(), get_default_user_sources())
    assert module._check_domain("user@example.com") == "example.com"


# ========== Tests for _get_domain_auth_and_user_source_settings ==========

def test_get_domain_settings_no_domain():
    """Test getting domain settings when no domain is provided."""
    process = FakeProcessSettings()
    system = FakeSystemSettings()
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    auth, sources = module._get_domain_auth_and_user_source_settings("")  # noqa: SLF001

    assert auth == auth_settings
    assert sources == user_sources


def test_get_domain_settings_domains_disabled():
    """Test getting domain settings when domain handling is disabled."""
    process = FakeProcessSettings()
    system = FakeSystemSettings()
    system.SOGO_S_DO_DOMAIN = False
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    auth, sources = module._get_domain_auth_and_user_source_settings("example.com")  # noqa: SLF001

    assert auth == auth_settings
    assert sources == user_sources


def test_get_domain_settings_from_database(monkeypatch):
    """Test getting domain settings from database."""
    fake_client = FakeClientSQL()
    # Result format: list of tuples, each tuple contains column values
    # result[0][0] means first row, first column
    fake_client.select_result = [
        ({
            "AUTH_SETTINGS": {
                "SOGO_D_AUTH_TYPE": "ldap"
            },
            "USER_SOURCE": {
                "source1": {
                    "type": "ldap",
                    "host": "ldap.domain.com"
                }
            }
        },)
    ]
    patch_import_manager(monkeypatch, fake_client)

    process = FakeProcessSettings()
    system = FakeSystemSettings()
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    with mock.patch('app.module.auth.ModuleAuth.AuthSettingsObj') as mock_auth:
        with mock.patch('app.module.auth.ModuleAuth.UserSourceSettingsObj') as mock_source:
            mock_auth.return_value = FakeAuthSettings(auth_type="ldap")
            mock_source.return_value = FakeUserSourceSettings({"type": "ldap"})

            _auth, _sources = module._get_domain_auth_and_user_source_settings("example.com")  # noqa: SLF001

            assert fake_client.connect_called is True
            assert len(fake_client.select_calls) == 1


def test_get_domain_settings_not_found_in_database(monkeypatch):
    """Test getting domain settings when domain not found in database."""
    fake_client = FakeClientSQL()
    fake_client.select_result = []
    patch_import_manager(monkeypatch, fake_client)

    process = FakeProcessSettings()
    system = FakeSystemSettings()
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    # Should return default settings when domain not found
    auth, sources = module._get_domain_auth_and_user_source_settings("example.com")  # noqa: SLF001

    assert auth == auth_settings
    assert sources == user_sources


# ========== Tests for get_login_mech ==========

UI_REDIRECT = "http://localhost:3001/en/auth/login/sso"

def fake_callback_url_builder(kind, domain):
    """Fake builder of the SSO callback url."""
    return f"http://api/auth/callback/{kind}/{domain}"


def test_get_login_mech_plain(monkeypatch):
    """Test getting login mechanism for plain authentication."""
    fake_client = FakeClientSQL()
    patch_import_manager(monkeypatch, fake_client)
    
    process = FakeProcessSettings()
    system = FakeSystemSettings()
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    result = module.get_login_mech("user@example.com", UI_REDIRECT, fake_callback_url_builder)

    assert result['kind'] == "plain"
    assert result['location'] == ""


def test_get_login_mech_with_invalid_domain():
    """Test getting login mechanism with invalid domain."""
    process = FakeProcessSettings()
    system = FakeSystemSettings()
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    with pytest.raises(RequestException):
        module.get_login_mech("user@unknown.com", UI_REDIRECT, fake_callback_url_builder)


def test_get_login_mech_domainless():
    """Test getting login mechanism with domainless login."""
    process = FakeProcessSettings()
    system = FakeSystemSettings()
    system.SOGO_S_DOMAINLESS_LOGIN = True
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    result = module.get_login_mech("username", UI_REDIRECT, fake_callback_url_builder)

    assert result['kind'] == "plain"
    assert result['location'] == ""


# ========== Tests for get_user_and_domain_user_sources ==========

def test_get_user_domainless_enabled(monkeypatch):
    """Test getting user when domainless login is enabled."""
    process = FakeProcessSettings()
    system = FakeSystemSettings()
    system.SOGO_S_DOMAINLESS_LOGIN = True
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    with mock.patch('app.module.auth.ModuleAuth.User') as mock_user:
        mock_user.return_value = FakeUser('username', 'password')
        _user, sources = module.get_user_and_domain_user_sources("username", "password")

        # Verify User was called with is_domainless=True
        mock_user.assert_called_once_with("username", "password", is_domainless=True)
        assert sources == user_sources


def test_get_user_with_domain(monkeypatch):
    """Test getting user with domain."""
    fake_client = FakeClientSQL()
    patch_import_manager(monkeypatch, fake_client)
    
    process = FakeProcessSettings()
    system = FakeSystemSettings()
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    with mock.patch('app.module.auth.ModuleAuth.User') as mock_user:
        mock_user.return_value = FakeUser('user@example.com', 'password')
        _user, sources = module.get_user_and_domain_user_sources("user@example.com", "password")

        # Verify User was called with domain parameter
        mock_user.assert_called_once_with("user@example.com", "password", domain="example.com")
        assert sources == user_sources


def test_get_user_invalid_domain():
    """Test getting user with invalid domain."""
    process = FakeProcessSettings()
    system = FakeSystemSettings()
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    with pytest.raises(RequestException):
        module.get_user_and_domain_user_sources("user@unknown.com", "password")


@pytest.mark.parametrize("auth_type", ["openid", "cas", "saml2"])
def test_get_user_domain_with_sso(auth_type):
    """A domain using a SSO refuses the password: it would skip the identity provider (MFA...)"""
    module = ModuleAuth(FakeProcessSettings(), FakeSystemSettings(), FakeAuthSettings(auth_type=auth_type), get_default_user_sources())
    module.do_domains = False

    with pytest.raises(RequestException) as e:
        module.get_user_and_domain_user_sources("user@example.com", "password")
    assert e.value.error == err.ERROR_PLAIN_LOGIN_NOT_ALLOWED


def test_get_user_domain_with_sso_from_domain_settings(monkeypatch):
    """The auth type is read from the settings of the domain of the user"""
    module = ModuleAuth(FakeProcessSettings(), FakeSystemSettings(), get_default_auth_settings(), get_default_user_sources())
    monkeypatch.setattr(module, "_get_domain_auth_and_user_source_settings", lambda domain: (FakeAuthSettings(auth_type="openid"), {}))

    with pytest.raises(RequestException) as e:
        module.get_user_and_domain_user_sources("user@example.com", "password")
    assert e.value.error == err.ERROR_PLAIN_LOGIN_NOT_ALLOWED


def test_get_user_no_domain_when_required():
    """Test getting user without domain when domain is required."""
    process = FakeProcessSettings()
    system = FakeSystemSettings()
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    with pytest.raises(RequestException):
        module.get_user_and_domain_user_sources("username", "password")


# ========== Tests for generate_voucher_from_user ==========

def test_generate_voucher_success(monkeypatch):
    """Test generating voucher from authenticated user."""
    process = FakeProcessSettings()
    system = FakeSystemSettings()
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    fake_user = FakeUser('user@example.com', 'password')

    with mock.patch('app.module.auth.ModuleAuth.VoucherUserService') as mock_service:
        mock_service.return_value = FakeVoucherUserService(process)

        result = module.generate_voucher_from_user(fake_user)

        assert 'jwt_token' in result
        assert result['jwt_token'] == "fake-jwt-token-12345"
        mock_service.assert_called_once_with(process)


def test_generate_voucher_with_different_user(monkeypatch):
    """Test generating voucher for different user."""
    process = FakeProcessSettings()
    system = FakeSystemSettings()
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    fake_user = FakeUser('admin@test.com', 'admin123')

    with mock.patch('app.module.auth.ModuleAuth.VoucherUserService') as mock_service:
        fake_voucher_service = FakeVoucherUserService(process)
        mock_service.return_value = fake_voucher_service

        result = module.generate_voucher_from_user(fake_user)

        assert 'jwt_token' in result


# ========== Integration-style tests ==========

def test_full_auth_flow_with_domain(monkeypatch):
    """Test full authentication flow with domain."""
    fake_client = FakeClientSQL()
    patch_import_manager(monkeypatch, fake_client)
    
    process = FakeProcessSettings()
    system = FakeSystemSettings()
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    # Step 1: Get login mechanism
    login_mech = module.get_login_mech("user@example.com", UI_REDIRECT, fake_callback_url_builder)
    assert login_mech['kind'] == "plain"

    # Step 2: Get user and sources
    with mock.patch('app.module.auth.ModuleAuth.User') as mock_user:
        mock_user.return_value = FakeUser('user@example.com', 'password')
        user, sources = module.get_user_and_domain_user_sources("user@example.com", "password")
        assert sources == user_sources

        # Step 3: Generate voucher
        with mock.patch('app.module.auth.ModuleAuth.VoucherUserService') as mock_service:
            mock_service.return_value = FakeVoucherUserService(process)
            result = module.generate_voucher_from_user(user)
            assert 'jwt_token' in result


def test_full_auth_flow_domainless(monkeypatch):
    """Test full authentication flow with domainless login."""
    process = FakeProcessSettings()
    system = FakeSystemSettings()
    system.SOGO_S_DOMAINLESS_LOGIN = True
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    # Step 1: Get login mechanism
    login_mech = module.get_login_mech("username", UI_REDIRECT, fake_callback_url_builder)
    assert login_mech['kind'] == "plain"

    # Step 2: Get user and sources
    with mock.patch('app.module.auth.ModuleAuth.User') as mock_user:
        mock_user.return_value = FakeUser('username', 'password')
        user, sources = module.get_user_and_domain_user_sources("username", "password")
        assert sources == user_sources

        # Step 3: Generate voucher
        with mock.patch('app.module.auth.ModuleAuth.VoucherUserService') as mock_service:
            mock_service.return_value = FakeVoucherUserService(process)
            result = module.generate_voucher_from_user(user)
            assert 'jwt_token' in result


# ========== Tests for logout_user ==========

class FakeVoucherUserServiceForLogout:
    """Fake VoucherUserService for logout tests."""

    def __init__(self, process_settings):
        self.process_settings = process_settings
        self.get_redis_session_key_from_voucher_args = None

    def get_redis_session_key_from_voucher(self, voucher_data):
        """Return a predictable Redis key."""
        self.get_redis_session_key_from_voucher_args = voucher_data
        return "user_session:fake-session-id"


class FakeSogoCache:
    """Fake cache client for logout tests."""

    def __init__(self):
        self.revoke_user_sessions_by_key_args = None

    def revoke_user_sessions_by_key(self, redis_keys):
        """Record the keys that were revoked."""
        self.revoke_user_sessions_by_key_args = redis_keys
        return len(redis_keys)

    def close(self):
        pass


def test_logout_user_success(monkeypatch):
    """Test that logout_user extracts the Redis key and calls revoke."""
    process = FakeProcessSettings()
    system = FakeSystemSettings()
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    fake_voucher_service = FakeVoucherUserServiceForLogout(process)
    fake_cache = FakeSogoCache()

    with mock.patch('app.module.auth.ModuleAuth.VoucherUserService') as mock_service:
        mock_service.return_value = fake_voucher_service
        with mock.patch('app.module.auth.ModuleAuth.sogo_cache') as mock_cache_factory:
            mock_cache_factory.return_value = fake_cache

            module.logout_user("fake-jwt-token")

            # VoucherUserService was instantiated with the process settings
            mock_service.assert_called_once_with(process)
            # The voucher token was passed to get_redis_session_key_from_voucher
            assert fake_voucher_service.get_redis_session_key_from_voucher_args == "fake-jwt-token"
            # The Redis key was passed to revoke_user_sessions_by_key
            assert fake_cache.revoke_user_sessions_by_key_args == ["user_session:fake-session-id"]


def test_logout_user_invalid_voucher_raises_request_exception(monkeypatch):
    """Test that logout_user propagates RequestException when the voucher is invalid."""
    process = FakeProcessSettings()
    system = FakeSystemSettings()
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    def raise_request_exception(voucher_data):
        raise RequestException("Voucher has expired or cannot be read")

    fake_voucher_service = FakeVoucherUserServiceForLogout(process)
    fake_voucher_service.get_redis_session_key_from_voucher = raise_request_exception

    with mock.patch('app.module.auth.ModuleAuth.VoucherUserService') as mock_service:
        mock_service.return_value = fake_voucher_service

        with pytest.raises(RequestException, match="Voucher has expired or cannot be read"):
            module.logout_user("invalid-or-expired-token")


def test_logout_user_empty_voucher_raises_request_exception(monkeypatch):
    """Test that logout_user propagates RequestException for an empty voucher."""
    process = FakeProcessSettings()
    system = FakeSystemSettings()
    auth_settings = get_default_auth_settings()
    user_sources = get_default_user_sources()

    module = ModuleAuth(process, system, auth_settings, user_sources)

    def raise_wrong_type(voucher_data):
        raise RequestException("Wrong data type for voucher")

    fake_voucher_service = FakeVoucherUserServiceForLogout(process)
    fake_voucher_service.get_redis_session_key_from_voucher = raise_wrong_type

    with mock.patch('app.module.auth.ModuleAuth.VoucherUserService') as mock_service:
        mock_service.return_value = fake_voucher_service

        with pytest.raises(RequestException, match="Wrong data type for voucher"):
            module.logout_user("")


# ========== Tests for SSO ==========

class FakeIdentityProvider:
    """Fake identity provider, records the callback url it was built with and the UI url it was given."""
    kind = "openid"
    callback_urls: list = []
    ui_redirects: list = []
    state_ui_redirect = UI_REDIRECT #UI url read from the state on the callback
    error = None #Error raised on the callback, after the state is read

    def __init__(self, auth_settings, callback_url):
        FakeIdentityProvider.callback_urls.append(callback_url)
        self.ui_redirect = ""

    def get_login_location(self, ui_redirect):
        FakeIdentityProvider.ui_redirects.append(ui_redirect)
        return "http://idp/auth?client_id=myClient&state=my-state"

    def authenticate_from_callback(self, callback_data):
        self.ui_redirect = FakeIdentityProvider.state_ui_redirect
        if FakeIdentityProvider.error:
            raise RequestException(error=FakeIdentityProvider.error)
        return IdentityProviderUserInfo(mail="user@example.com", claims={"name": "John Doe"}, access_token="token",
                                        refresh_token="refresh", expires_at=1234, id_token="id-token")


def fake_check_user_without_password(found=True, mail_domain="example.com"):
    """Return a fake ModuleUserSource.check_user_without_password filling the user like a user source"""
    def check(self, user):
        if not found:
            return False
        user.uid = f"user@{mail_domain}"
        user.mail = f"user@{mail_domain}"
        user.domain = mail_domain
        user.cn = "John Doe"
        user.source_id = "us_db"
        user.authenticated = True
        return True
    return check


def get_sso_module(monkeypatch, auth_type="openid"):
    """Return a ModuleAuth whose default auth is a fake SSO"""
    FakeIdentityProvider.callback_urls = []
    FakeIdentityProvider.ui_redirects = []
    FakeIdentityProvider.state_ui_redirect = UI_REDIRECT
    FakeIdentityProvider.error = None
    monkeypatch.setitem(IDENTITY_PROVIDERS, "openid", FakeIdentityProvider)
    system = FakeSystemSettings()
    system.SOGO_S_DO_DOMAIN = False
    return ModuleAuth(FakeProcessSettings(), system, FakeAuthSettings(auth_type=auth_type), get_default_user_sources())


def test_get_login_mech_openid(monkeypatch):
    """The location is the authorization url of the identity provider (the provider keeps the state)"""
    module = get_sso_module(monkeypatch)

    result = module.get_login_mech("user@example.com", UI_REDIRECT, fake_callback_url_builder)

    assert result["kind"] == "openid"
    assert FakeIdentityProvider.callback_urls == ["http://api/auth/callback/openid/example.com"]
    assert result["location"] == "http://idp/auth?client_id=myClient&state=my-state"
    assert FakeIdentityProvider.ui_redirects == [UI_REDIRECT]


@pytest.mark.parametrize("ui_redirect", [
    "",
    "/en/auth/login/sso",
    "http://localhost:3002/en/auth/login/sso",
    "https://localhost:3001/en/auth/login/sso",
    "http://localhost:3001.evil.com/en/auth/login/sso",
    "http://evil.com/?http://localhost:3001",
    "http://user@localhost:3001/",
    "javascript://localhost:3001/%0aalert(1)",
])
def test_get_login_mech_openid_redirect_not_allowed(monkeypatch, ui_redirect):
    """The origin of the UI url must be exactly one of SOGO_D_OPENID_ALLOW_REDIRECT of the domain, no state is created otherwise"""
    module = get_sso_module(monkeypatch)

    with pytest.raises(RequestException) as e:
        module.get_login_mech("user@example.com", ui_redirect, fake_callback_url_builder)
    assert e.value.error == err.ERROR_SSO_REDIRECT_NOT_ALLOWED
    assert FakeIdentityProvider.ui_redirects == []


@pytest.mark.parametrize("ui_redirect", [
    "http://localhost:3001",
    "http://LOCALHOST:3001/fr/auth/login/sso?x=1",
    "https://mail.example.com/en/auth/login/sso",
])
def test_get_login_mech_openid_redirect_allowed(monkeypatch, ui_redirect):
    """Any path of an allowed origin, case insensitive host, allowed entry with a trailing slash"""
    module = get_sso_module(monkeypatch)

    module.get_login_mech("user@example.com", ui_redirect, fake_callback_url_builder)
    assert FakeIdentityProvider.ui_redirects == [ui_redirect]


ALLOWED_PREFIXES = ["https://mail.example.com/en/auth/login/sso", "https://mail.example.com/fr/auth/login/sso/"]


@pytest.mark.parametrize("ui_redirect, allowed", [
    ("https://mail.example.com/en/auth/login/sso", True),
    ("https://mail.example.com/en/auth/login/sso?nonce=abc", True),
    ("https://mail.example.com/en/auth/login/sso/", True),
    ("https://mail.example.com/fr/auth/login/sso", True),
    ("https://mail.example.com/fr/auth/login/sso/x", True),
    ("https://MAIL.example.com/en/auth/login/sso", True),
    ("https://mail.example.com/en/auth/login/sso-evil", False),
    ("https://mail.example.com/en/auth/login", False),
    ("https://mail.example.com/", False),
    ("https://mail.example.com/de/auth/login/sso", False),
    ("https://mail.example.com/EN/auth/login/sso", False),
    ("https://mail.example.com/en/auth/login/sso/../../../redirect?to=evil", False),
    ("https://mail.example.com/en/auth/login/sso/%2e%2e/%2e%2e/open", False),
    ("https://mail.example.com/en/auth/login/sso/..%2f..%2fopen", False),
    ("https://mail.example.com\\@evil.com/en/auth/login/sso", False),
    ("https://mail.example.com:443@evil.com/en/auth/login/sso", False),
    ("http://mail.example.com/en/auth/login/sso", False),
])
def test_is_ui_redirect_allowed_prefix(ui_redirect, allowed):
    """SOGO_D_OPENID_ALLOW_REDIRECT with paths: the UI url must be under one of them, on a path segment, without dot segments"""
    auth_settings = FakeAuthSettings(auth_type="openid")
    auth_settings.SOGO_D_OPENID_ALLOW_REDIRECT = ALLOWED_PREFIXES
    assert ModuleAuth.is_ui_redirect_allowed(ui_redirect, auth_settings) is allowed


@pytest.mark.parametrize("redirect, allowed", [
    ("https://mail.example.com/en/auth/login", True),
    ("https://mail.example.com/", True),
    ("https://other.example.com/en/auth/login", False),
    ("https://user@mail.example.com/", False),
    ("", False),
])
def test_is_post_logout_redirect_allowed(redirect, allowed):
    """After the logout, any page of an allowed origin: nothing secret is sent to it"""
    auth_settings = FakeAuthSettings(auth_type="openid")
    auth_settings.SOGO_D_OPENID_ALLOW_REDIRECT = ALLOWED_PREFIXES
    assert ModuleAuth.is_post_logout_redirect_allowed(redirect, auth_settings) is allowed


def test_get_login_mech_openid_domainless(monkeypatch):
    """Domainless login: the callback url has SSO_NO_DOMAIN, the callback route needs a domain"""
    module = get_sso_module(monkeypatch)
    module.domainless = True

    module.get_login_mech("user", UI_REDIRECT, fake_callback_url_builder)
    assert FakeIdentityProvider.callback_urls == [f"http://api/auth/callback/openid/{ma.SSO_NO_DOMAIN}"]


def test_get_login_mech_openid_domain_lower_case(monkeypatch):
    """The callback url has the domain in lower case"""
    module = get_sso_module(monkeypatch)

    module.get_login_mech("user@EXAMPLE.com", UI_REDIRECT, fake_callback_url_builder)
    assert FakeIdentityProvider.callback_urls == ["http://api/auth/callback/openid/example.com"]


def test_get_user_from_sso_callback_domainless(monkeypatch):
    """Domainless login: same callback url as get_login_mech, default settings, the user has the domain of its mail"""
    module = get_sso_module(monkeypatch)
    module.domainless = True
    monkeypatch.setattr("app.module.auth.ModuleAuth.ModuleUserSource.check_user_without_password", fake_check_user_without_password())

    user, _ = module.get_user_from_sso_callback("openid", ma.SSO_NO_DOMAIN, {"code": "abc", "state": "my-state"}, fake_callback_url_builder)
    assert FakeIdentityProvider.callback_urls == [f"http://api/auth/callback/openid/{ma.SSO_NO_DOMAIN}"]
    assert user.uid == "user@example.com"


def test_get_user_from_sso_callback_domainless_with_domain(monkeypatch):
    """Domainless login: a callback for a domain was not made by get_login_mech"""
    module = get_sso_module(monkeypatch)
    module.domainless = True

    with pytest.raises(RequestException):
        module.get_user_from_sso_callback("openid", "example.com", {"code": "abc", "state": "my-state"}, fake_callback_url_builder)
    assert FakeIdentityProvider.callback_urls == []


def test_get_login_mech_plain_ignores_redirect(monkeypatch):
    """No SSO: the UI url is not checked"""
    module = get_sso_module(monkeypatch, auth_type="plain")

    result = module.get_login_mech("user@example.com", "", fake_callback_url_builder)
    assert result["kind"] == "plain"


def test_get_user_from_sso_callback(monkeypatch):
    """The callback url is the same as for get_login_mech and the user is authenticated"""
    module = get_sso_module(monkeypatch)
    monkeypatch.setattr("app.module.auth.ModuleAuth.ModuleUserSource.check_user_without_password", fake_check_user_without_password())

    user, sources = module.get_user_from_sso_callback("openid", "example.com", {"code": "abc", "state": "my-state"}, fake_callback_url_builder)

    assert FakeIdentityProvider.callback_urls == ["http://api/auth/callback/openid/example.com"]
    assert user.uid == "user@example.com"
    assert user.mail == "user@example.com"
    assert user.domain == "example.com"
    assert user.cn == "John Doe"
    assert user.source_id == "us_db"
    assert user.password == "token"
    assert user.refresh_token == "refresh"
    assert user.token_expires_at == 1234
    assert user.id_token == "id-token"
    assert user.auth_kind == "openid"
    assert user.authenticated
    assert sources == module.default_us
    assert module.sso_ui_redirect == UI_REDIRECT


def test_get_user_from_sso_callback_error_keeps_ui_redirect(monkeypatch):
    """The identity provider read the state then failed: the UI url is known to send the error back"""
    module = get_sso_module(monkeypatch)
    FakeIdentityProvider.error = err.ERROR_SSO_LOGIN_FAILED

    with pytest.raises(RequestException):
        module.get_user_from_sso_callback("openid", "example.com", {"code": "abc", "state": "my-state"}, fake_callback_url_builder)
    assert module.sso_ui_redirect == UI_REDIRECT


def test_get_user_from_sso_callback_ui_redirect_not_allowed_anymore(monkeypatch):
    """SOGO_D_OPENID_ALLOW_REDIRECT changed between the login and the callback"""
    module = get_sso_module(monkeypatch)
    monkeypatch.setattr("app.module.auth.ModuleAuth.ModuleUserSource.check_user_without_password", fake_check_user_without_password())
    FakeIdentityProvider.state_ui_redirect = "http://old-ui.example.com/en/auth/login/sso"

    module.get_user_from_sso_callback("openid", "example.com", {"code": "abc", "state": "my-state"}, fake_callback_url_builder)
    assert module.sso_ui_redirect == ""


def test_get_user_from_sso_callback_user_not_found(monkeypatch):
    """The identity provider authenticated the user but it is in no user source"""
    module = get_sso_module(monkeypatch)
    monkeypatch.setattr("app.module.auth.ModuleAuth.ModuleUserSource.check_user_without_password", fake_check_user_without_password(found=False))
    with pytest.raises(RequestException) as e:
        module.get_user_from_sso_callback("openid", "example.com", {"code": "abc", "state": "my-state"}, fake_callback_url_builder)
    assert e.value.error == err.ERROR_SSO_USER_NOT_FOUND


def test_get_user_from_sso_callback_domain_case(monkeypatch):
    """The user source gives the domain with another case"""
    module = get_sso_module(monkeypatch)
    monkeypatch.setattr("app.module.auth.ModuleAuth.ModuleUserSource.check_user_without_password", fake_check_user_without_password(mail_domain="Example.COM"))
    user, _ = module.get_user_from_sso_callback("openid", "example.com", {"code": "abc", "state": "my-state"}, fake_callback_url_builder)
    assert user.authenticated


def test_get_user_from_sso_callback_other_domain(monkeypatch):
    """The user found in the user sources is not in the domain of the callback"""
    module = get_sso_module(monkeypatch)
    monkeypatch.setattr("app.module.auth.ModuleAuth.ModuleUserSource.check_user_without_password", fake_check_user_without_password(mail_domain="other.com"))
    with pytest.raises(RequestException) as e:
        module.get_user_from_sso_callback("openid", "example.com", {"code": "abc", "state": "my-state"}, fake_callback_url_builder)
    assert e.value.error == err.ERROR_SSO_LOGIN_FAILED


def test_get_user_from_sso_callback_wrong_auth_type(monkeypatch):
    """Callback for openid on a plain domain"""
    module = get_sso_module(monkeypatch, auth_type="plain")
    with pytest.raises(RequestException) as e:
        module.get_user_from_sso_callback("openid", "example.com", {"code": "abc", "state": "my-state"}, fake_callback_url_builder)
    assert e.value.error == err.ERROR_SSO_WRONG_AUTH_TYPE


def test_get_user_from_sso_callback_unknown_domain(monkeypatch):
    """Callback with a domain rejected by SOGO_S_REJECT_UNKNOWN_DOMAIN"""
    module = get_sso_module(monkeypatch)

    with pytest.raises(RequestException):
        module.get_user_from_sso_callback("openid", "unknown.com", {"code": "abc", "state": "my-state"}, fake_callback_url_builder)


def test_get_login_mech_openid_redirect_from_domain_settings(monkeypatch):
    """SOGO_D_OPENID_ALLOW_REDIRECT is read from the settings of the domain of the user, not the default ones"""
    module = get_sso_module(monkeypatch)
    domain_auth = FakeAuthSettings(auth_type="openid")
    domain_auth.SOGO_D_OPENID_ALLOW_REDIRECT = ["https://other-ui.example.com"]
    monkeypatch.setattr(module, "_get_domain_auth_and_user_source_settings", lambda domain: (domain_auth, {}))

    with pytest.raises(RequestException) as e:
        module.get_login_mech("user@example.com", UI_REDIRECT, fake_callback_url_builder)
    assert e.value.error == err.ERROR_SSO_REDIRECT_NOT_ALLOWED

    module.get_login_mech("user@example.com", "https://other-ui.example.com/en/auth/login/sso", fake_callback_url_builder)
    assert FakeIdentityProvider.ui_redirects == ["https://other-ui.example.com/en/auth/login/sso"]


# ========== Tests for check_sso_access_token ==========

def get_sso_user(auth_kind="openid", refresh_token="", token_expires_at=0, session_id="sid"):
    """Return a user logged in with a SSO, the access token is its password"""
    user = FakeUser(uid="user@example.com", password="token")
    user.auth_kind = auth_kind
    user.refresh_token = refresh_token
    user.token_expires_at = token_expires_at
    user.id_token = "id-token"
    user.session_id = session_id
    user.session_key = "skey" if session_id else ""
    return user


@pytest.mark.parametrize("token_valid", [True, False])
def test_check_sso_access_token(monkeypatch, token_valid):
    """The identity provider of the domain checks the access token"""
    module = get_sso_module(monkeypatch)
    checked = []
    def check_access_token(self, access_token):
        checked.append(access_token)
        return token_valid
    monkeypatch.setattr(FakeIdentityProvider, "check_access_token", check_access_token, raising=False)

    assert module.check_sso_access_token(get_sso_user(), FakeAuthSettings(auth_type="openid")) is token_valid
    assert checked == ["token"]


def test_check_sso_access_token_domain_auth_type_changed(monkeypatch):
    """The domain does not use the SSO the user logged in with anymore"""
    module = get_sso_module(monkeypatch)
    assert not module.check_sso_access_token(get_sso_user(), FakeAuthSettings(auth_type="plain"))


def test_check_sso_access_token_provider_unreachable(monkeypatch):
    """The token cannot be checked: it is not trusted"""
    module = get_sso_module(monkeypatch)
    def check_access_token(self, access_token):
        raise RequestException(error=err.ERROR_SSO_PROVIDER_UNREACHABLE)
    monkeypatch.setattr(FakeIdentityProvider, "check_access_token", check_access_token, raising=False)

    assert not module.check_sso_access_token(get_sso_user(), FakeAuthSettings(auth_type="openid"))


# ========== Tests for the refresh of the SSO access token ==========

LOCK_KEY = f"{cs.SSO_REFRESH_LOCK_KEY_PREFIX}sid"


class FakeRefreshCache:
    """Fake ClientRedis for the refresh lock"""
    def __init__(self):
        self.data: dict = {}
        self.locks_taken: list = []

    def set(self, key, value, ttl, nx=False):
        if nx and key in self.data:
            return False
        self.data[key] = value
        self.locks_taken.append(key)
        return True

    def lock_acquire(self, keys, token, ttl_ms):
        if any(key in self.data for key in keys):
            return False
        for key in keys:
            self.data[key] = token
            self.locks_taken.append(key)
        return True

    def lock_release(self, keys, token):
        released = [key for key in keys if self.data.get(key) == token]
        for key in released:
            del self.data[key]
        return len(released)

    def get(self, key, expected_type):
        return self.data.get(key)

    def delete(self, *keys):
        for key in keys:
            self.data.pop(key, None)

    def close(self):
        pass


class FakeSessionVoucherService:
    """Fake VoucherUserService keeping one user session"""
    session: dict|None = None
    saved: list = []

    def __init__(self, process_settings):
        pass

    def read_user_session(self, session_id, session_key):
        return None if FakeSessionVoucherService.session is None else dict(FakeSessionVoucherService.session)

    def save_user_session(self, user):
        if FakeSessionVoucherService.session is None:
            return False
        FakeSessionVoucherService.session = {cs.USER_PWD: user.password, cs.USER_REFRESH_TOKEN: user.refresh_token,
                                             cs.USER_TOKEN_EXPIRES_AT: user.token_expires_at}
        FakeSessionVoucherService.saved.append(user.password)
        return True


@pytest.fixture
def refresh_env(monkeypatch):
    """ModuleAuth with a fake identity provider, redis and user session. Return what the identity provider got."""
    module = get_sso_module(monkeypatch)
    cache = FakeRefreshCache()
    monkeypatch.setattr(ma, "sogo_cache", lambda: cache)
    FakeSessionVoucherService.session = {cs.USER_PWD: "token", cs.USER_REFRESH_TOKEN: "refresh", cs.USER_TOKEN_EXPIRES_AT: 0}
    FakeSessionVoucherService.saved = []
    monkeypatch.setattr(ma, "VoucherUserService", FakeSessionVoucherService)
    env = {"module": module, "cache": cache, "checked": [], "refreshed": [], "check_result": True,
           "refresh_result": IdentityProviderTokens("new-token", "new-refresh", 9999999999)}

    def check_access_token(self, access_token):
        env["checked"].append(access_token)
        if isinstance(env["check_result"], Exception):
            raise env["check_result"]
        return env["check_result"]

    def refresh_access_token(self, refresh_token):
        env["refreshed"].append(refresh_token)
        if isinstance(env["refresh_result"], Exception):
            raise env["refresh_result"]
        return env["refresh_result"]

    monkeypatch.setattr(FakeIdentityProvider, "check_access_token", check_access_token, raising=False)
    monkeypatch.setattr(FakeIdentityProvider, "refresh_access_token", refresh_access_token, raising=False)
    return env


def check(env, user, refresh_enable=True):
    return env["module"].check_sso_access_token(user, FakeAuthSettings(auth_type="openid", refresh_enable=refresh_enable))


def expires_in(seconds):
    return int(ma.time.time()) + seconds


def test_refresh_not_needed(refresh_env):
    """The token does not expire soon: only checked"""
    user = get_sso_user(refresh_token="refresh", token_expires_at=expires_in(3600))
    assert check(refresh_env, user)
    assert refresh_env["checked"] == ["token"]
    assert refresh_env["refreshed"] == []


def test_refresh_proactive(refresh_env):
    """The token expires in less than SSO_REFRESH_MARGIN: refreshed without being checked, saved in the session, lock released"""
    user = get_sso_user(refresh_token="refresh", token_expires_at=expires_in(cs.SSO_REFRESH_MARGIN - 1))
    assert check(refresh_env, user)
    assert refresh_env["checked"] == []
    assert refresh_env["refreshed"] == ["refresh"]
    assert (user.password, user.refresh_token, user.token_expires_at) == ("new-token", "new-refresh", 9999999999)
    assert user.id_token == "id-token" #No new id_token given: the previous one is kept
    assert FakeSessionVoucherService.saved == ["new-token"]
    assert refresh_env["cache"].locks_taken == [LOCK_KEY]
    assert refresh_env["cache"].data == {}


@pytest.mark.parametrize("refresh_enable, refresh_token", [(False, "refresh"), (True, "")])
def test_refresh_not_possible(refresh_env, refresh_enable, refresh_token):
    """SOGO_D_OPENID_REFRESH_ENABLE=False or no refresh token: the expiring token is only checked"""
    user = get_sso_user(refresh_token=refresh_token, token_expires_at=expires_in(10))
    refresh_env["check_result"] = False
    assert not check(refresh_env, user, refresh_enable)
    assert refresh_env["checked"] == ["token"]
    assert refresh_env["refreshed"] == []


def test_refresh_when_not_valid(refresh_env):
    """Expiration unknown: refreshed once the identity provider says the token is not valid"""
    user = get_sso_user(refresh_token="refresh", token_expires_at=0)
    refresh_env["check_result"] = False
    assert check(refresh_env, user)
    assert refresh_env["checked"] == ["token"]
    assert user.password == "new-token"


def test_refresh_refused(refresh_env):
    """The session ended on the identity provider: the user must log in again"""
    user = get_sso_user(refresh_token="refresh", token_expires_at=expires_in(10))
    refresh_env["refresh_result"] = None
    assert not check(refresh_env, user)
    assert user.password == "token"
    assert FakeSessionVoucherService.saved == []
    assert refresh_env["cache"].data == {}


@pytest.mark.parametrize("seconds, expected", [(10, True), (-1, False)])
def test_refresh_provider_unreachable(refresh_env, seconds, expected):
    """The identity provider is unreachable: the current token is used until it really expires"""
    user = get_sso_user(refresh_token="refresh", token_expires_at=expires_in(seconds))
    refresh_env["refresh_result"] = RequestException(error=err.ERROR_SSO_PROVIDER_UNREACHABLE)
    assert check(refresh_env, user) is expected
    assert user.password == "token"


def test_refresh_unreachable_after_not_valid(refresh_env):
    """The token was said not valid: not trusted if it cannot be refreshed, even before its expiration"""
    user = get_sso_user(refresh_token="refresh", token_expires_at=expires_in(3600))
    refresh_env["check_result"] = False
    refresh_env["refresh_result"] = RequestException(error=err.ERROR_SSO_PROVIDER_UNREACHABLE)
    assert not check(refresh_env, user)


def test_refresh_concurrent_request_waits(refresh_env, monkeypatch):
    """Another request of the session is refreshing: wait for it and use its tokens, no second refresh"""
    cache = refresh_env["cache"]
    cache.data[LOCK_KEY] = "other-request"
    def other_request_done(seconds):
        FakeSessionVoucherService.session = {cs.USER_PWD: "other-token", cs.USER_REFRESH_TOKEN: "other-refresh",
                                             cs.USER_TOKEN_EXPIRES_AT: 42}
        cache.data.pop(LOCK_KEY)
    monkeypatch.setattr(ma.time, "sleep", other_request_done)
    user = get_sso_user(refresh_token="refresh", token_expires_at=expires_in(10))

    assert check(refresh_env, user)
    assert refresh_env["refreshed"] == []
    assert (user.password, user.refresh_token, user.token_expires_at) == ("other-token", "other-refresh", 42)


def test_refresh_concurrent_request_failed(refresh_env, monkeypatch):
    """The other request could not refresh: the current token is used while it is not expired"""
    cache = refresh_env["cache"]
    cache.data[LOCK_KEY] = "other-request"
    monkeypatch.setattr(ma.time, "sleep", lambda seconds: cache.data.pop(LOCK_KEY))
    user = get_sso_user(refresh_token="refresh", token_expires_at=expires_in(10))

    assert check(refresh_env, user)
    assert refresh_env["refreshed"] == []
    assert user.password == "token"


def test_refresh_already_done(refresh_env):
    """Refreshed by another request between the read of the session and the lock: its tokens are used"""
    FakeSessionVoucherService.session = {cs.USER_PWD: "other-token", cs.USER_REFRESH_TOKEN: "other-refresh", cs.USER_TOKEN_EXPIRES_AT: 42}
    user = get_sso_user(refresh_token="refresh", token_expires_at=expires_in(10))
    assert check(refresh_env, user)
    assert refresh_env["refreshed"] == []
    assert user.password == "other-token"
    assert refresh_env["cache"].data == {}


def test_refresh_session_revoked(refresh_env):
    """The user session does not exist anymore (logout, revoked by an admin): not refreshed"""
    FakeSessionVoucherService.session = None
    user = get_sso_user(refresh_token="refresh", token_expires_at=expires_in(10))
    assert not check(refresh_env, user)
    assert refresh_env["refreshed"] == []


def test_refresh_without_session(refresh_env):
    """User not read from a voucher: refreshed for this request only, no lock, nothing saved"""
    user = get_sso_user(refresh_token="refresh", token_expires_at=expires_in(10), session_id="")
    assert check(refresh_env, user)
    assert user.password == "new-token"
    assert refresh_env["cache"].locks_taken == []
    assert FakeSessionVoucherService.saved == []


def test_refresh_new_id_token(refresh_env):
    """The identity provider gave a new id_token: kept for the logout"""
    refresh_env["refresh_result"] = IdentityProviderTokens("new-token", "new-refresh", 9999999999, id_token="new-id-token")
    user = get_sso_user(refresh_token="refresh", token_expires_at=expires_in(10))
    assert check(refresh_env, user)
    assert user.id_token == "new-id-token"


def test_refresh_concurrent_request_wait_is_short(refresh_env, monkeypatch):
    """The other request takes too long: wait at most SSO_REFRESH_LOCK_WAIT, then use the current token"""
    cache = refresh_env["cache"]
    cache.data[LOCK_KEY] = "other-request" #Never released
    clock = {"now": 0.0}
    monkeypatch.setattr(ma.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(ma.time, "sleep", lambda seconds: clock.update(now=clock["now"] + seconds))
    user = get_sso_user(refresh_token="refresh", token_expires_at=expires_in(30))

    assert check(refresh_env, user)
    assert cs.SSO_REFRESH_LOCK_WAIT <= clock["now"] < cs.SSO_REFRESH_LOCK_WAIT + 1
    assert cs.SSO_REFRESH_LOCK_WAIT < cs.SSO_REFRESH_LOCK_TTL
    assert refresh_env["refreshed"] == []
    assert user.password == "token"
    assert cache.data[LOCK_KEY] == "other-request" #Not released by this request


# ========== Tests for logout_from_identity_provider ==========

@pytest.fixture
def logout_env(monkeypatch):
    """ModuleAuth with a fake identity provider recording the logout"""
    module = get_sso_module(monkeypatch)
    calls: list = []

    def logout(self, access_token, refresh_token, id_token, post_logout_redirect):
        calls.append((access_token, refresh_token, id_token, post_logout_redirect))
        return "http://idp/logout"

    monkeypatch.setattr(FakeIdentityProvider, "logout", logout, raising=False)
    return module, calls


def get_logged_sso_user(auth_kind="openid"):
    user = get_sso_user(auth_kind=auth_kind, refresh_token="refresh")
    user.domain = "example.com"
    user.authenticated = True
    return user


def test_logout_from_identity_provider(logout_env):
    """The tokens of the user are given to the identity provider, with the allowed UI url"""
    module, calls = logout_env
    location = module.logout_from_identity_provider(get_logged_sso_user(), "http://localhost:3001/en/auth/login")
    assert location == "http://idp/logout"
    assert calls == [("token", "refresh", "id-token", "http://localhost:3001/en/auth/login")]


def test_logout_from_identity_provider_redirect_not_allowed(logout_env):
    """UI url of another origin: not given to the identity provider"""
    module, calls = logout_env
    module.logout_from_identity_provider(get_logged_sso_user(), "http://evil.com/")
    assert calls == [("token", "refresh", "id-token", "")]


def test_logout_from_identity_provider_plain(logout_env):
    """Plain user: nothing to do"""
    module, calls = logout_env
    assert module.logout_from_identity_provider(get_logged_sso_user(auth_kind="plain"), "") == ""
    assert calls == []


def test_logout_from_identity_provider_anonymous(logout_env):
    """User not authenticated (voucher not valid): nothing to do"""
    module, calls = logout_env
    user = get_logged_sso_user()
    user.authenticated = False
    assert module.logout_from_identity_provider(user, "") == ""
    assert calls == []


def test_logout_from_identity_provider_auth_type_changed(logout_env, monkeypatch):
    """The domain does not use this SSO anymore: its settings are not the ones of the tokens"""
    module, calls = logout_env
    monkeypatch.setattr(module, "default_auth", FakeAuthSettings(auth_type="plain"))
    assert module.logout_from_identity_provider(get_logged_sso_user(), "") == ""
    assert calls == []


def test_logout_from_identity_provider_settings_error(logout_env, monkeypatch):
    """The settings cannot be read (database down): the user is logged out of SOGo anyway"""
    module, calls = logout_env
    def fail(domain):
        raise ConnectionError("db down")
    monkeypatch.setattr(module, "_get_domain_auth_and_user_source_settings", fail)
    assert module.logout_from_identity_provider(get_logged_sso_user(), "") == ""


# ========== Tests for build_ui_redirect_url ==========

@pytest.mark.parametrize("ui_redirect, expected", [
    ("http://localhost:3001/en/auth/login/sso", "http://localhost:3001/en/auth/login/sso#token=a%2Fb"),
    ("http://localhost:3001/sso?x=1#frag", "http://localhost:3001/sso?x=1#token=a%2Fb"),
])
def test_build_ui_redirect_url(ui_redirect, expected):
    """The parameters go in the fragment (replaced), the query of the UI url is kept, the values are encoded"""
    assert build_ui_redirect_url(ui_redirect, {"token": "a/b"}) == expected


# ========== Domain picked on the login page (SOGO_S_LOGIN_DOMAINS) ==========

def _login_domains_module(monkeypatch, domainless=False):
    patch_import_manager(monkeypatch, FakeClientSQL())
    system = FakeSystemSettings()
    system.SOGO_S_DOMAINLESS_LOGIN = domainless
    system.SOGO_S_LOGIN_DOMAINS = ["Acme.com", "coyote.com"]
    return ModuleAuth(FakeProcessSettings(), system, get_default_auth_settings(), get_default_user_sources())


def test_picked_domain_is_the_login_domain(monkeypatch):
    """The login is checked as typed ("john"): no @domain needed, the picked domain gives the domain settings"""
    module = _login_domains_module(monkeypatch)

    user, _ = module.get_user_and_domain_user_sources("john", "password", login_domain="ACME.com")

    assert (user.login, user.domain, user.login_domain) == ("john", "acme.com", "acme.com")


def test_picked_domain_with_domainless_login(monkeypatch):
    user, _ = _login_domains_module(monkeypatch, domainless=True).get_user_and_domain_user_sources(
        "john", "password", login_domain="coyote.com")

    assert (user.domain, user.login_domain) == ("coyote.com", "coyote.com")


def test_picked_domain_not_listed_is_refused(monkeypatch):
    module = _login_domains_module(monkeypatch)

    with pytest.raises(RequestException) as error:
        module.get_plain_login_user_sources("john", login_domain="example.com")
    assert error.value.error == err.ERROR_LOGIN_DOMAIN_NOT_LISTED


def test_no_picked_domain_keeps_the_typed_domain_rules(monkeypatch):
    """Without a picked domain the login must carry its domain, as before"""
    user, _ = _login_domains_module(monkeypatch).get_user_and_domain_user_sources("john@example.com", "password")

    assert (user.domain, user.login_domain) == ("example.com", "")
    with pytest.raises(RequestException):
        _login_domains_module(monkeypatch).get_plain_login_user_sources("john")


# ========== Failed logins limit (SOGO_D_LOGIN_CHECK_*) ==========

class FakeLoginCache:
    """Fake redis for the failed logins: sliding window of failure times, block keys, TTLs"""

    def __init__(self):
        self.store = {}
        self.windows = {}
        self.ttls = {}
        self.calls = 0

    def exists(self, key):
        self.calls += 1
        return key in self.store

    def zset_add_in_window(self, key, now, window):
        self.calls += 1
        self.windows[key] = [t for t in self.windows.get(key, []) if t > now - window] + [now]
        self.ttls[key] = window
        return len(self.windows[key])

    def set(self, key, value, ttl, nx=False):
        self.calls += 1
        self.store[key] = value
        self.ttls[key] = ttl
        return True

    def delete(self, *keys):
        self.calls += 1
        for key in keys:
            self.store.pop(key, None)
            self.windows.pop(key, None)

    def close(self):
        pass


def _login_check_module(monkeypatch, max_attempt=3, time_span=10, block_time=60):
    patch_import_manager(monkeypatch, FakeClientSQL())
    auth = get_default_auth_settings()
    auth.SOGO_D_LOGIN_CHECK_MAX_ATTEMPT = max_attempt
    auth.SOGO_D_LOGIN_CHECK_TIME_SPAN = time_span
    auth.SOGO_D_LOGIN_CHECK_BLOCK_TIME = block_time
    cache = FakeLoginCache()
    monkeypatch.setattr(ma, "sogo_cache", lambda: cache)
    clock = {"now": 1000.0}
    monkeypatch.setattr(ma.time, "time", lambda: clock["now"])
    module = ModuleAuth(FakeProcessSettings(), FakeSystemSettings(), auth, get_default_user_sources())
    return module, cache, clock


def _fail(module, login="john@example.com"):
    module.get_user_and_domain_user_sources(login, "wrong")
    module.record_login_result(login, "", False)


def test_login_blocked_after_max_failures(monkeypatch):
    module, cache, _ = _login_check_module(monkeypatch)
    for _ in range(3):
        _fail(module)

    with pytest.raises(RequestException) as exc:
        module.get_user_and_domain_user_sources("john@example.com", "right")

    assert exc.value.error == err.ERROR_LOGIN_BLOCKED
    block_key = cs.LOGIN_BLOCK_KEY_PREFIX + ModuleAuth._login_check_key("john@example.com", "")
    assert cache.ttls[block_key] == 60
    assert cache.windows == {} #The failures are replaced by the block


def test_sliding_window_counts_failures_of_the_last_time_span(monkeypatch):
    """Failures at 0s, 5s, 11s with a 10s window: 2 in the window at 11s (not 1, not 3), so no block"""
    module, cache, clock = _login_check_module(monkeypatch, max_attempt=3, time_span=10)
    _fail(module)
    clock["now"] += 5
    _fail(module)
    clock["now"] += 6
    _fail(module)

    fail_key = cs.LOGIN_FAIL_KEY_PREFIX + ModuleAuth._login_check_key("john@example.com", "")
    assert len(cache.windows[fail_key]) == 2
    assert cache.ttls[fail_key] == 10 #The set expires by itself if no new failure
    module.get_user_and_domain_user_sources("john@example.com", "right") #Not blocked


def test_success_forgets_the_failures(monkeypatch):
    module, cache, _ = _login_check_module(monkeypatch)
    _fail(module)
    _fail(module)

    module.get_user_and_domain_user_sources("john@example.com", "right")
    module.record_login_result("john@example.com", "", True)
    _fail(module)

    assert list(map(len, cache.windows.values())) == [1]


def test_login_case_does_not_give_new_attempts(monkeypatch):
    module, _, _ = _login_check_module(monkeypatch, max_attempt=2)
    _fail(module, "john@example.com")
    _fail(module, "JOHN@Example.com")

    with pytest.raises(RequestException):
        module.get_user_and_domain_user_sources("John@example.com", "right")


def test_picked_domain_is_part_of_the_login(monkeypatch):
    assert ModuleAuth._login_check_key("john", "acme.com") != ModuleAuth._login_check_key("john", "coyote.com")
    assert ModuleAuth._login_check_key("john", "ACME.com") == ModuleAuth._login_check_key("john", "acme.com")


def test_disabled_does_not_touch_redis(monkeypatch):
    module, cache, _ = _login_check_module(monkeypatch, max_attempt=0)
    for _ in range(5):
        _fail(module)

    module.get_user_and_domain_user_sources("john@example.com", "right")
    assert cache.calls == 0


def test_redis_down_does_not_refuse_the_login(monkeypatch):
    module, _, _ = _login_check_module(monkeypatch)

    class DownCache(FakeLoginCache):
        def exists(self, key):
            raise ma.rexc.ConnectionError("down")

        def zset_add_in_window(self, key, now, window):
            raise ma.rexc.ConnectionError("down")

    monkeypatch.setattr(ma, "sogo_cache", DownCache)
    module.get_user_and_domain_user_sources("john@example.com", "right")
    module.record_login_result("john@example.com", "", False) #Logged, never raises


# ========== Domain settings merged on top of the default ones ==========

DEFAULT_DOMAIN_RAW = {
    "AUTH_SETTINGS": {"SOGO_D_AUTH_TYPE": "plain", "SOGO_D_LOGIN_MFA": True,
                      "SOGO_D_LOGIN_MFA_METHOD": ["totp"], "SOGO_D_LOGIN_MFA_FORCE": False},
    "USER_SOURCE": {"source1": {"type": "ldap", "host": "ldap.default.com"}},
}


def test_domain_diff_without_auth_settings_uses_defaults(monkeypatch):
    """The domain table only stores the diff: a domain overriding nothing in AUTH_SETTINGS gets the defaults."""
    fake_client = FakeClientSQL()
    fake_client.select_result = [({"MAIL_SETTINGS": {"x": 1}},)]
    patch_import_manager(monkeypatch, fake_client)

    module = ModuleAuth(FakeProcessSettings(), FakeSystemSettings(), get_default_auth_settings(),
                        get_default_user_sources(), DEFAULT_DOMAIN_RAW)
    auth, sources = module._get_domain_auth_and_user_source_settings("example.com")  # noqa: SLF001

    assert auth.SOGO_D_LOGIN_MFA_METHOD == ["totp"]
    assert sources["source1"].host == "ldap.default.com"


def test_domain_diff_partial_override(monkeypatch):
    fake_client = FakeClientSQL()
    fake_client.select_result = [({"AUTH_SETTINGS": {"SOGO_D_LOGIN_MFA_FORCE": True}},)]
    patch_import_manager(monkeypatch, fake_client)

    module = ModuleAuth(FakeProcessSettings(), FakeSystemSettings(), get_default_auth_settings(),
                        get_default_user_sources(), DEFAULT_DOMAIN_RAW)
    auth = module.get_auth_settings_for_user("alice@example.com")

    assert auth.SOGO_D_LOGIN_MFA_FORCE is True
    assert auth.SOGO_D_LOGIN_MFA_METHOD == ["totp"]
    assert auth.SOGO_D_AUTH_TYPE == "plain"


def test_auth_settings_for_domain(monkeypatch):
    """Settings of a known domain (e.g. kept in an MFA session): the login is not needed"""
    fake_client = FakeClientSQL()
    fake_client.select_result = [({"AUTH_SETTINGS": {"SOGO_D_LOGIN_MFA_FORCE": True}},)]
    patch_import_manager(monkeypatch, fake_client)
    system = FakeSystemSettings()
    system.SOGO_S_DOMAINLESS_LOGIN = False

    module = ModuleAuth(FakeProcessSettings(), system, get_default_auth_settings(),
                        get_default_user_sources(), DEFAULT_DOMAIN_RAW)

    assert module.get_auth_settings_for_domain("Example.com").SOGO_D_LOGIN_MFA_FORCE is True
