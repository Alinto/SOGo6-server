"""
Tests unitaires pour InterfaceAuthUser (Interface layer).
Ces tests utilisent des fake modules pour tester la logique de l'interface.
"""
import pytest
from app.interface.auth.InterfaceAuthUser import InterfaceAuthUser
from app.utils.exceptions import RequestException, BugException
from app.utils import errors as err


class FakeModuleAuth:
    """Fake ModuleAuth for testing InterfaceAuthUser."""
    def __init__(self, process, system_settings, default_auth, default_us_source):
        self.process = process
        self.system_settings = system_settings
        self.default_auth = default_auth
        self.default_us_source = default_us_source

        # Tracking
        self.get_login_mech_args = None
        self.get_user_and_domain_user_sources_args = None
        self.generate_voucher_from_user_args = None
        self.logout_user_args = None
        self.logout_from_identity_provider_args = None
        self.sso_ui_redirect = ""

        # Results
        self.get_login_mech_result = {"mechanism": "plain", "redirect": None}
        self.get_user_and_domain_user_sources_result = (None, {})
        self.get_user_and_domain_user_sources_error = None #RequestException raised instead
        self.logout_from_identity_provider_result = ""
        self.generate_voucher_from_user_result = {"voucher": "test-voucher-123", "expiry": "2026-02-13"}

    def get_login_mech(self, user_uid, ui_redirect, callback_url_builder, login_domain=""):
        """Get login mechanism for user."""
        self.get_login_mech_args = (user_uid, ui_redirect)
        self.get_login_mech_domain = login_domain
        return self.get_login_mech_result

    def get_user_and_domain_user_sources(self, uid, password, login_domain=""):
        """Get user object and domain user sources."""
        self.get_user_and_domain_user_sources_args = (uid, password)
        self.login_domain_arg = login_domain
        if self.get_user_and_domain_user_sources_error:
            raise self.get_user_and_domain_user_sources_error
        return self.get_user_and_domain_user_sources_result

    def get_plain_login_user_sources(self, login, login_domain=""):
        """Check the domain of a login and get its user sources."""
        if self.get_user_and_domain_user_sources_error:
            raise self.get_user_and_domain_user_sources_error
        return "", {}

    def record_login_result(self, login, login_domain, success):
        """Count a failed login or forget the failures."""
        self.login_results = getattr(self, "login_results", []) + [(login, login_domain, success)]

    def generate_voucher_from_user(self, user):
        """Generate voucher for authenticated user."""
        self.generate_voucher_from_user_args = user
        return self.generate_voucher_from_user_result

    def save_user_session(self, user):
        """Save again the user session."""
        self.saved_sessions = getattr(self, "saved_sessions", []) + [user]
        return True

    def logout_user(self, voucher_data):
        """Revoke the session associated with the given voucher."""
        self.logout_user_args = voucher_data

    def logout_from_identity_provider(self, user, post_logout_redirect):
        """Logout from the identity provider of a SSO user."""
        self.logout_from_identity_provider_args = (user, post_logout_redirect)
        return self.logout_from_identity_provider_result

    def get_auth_settings_for_user(self, uid, login_domain=""):
        """Return the effective auth settings of the user's domain."""
        self.auth_settings_login_domain = login_domain
        return {"auth_settings_for": uid}

    def get_auth_settings_for_domain(self, domain):
        """Return the effective auth settings of a domain."""
        return {"auth_settings_for_domain": domain}


class FakeModuleMfa:
    """Fake ModuleMfa for testing InterfaceAuthUser."""
    start_login_result = None
    verify_login_result = None
    verify_login_exception = None
    instances: list = []

    def __init__(self, process, auth_settings):
        self.process = process
        self.auth_settings = auth_settings
        self.start_login_args = None
        self.verify_login_args = None
        FakeModuleMfa.instances.append(self)

    def start_login(self, user, ip=None):
        """No second factor by default."""
        self.start_login_args = (user, ip)
        return FakeModuleMfa.start_login_result

    def verify_login(self, mfa_session, code, ip=None):
        """Check the MFA code."""
        self.verify_login_args = (mfa_session, code, ip)
        if FakeModuleMfa.verify_login_exception is not None:
            raise FakeModuleMfa.verify_login_exception
        return FakeModuleMfa.verify_login_result

    def issue_user_voucher(self, user):
        """Issue the user session."""
        return {"jwt_token": f"user-voucher-{user.uid}"}


class FakeModuleUserSource:
    """Fake ModuleUserSource for testing."""
    def __init__(self, domain_user_sources):
        self.domain_user_sources = domain_user_sources

        # Tracking
        self.check_login_args = None
        self.get_contact_info_args = None

        # Results
        self.check_login_result = True
        self.get_contact_info_result = {
            "email": "user@example.com",
            "name": "Test User",
            "phone": "+33123456789"
        }

    def check_login(self, user):
        """Check if login is valid."""
        self.check_login_args = user
        return self.check_login_result

    def get_contact_info(self, uid):
        """Get contact info for user."""
        self.get_contact_info_args = uid
        return self.get_contact_info_result


class FakeModuleUserProfile:
    """Fake ModuleUserProfile for testing."""
    def __init__(self, process, default_domain):
        self.process = process
        self.default_domain = default_domain

        # Tracking
        self.is_user_profile_present_args = None
        self.create_user_profile_args = None
        self.update_user_folders_args = None
        self.get_user_profile_args = None

        # Results
        self.is_user_profile_present_result = False
        self.folders = None  # Folders of the stored profile, None without profile

    def is_user_profile_present(self, uid):
        """Check if user profile exists."""
        self.is_user_profile_present_args = uid
        return self.is_user_profile_present_result or self.folders is not None

    def create_user_profile(self, user):
        """Create user profile."""
        self.create_user_profile_args = user
        self.folders = {}

    def update_user_folders(self, uid, calendar_key, addressbook_key):
        """Update user folders with calendar and addressbook keys."""
        self.update_user_folders_args = (uid, calendar_key, addressbook_key)
        self.folders = {"CALENDAR": calendar_key, "ADDRESSBOOKS": addressbook_key}

    def get_partial_user_preferences(self, uid, subparent):
        """Return fake general preferences carrying the user timezone."""
        return {"USER_GENERAL": {"SOGO_U_TIMEZONE": "Europe/Paris"}}

    def get_user_profile(self, user):
        """Fill the user with its profile."""
        self.get_user_profile_args = user
        if self.folders is None:
            raise RequestException(err.ERROR_USER_PROFILE_NOT_FOUND.m, err.ERROR_USER_PROFILE_NOT_FOUND)
        # A FakeUser holds its folders, a User reads them from its profile
        getattr(user, "profile", user).folders = self.folders


class FakeCalendarObject:
    """Fake calendar object returned by create_personal_calendar."""
    def __init__(self, key="fake-calendar-key"):
        self.key = key


class FakeModuleCalendar:
    """Fake ModuleCalendar for testing."""
    def __init__(self, *args, **kwargs):
        self.create_personal_calendar_args = None
        self.create_personal_calendar_timezone = None

    def create_personal_calendar(self, user_uid, name="Personal Calendar", tz="UTC"):
        """Create personal calendar."""
        self.create_personal_calendar_args = user_uid
        self.create_personal_calendar_timezone = tz
        return FakeCalendarObject()


class FakeAddressbookObject:
    """Fake addressbook object returned by create_personal_addressbook."""
    def __init__(self, key="fake-addressbook-key"):
        self.key = key


class FakeModuleContact:
    """Fake ModuleContact for testing."""
    def __init__(self, *args, **kwargs):
        self.create_personal_addressbook_args = None

    def create_personal_addressbook(self, user_uid, name="Personal contacts"):
        """Create personal address book."""
        self.create_personal_addressbook_args = user_uid
        return FakeAddressbookObject()


class FakeUser:
    """Fake User object for testing."""
    def __init__(self, uid, password, authenticated=False):
        self.uid = uid
        self.login = uid
        self.login_domain = ""
        self.password = password
        self.mail = uid
        self.domain = uid.split("@")[-1]
        self.source_id = "source1"
        self.user_class = "user"
        self.authenticated = authenticated
        self.folders = {}
        self.domain = uid.split("@")[1] if "@" in uid else ""


ANONYMOUS_USER = FakeUser("anonymous", "anonymous", authenticated=False)
ONBOARDED_FOLDERS = {"CALENDAR": "calendar-key", "ADDRESSBOOKS": "addressbook-key"}


class FakeCache:
    """Fake cache client keeping the onboarding lock."""
    def __init__(self):
        self.keys = {}
        self.reads = []

    def get(self, key, expected_type):
        """Return the value of a key, None if absent."""
        self.reads.append(key)
        return self.keys.get(key)

    def set(self, key, value, ttl, nx=False):
        """Store a value, or refuse it with nx when the key is held."""
        if nx and key in self.keys:
            return False
        self.keys[key] = value
        return True

    def delete(self, *keys):
        """Delete keys."""
        for key in keys:
            self.keys.pop(key, None)


USER_DOMAIN_SETTINGS = {"USER_MODULE": {}, "MAIL_SETTINGS": {"SOGO_D_IMAP_AUTH_MECH": "xoauth2"}}


class FakeModuleAdminConfig:
    """Fake ModuleAdminConfig for testing, returns USER_DOMAIN_SETTINGS for every domain."""
    get_one_domain_setting_args = None

    def __init__(self, process):
        self.process = process

    def get_one_domain_setting(self, domain_id):
        """Return the settings of the domain."""
        FakeModuleAdminConfig.get_one_domain_setting_args = domain_id
        return {"domain_name": domain_id, "settings": USER_DOMAIN_SETTINGS, "origin": {}}


class FakeModuleMail:
    """Fake ModuleMail for testing."""
    last_instance = None

    def __init__(self, user, mail_settings, process_setting):
        self.user = user
        self.mail_settings = mail_settings
        self.process = process_setting
        self.create_special_folders_args = None
        FakeModuleMail.last_instance = self

    def create_special_folders_if_not_exist(self, account_id):
        """Create special folders if they don't exist."""
        self.create_special_folders_args = account_id


def patch_modules_on_interface(monkeypatch, fake_module_auth, fake_module_user_profile, fake_module_user_source_class):
    """Patch modules in InterfaceAuthUser."""
    monkeypatch.setattr(
        "app.interface.auth.InterfaceAuthUser.ModuleAuth",
        lambda *args, **kwargs: fake_module_auth
    )
    monkeypatch.setattr(
        "app.interface.auth.InterfaceAuthUser.ModuleUserProfile",
        lambda *args, **kwargs: fake_module_user_profile
    )
    monkeypatch.setattr(
        "app.interface.auth.InterfaceAuthUser.ModuleUserSource",
        fake_module_user_source_class
    )
    monkeypatch.setattr(
        "app.interface.auth.InterfaceAuthUser.ModuleCalendar",
        FakeModuleCalendar
    )
    monkeypatch.setattr(
        "app.interface.auth.InterfaceAuthUser.ModuleContact",
        FakeModuleContact
    )
    monkeypatch.setattr(
        "app.interface.auth.InterfaceAuthUser.ModuleMail",
        FakeModuleMail
    )
    monkeypatch.setattr(
        "app.interface.auth.InterfaceAuthUser.ModuleAdminConfig",
        FakeModuleAdminConfig
    )
    # Class-level tracking: reset so a value from a previous test cannot leak
    monkeypatch.setattr(FakeModuleAdminConfig, "get_one_domain_setting_args", None)
    FakeModuleMfa.start_login_result = None
    FakeModuleMfa.verify_login_result = None
    FakeModuleMfa.verify_login_exception = None
    FakeModuleMfa.instances = []
    monkeypatch.setattr(
        "app.interface.auth.InterfaceAuthUser.ModuleMfa",
        FakeModuleMfa
    )
    fake_cache = FakeCache()
    monkeypatch.setattr("app.interface.auth.InterfaceAuthUser.sogo_cache", lambda: fake_cache)
    return fake_cache


# ========== Tests for get_login_mech ==========

def test_get_login_mech_success(monkeypatch):
    """Test getting login mechanism for a valid user."""
    fake_auth = FakeModuleAuth(None, None, None, None)
    fake_profile = FakeModuleUserProfile(None, None)

    patch_modules_on_interface(monkeypatch, fake_auth, fake_profile, FakeModuleUserSource)

    interface = InterfaceAuthUser(
        process={"test": "config"},
        system={"SYSTEM_SETTINGS": {"test": "value"}},
        default_domain={"AUTH_SETTINGS": {"test": "value"}, "USER_SOURCE": {}},
        user=ANONYMOUS_USER
    )

    result, status_code = interface.get_login_mech(user_uid="testuser@example.com", redirect="/dashboard", callback_url_builder=lambda kind, domain: "")

    assert status_code == 200
    assert result["data"]["mechanism"] == "plain"
    assert fake_auth.get_login_mech_args == ("testuser@example.com", "/dashboard")


def test_get_login_mech_request_exception(monkeypatch):
    """Test error handling when getting login mechanism fails."""
    fake_auth = FakeModuleAuth(None, None, None, None)
    fake_auth.get_login_mech = lambda *args: (_ for _ in ()).throw(
        RequestException("Domain not found", err.ERROR_DOMAIN_NAME_NOT_FOUND)
    )
    fake_profile = FakeModuleUserProfile(None, None)

    patch_modules_on_interface(monkeypatch, fake_auth, fake_profile, FakeModuleUserSource)

    interface = InterfaceAuthUser(
        process={"test": "config"},
        system={"SYSTEM_SETTINGS": {"test": "value"}},
        default_domain={"AUTH_SETTINGS": {"test": "value"}, "USER_SOURCE": {}},
        user=ANONYMOUS_USER
    )

    result, status_code = interface.get_login_mech(user_uid="unknown@example.com", redirect="/dashboard", callback_url_builder=lambda kind, domain: "")

    assert status_code == 404
    assert result["error_code"] == err.ERROR_DOMAIN_NAME_NOT_FOUND.c


# ========== Tests for plain_login ==========

def test_plain_login_success(monkeypatch):
    """Test successful plain login."""
    fake_auth = FakeModuleAuth(None, None, None, None)
    fake_user = FakeUser("testuser@example.com", "secret123")
    fake_auth.get_user_and_domain_user_sources_result = (fake_user, {"source1": {}})

    fake_profile = FakeModuleUserProfile(None, None)
    fake_profile.is_user_profile_present_result = True  # User already exists
    fake_profile.folders = ONBOARDED_FOLDERS

    fake_us_instance = FakeModuleUserSource({})
    def fake_us_class(sources):
        return fake_us_instance

    fake_cache = patch_modules_on_interface(monkeypatch, fake_auth, fake_profile, fake_us_class)

    interface = InterfaceAuthUser(
        process={"test": "config"},
        system={"SYSTEM_SETTINGS": {"test": "value"}},
        default_domain={"AUTH_SETTINGS": {"test": "value"}, "USER_SOURCE": {}},
        user=ANONYMOUS_USER
    )

    data = {"username": "testuser@example.com", "password": "secret123"}
    result, status_code = interface.plain_login(data)

    assert status_code == 200
    assert result["data"]["voucher"] == "test-voucher-123"
    assert fake_auth.get_user_and_domain_user_sources_args == ("testuser@example.com", "secret123")
    assert fake_us_instance.check_login_args == fake_user
    # The profile of an onboarded user is read without looking at the onboarding lock
    assert not fake_cache.reads
    assert fake_auth.login_results == [("testuser@example.com", "", True)]


def test_plain_login_failed_authentication(monkeypatch):
    """Test failed authentication."""
    fake_auth = FakeModuleAuth(None, None, None, None)
    fake_user = FakeUser("testuser@example.com", "wrong")
    fake_auth.get_user_and_domain_user_sources_result = (fake_user, {"source1": {}})

    fake_profile = FakeModuleUserProfile(None, None)

    fake_us_instance = FakeModuleUserSource({})
    fake_us_instance.check_login_result = False  # Login fails
    def fake_us_class(sources):
        return fake_us_instance

    patch_modules_on_interface(monkeypatch, fake_auth, fake_profile, fake_us_class)

    interface = InterfaceAuthUser(
        process={"test": "config"},
        system={"SYSTEM_SETTINGS": {"test": "value"}},
        default_domain={"AUTH_SETTINGS": {"test": "value"}, "USER_SOURCE": {}},
        user=ANONYMOUS_USER
    )

    data = {"username": "testuser@example.com", "password": "wrong"}
    _result, status_code = interface.plain_login(data)

    assert status_code == 401
    assert fake_auth.login_results == [("testuser@example.com", "", False)]


def test_plain_login_domain_with_sso(monkeypatch):
    """The domain of the user uses a SSO: the password is refused, nothing is checked"""
    fake_auth = FakeModuleAuth(None, None, None, None)
    fake_auth.get_user_and_domain_user_sources_error = RequestException(error=err.ERROR_PLAIN_LOGIN_NOT_ALLOWED)
    fake_us_instance = FakeModuleUserSource({})
    patch_modules_on_interface(monkeypatch, fake_auth, FakeModuleUserProfile(None, None), lambda sources: fake_us_instance)
    interface = InterfaceAuthUser(
        process={"test": "config"},
        system={"SYSTEM_SETTINGS": {"test": "value"}},
        default_domain={"AUTH_SETTINGS": {"test": "value"}, "USER_SOURCE": {}},
        user=ANONYMOUS_USER
    )

    result, status_code = interface.plain_login({"username": "user@example.com", "password": "secret"})

    assert status_code == err.ERROR_PLAIN_LOGIN_NOT_ALLOWED.h
    assert result["error_code"] == err.ERROR_PLAIN_LOGIN_NOT_ALLOWED.c
    assert fake_auth.generate_voucher_from_user_args is None


def test_plain_login_already_logged_in_same_user(monkeypatch):
    """Test that a login request from an already authenticated user for the same uid is short-circuited."""
    fake_auth = FakeModuleAuth(None, None, None, None)
    fake_profile = FakeModuleUserProfile(None, None)

    fake_us_instance = FakeModuleUserSource({})
    def fake_us_class(sources):
        return fake_us_instance

    patch_modules_on_interface(monkeypatch, fake_auth, fake_profile, fake_us_class)

    logged_user = FakeUser("testuser@example.com", "secret123", authenticated=True)
    interface = InterfaceAuthUser(
        process={"test": "config"},
        system={"SYSTEM_SETTINGS": {"test": "value"}},
        default_domain={"AUTH_SETTINGS": {"test": "value"}, "USER_SOURCE": {}},
        user=logged_user
    )

    data = {"username": "testuser@example.com", "password": "secret123"}
    result, status_code = interface.plain_login(data, "current-jwt-token")

    assert status_code == 200
    assert result["error_code"] == err.ERROR_NO_ERROR.c
    # The current token is returned as is
    assert result["data"] == {"jwt_token": "current-jwt-token"}
    # No new session should have been created
    assert fake_auth.get_user_and_domain_user_sources_args is None


def test_plain_login_already_logged_in_different_user_proceeds(monkeypatch):
    """Test that an authenticated user trying to login as someone else goes through the normal flow."""
    fake_auth = FakeModuleAuth(None, None, None, None)
    fake_user = FakeUser("otheruser@example.com", "secret123")
    fake_auth.get_user_and_domain_user_sources_result = (fake_user, {"source1": {}})

    fake_profile = FakeModuleUserProfile(None, None)
    fake_profile.is_user_profile_present_result = True  # User already exists
    fake_profile.folders = ONBOARDED_FOLDERS

    fake_us_instance = FakeModuleUserSource({})
    def fake_us_class(sources):
        return fake_us_instance

    patch_modules_on_interface(monkeypatch, fake_auth, fake_profile, fake_us_class)

    logged_user = FakeUser("testuser@example.com", "secret123", authenticated=True)
    interface = InterfaceAuthUser(
        process={"test": "config"},
        system={"SYSTEM_SETTINGS": {"test": "value"}},
        default_domain={"AUTH_SETTINGS": {"test": "value"}, "USER_SOURCE": {}},
        user=logged_user
    )

    data = {"username": "otheruser@example.com", "password": "secret123"}
    result, status_code = interface.plain_login(data)

    assert status_code == 200
    assert result["data"]["voucher"] == "test-voucher-123"
    assert fake_auth.get_user_and_domain_user_sources_args == ("otheruser@example.com", "secret123")


def test_plain_login_create_user_profile(monkeypatch):
    """Test plain login creates user profile and personal calendar on first login."""
    fake_auth = FakeModuleAuth(None, None, None, None)
    fake_user = FakeUser("newuser@example.com", "secret123")
    fake_auth.get_user_and_domain_user_sources_result = (fake_user, {"source1": {}})

    fake_profile = FakeModuleUserProfile(None, None)
    fake_profile.is_user_profile_present_result = False  # New user

    fake_us_instance = FakeModuleUserSource({})
    def fake_us_class(sources):
        return fake_us_instance

    fake_cache = patch_modules_on_interface(monkeypatch, fake_auth, fake_profile, fake_us_class)

    interface = InterfaceAuthUser(
        process={"test": "config"},
        system={"SYSTEM_SETTINGS": {"test": "value"}},
        default_domain={"AUTH_SETTINGS": {"test": "value"}, "USER_SOURCE": {}, "MAIL_SETTINGS": {"test": "value"}},
        user=ANONYMOUS_USER
    )

    data = {"username": "newuser@example.com", "password": "secret123"}
    _result, status_code = interface.plain_login(data)

    assert status_code == 200
    # The onboarding lock is released
    assert not fake_cache.keys
    assert fake_profile.create_user_profile_args is not None
    assert fake_profile.create_user_profile_args.uid == "newuser@example.com"
    # The settings of the user's domain are read to create the new profile
    assert FakeModuleAdminConfig.get_one_domain_setting_args == "example.com"
    assert interface._module_calendar.create_personal_calendar_args == "newuser@example.com"  # pylint: disable=protected-access
    # The user's preferred timezone is forwarded to the default calendar.
    assert interface._module_calendar.create_personal_calendar_timezone == "Europe/Paris"  # pylint: disable=protected-access
    # The personal address book is provisioned at first login alongside the calendar.
    assert interface._module_contact.create_personal_addressbook_args == "newuser@example.com"  # pylint: disable=protected-access


def test_plain_login_profile_creation_request_exception(monkeypatch):
    """Test error handling when user profile creation fails with RequestException."""
    fake_auth = FakeModuleAuth(None, None, None, None)
    fake_user = FakeUser("newuser@example.com", "secret123")
    fake_auth.get_user_and_domain_user_sources_result = (fake_user, {"source1": {}})

    fake_profile = FakeModuleUserProfile(None, None)
    fake_profile.is_user_profile_present_result = False
    fake_profile.create_user_profile = lambda *args: (_ for _ in ()).throw(
        RequestException("User profile creation failed", err.ERROR_USER_PROFILE_CREATION_FAILED)
    )

    fake_us_instance = FakeModuleUserSource({})
    def fake_us_class(sources):
        return fake_us_instance

    fake_cache = patch_modules_on_interface(monkeypatch, fake_auth, fake_profile, fake_us_class)

    interface = InterfaceAuthUser(
        process={"test": "config"},
        system={"SYSTEM_SETTINGS": {"test": "value"}},
        default_domain={"AUTH_SETTINGS": {"test": "value"}, "USER_SOURCE": {}, "MAIL_SETTINGS": {"test": "value"}},
        user=ANONYMOUS_USER
    )

    data = {"username": "newuser@example.com", "password": "secret123"}
    result, status_code = interface.plain_login(data)

    # RequestException should set the http_status
    assert status_code >= 500
    assert result["error_code"] == err.ERROR_USER_PROFILE_CREATION_FAILED.c
    # The onboarding lock is released for the next request to retry
    assert not fake_cache.keys
    # No session is created when the onboarding failed
    assert fake_auth.generate_voucher_from_user_args is None


def test_plain_login_onboarding_uses_user_domain_settings(monkeypatch):
    """The onboarding uses the settings of the user's domain, not the default domain ones"""
    fake_auth = FakeModuleAuth(None, None, None, None)
    fake_user = FakeUser("newuser@example.com", "secret123")
    fake_auth.get_user_and_domain_user_sources_result = (fake_user, {"source1": {}})
    fake_profile = FakeModuleUserProfile(None, None)
    fake_profile.is_user_profile_present_result = False
    profile_settings = []
    patch_modules_on_interface(monkeypatch, fake_auth, fake_profile, lambda sources: FakeModuleUserSource({}))
    monkeypatch.setattr("app.interface.auth.InterfaceAuthUser.ModuleUserProfile",
                        lambda process, domain_settings: profile_settings.append(domain_settings) or fake_profile)
    monkeypatch.setattr("app.interface.auth.InterfaceAuthUser.MailSettingsObj", lambda settings: settings)

    interface = InterfaceAuthUser(
        process={"test": "config"},
        system={"SYSTEM_SETTINGS": {"test": "value"}},
        default_domain={"AUTH_SETTINGS": {"test": "value"}, "USER_SOURCE": {}, "MAIL_SETTINGS": {"SOGO_D_IMAP_AUTH_MECH": "login"}},
        user=ANONYMOUS_USER
    )

    _result, status_code = interface.plain_login({"username": "newuser@example.com", "password": "secret123"})

    assert status_code == 200
    assert FakeModuleAdminConfig.get_one_domain_setting_args == "example.com"
    assert profile_settings[-1] is USER_DOMAIN_SETTINGS
    assert FakeModuleMail.last_instance.mail_settings == USER_DOMAIN_SETTINGS["MAIL_SETTINGS"]


def test_plain_login_profile_creation_bug_exception(monkeypatch):
    """Test error handling when user profile creation fails with BugException."""
    fake_auth = FakeModuleAuth(None, None, None, None)
    fake_user = FakeUser("newuser@example.com", "secret123")
    fake_auth.get_user_and_domain_user_sources_result = (fake_user, {"source1": {}})

    fake_profile = FakeModuleUserProfile(None, None)
    fake_profile.is_user_profile_present_result = False
    fake_profile.create_user_profile = lambda *args: (_ for _ in ()).throw(
        BugException("Unexpected error", err.ERROR_BUG_UNKNOWN_ORDER)
    )

    fake_us_instance = FakeModuleUserSource({})
    def fake_us_class(sources):
        return fake_us_instance

    patch_modules_on_interface(monkeypatch, fake_auth, fake_profile, fake_us_class)

    interface = InterfaceAuthUser(
        process={"test": "config"},
        system={"SYSTEM_SETTINGS": {"test": "value"}},
        default_domain={"AUTH_SETTINGS": {"test": "value"}, "USER_SOURCE": {}, "MAIL_SETTINGS": {"test": "value"}},
        user=ANONYMOUS_USER
    )

    data = {"username": "newuser@example.com", "password": "secret123"}

    # BugException is not caught in plain_login, so it propagates
    with pytest.raises(BugException) as exc_info:
        interface.plain_login(data)

    assert exc_info.value.error == err.ERROR_BUG_UNKNOWN_ORDER


# ========== Tests for the onboarding of a first sign-in ==========

def _onboarding_interface(monkeypatch, fake_profile):
    """Build the interface for a user who never signed in, with fake modules and cache."""
    fake_auth = FakeModuleAuth(None, None, None, None)
    fake_auth.get_user_and_domain_user_sources_result = (FakeUser("newuser@example.com", "secret123"), {"source1": {}})
    fake_cache = patch_modules_on_interface(
        monkeypatch, fake_auth, fake_profile, lambda sources: FakeModuleUserSource({})
    )
    interface = InterfaceAuthUser(
        process={"test": "config"},
        system={"SYSTEM_SETTINGS": {"test": "value"}},
        default_domain={"AUTH_SETTINGS": {"test": "value"}, "USER_SOURCE": {}, "MAIL_SETTINGS": {"test": "value"}},
        user=ANONYMOUS_USER
    )
    return interface, fake_cache


def test_onboarding_waits_for_other_request(monkeypatch):
    """A request arriving during the onboarding run by another one waits for it and creates nothing."""
    fake_profile = FakeModuleUserProfile(None, None)
    interface, fake_cache = _onboarding_interface(monkeypatch, fake_profile)
    fake_cache.keys["onboarding_lock:newuser@example.com"] = "other request"

    def other_request_ends(_seconds):
        fake_cache.keys.clear()
        fake_profile.folders = ONBOARDED_FOLDERS

    monkeypatch.setattr("app.interface.auth.InterfaceAuthUser.sleep", other_request_ends)

    _result, status_code = interface.plain_login({"username": "newuser@example.com", "password": "secret123"})

    assert status_code == 200
    assert fake_profile.create_user_profile_args is None


def test_onboarding_running_too_long(monkeypatch):
    """A request gives up when the onboarding of another one lasts more than the wait timeout."""
    fake_profile = FakeModuleUserProfile(None, None)
    interface, fake_cache = _onboarding_interface(monkeypatch, fake_profile)
    fake_cache.keys["onboarding_lock:newuser@example.com"] = "other request"
    clock = iter([0.0, 11.0])
    monkeypatch.setattr("app.interface.auth.InterfaceAuthUser.monotonic", lambda: next(clock))
    monkeypatch.setattr("app.interface.auth.InterfaceAuthUser.sleep", lambda _seconds: None)

    with pytest.raises(RequestException) as exc_info:
        interface.onboard_user_and_fill_info(FakeUser("newuser@example.com", "secret123"), fake_cache)

    assert exc_info.value.error == err.ERROR_LOGIN_ONBOARDING_RUNNING
    assert fake_profile.create_user_profile_args is None


def test_onboarding_lock_taken_meanwhile(monkeypatch):
    """A request losing the lock to another one, which onboards the user, creates nothing."""
    fake_profile = FakeModuleUserProfile(None, None)
    interface, fake_cache = _onboarding_interface(monkeypatch, fake_profile)

    def other_request_onboards(key, value, ttl, nx=False):
        fake_profile.folders = ONBOARDED_FOLDERS
        return False

    fake_cache.set = other_request_onboards

    _result, status_code = interface.plain_login({"username": "newuser@example.com", "password": "secret123"})

    assert status_code == 200
    assert fake_profile.create_user_profile_args is None


def test_onboarding_keeps_lock_of_other_request(monkeypatch):
    """A lock expired during the onboarding and taken by another request is left to that request."""
    fake_profile = FakeModuleUserProfile(None, None)
    interface, fake_cache = _onboarding_interface(monkeypatch, fake_profile)

    def lock_expired_and_taken(_user):
        fake_cache.keys["onboarding_lock:newuser@example.com"] = "other request"

    fake_profile.create_user_profile = lock_expired_and_taken

    interface.plain_login({"username": "newuser@example.com", "password": "secret123"})

    assert fake_cache.keys == {"onboarding_lock:newuser@example.com": "other request"}


def test_onboard_user_and_fill_info(monkeypatch):
    """A user who never signed in is onboarded before its profile is read."""
    fake_profile = FakeModuleUserProfile(None, None)
    interface, fake_cache = _onboarding_interface(monkeypatch, fake_profile)
    user = FakeUser("newuser@example.com", "secret123")

    interface.onboard_user_and_fill_info(user, fake_cache)

    assert fake_profile.create_user_profile_args is user
    assert user.folders == {"CALENDAR": "fake-calendar-key", "ADDRESSBOOKS": "fake-addressbook-key"}
    assert not fake_cache.keys


def test_fill_info_of_onboarded_user(monkeypatch):
    """The profile of an onboarded user is read without looking at the onboarding lock."""
    fake_profile = FakeModuleUserProfile(None, None)
    fake_profile.folders = ONBOARDED_FOLDERS
    interface, fake_cache = _onboarding_interface(monkeypatch, fake_profile)
    user = FakeUser("alice@example.com", "secret123")

    interface.onboard_user_and_fill_info(user, fake_cache)

    assert user.folders is fake_profile.folders
    assert not fake_cache.reads
    assert fake_profile.is_user_profile_present_args is None


# ========== Tests for logout ==========

def test_logout_success(monkeypatch):
    """Test successful logout: delegates to module_auth and returns 200."""
    fake_auth = FakeModuleAuth(None, None, None, None)
    fake_profile = FakeModuleUserProfile(None, None)

    patch_modules_on_interface(monkeypatch, fake_auth, fake_profile, FakeModuleUserSource)

    interface = InterfaceAuthUser(
        process={"test": "config"},
        system={"SYSTEM_SETTINGS": {"test": "value"}},
        default_domain={"AUTH_SETTINGS": {"test": "value"}, "USER_SOURCE": {}},
        user=ANONYMOUS_USER
    )

    result, status_code = interface.logout("fake-jwt-token")

    assert status_code == 200
    assert result["data"] == {"location": ""}
    assert fake_auth.logout_user_args == "fake-jwt-token"
    assert fake_auth.logout_from_identity_provider_args == (ANONYMOUS_USER, "")


def test_logout_sso_location(monkeypatch):
    """SSO user: the logout url of the identity provider is returned, the UI url is given to it"""
    fake_auth = FakeModuleAuth(None, None, None, None)
    fake_auth.logout_from_identity_provider_result = "http://idp/logout?id_token_hint=jwt"
    patch_modules_on_interface(monkeypatch, fake_auth, FakeModuleUserProfile(None, None), FakeModuleUserSource)
    user = FakeUser("user@example.com", "token", authenticated=True)
    interface = InterfaceAuthUser(
        process={"test": "config"},
        system={"SYSTEM_SETTINGS": {"test": "value"}},
        default_domain={"AUTH_SETTINGS": {"test": "value"}, "USER_SOURCE": {}},
        user=user
    )

    result, status_code = interface.logout("fake-jwt-token", "http://localhost:3001/en/auth/login")

    assert status_code == 200
    assert result["data"] == {"location": "http://idp/logout?id_token_hint=jwt"}
    assert fake_auth.logout_from_identity_provider_args == (user, "http://localhost:3001/en/auth/login")


def test_logout_empty_token(monkeypatch):
    """Test logout with an empty token still calls module_auth.logout_user."""
    fake_auth = FakeModuleAuth(None, None, None, None)
    fake_profile = FakeModuleUserProfile(None, None)

    patch_modules_on_interface(monkeypatch, fake_auth, fake_profile, FakeModuleUserSource)

    interface = InterfaceAuthUser(
        process={"test": "config"},
        system={"SYSTEM_SETTINGS": {"test": "value"}},
        default_domain={"AUTH_SETTINGS": {"test": "value"}, "USER_SOURCE": {}},
        user=ANONYMOUS_USER
    )

    result, status_code = interface.logout("")

    assert status_code == 200
    assert fake_auth.logout_user_args == ""


def test_logout_request_exception_returns_error_response(monkeypatch):
    """Test that a RequestException from logout_user is caught and returns an error response."""
    fake_auth = FakeModuleAuth(None, None, None, None)
    fake_auth.logout_user = lambda voucher_data: (_ for _ in ()).throw(
        RequestException("Voucher has expired or cannot be read", err.ERROR_USER_CREDS_NOT_VALID)
    )
    fake_profile = FakeModuleUserProfile(None, None)

    patch_modules_on_interface(monkeypatch, fake_auth, fake_profile, FakeModuleUserSource)

    interface = InterfaceAuthUser(
        process={"test": "config"},
        system={"SYSTEM_SETTINGS": {"test": "value"}},
        default_domain={"AUTH_SETTINGS": {"test": "value"}, "USER_SOURCE": {}},
        user=ANONYMOUS_USER
    )

    result, status_code = interface.logout("expired-jwt-token")

    assert status_code == err.ERROR_USER_CREDS_NOT_VALID.h
    assert result["error_code"] == err.ERROR_USER_CREDS_NOT_VALID.c


def test_logout_invalid_voucher_type_returns_error_response(monkeypatch):
    """Test that a RequestException for wrong voucher type is properly returned."""
    fake_auth = FakeModuleAuth(None, None, None, None)
    fake_auth.logout_user = lambda voucher_data: (_ for _ in ()).throw(
        RequestException("Wrong data type for voucher", err.ERROR_WRONG_AUTHORIZATION_TYPE)
    )
    fake_profile = FakeModuleUserProfile(None, None)

    patch_modules_on_interface(monkeypatch, fake_auth, fake_profile, FakeModuleUserSource)

    interface = InterfaceAuthUser(
        process={"test": "config"},
        system={"SYSTEM_SETTINGS": {"test": "value"}},
        default_domain={"AUTH_SETTINGS": {"test": "value"}, "USER_SOURCE": {}},
        user=ANONYMOUS_USER
    )

    result, status_code = interface.logout(12345)  # wrong type

    assert status_code == err.ERROR_WRONG_AUTHORIZATION_TYPE.h
    assert result["error_code"] == err.ERROR_WRONG_AUTHORIZATION_TYPE.c


# ========== Tests for sso_callback ==========

UI_REDIRECT = "http://localhost:3001/en/auth/login/sso"


def get_sso_interface(monkeypatch, ui_redirect=UI_REDIRECT, error=None):
    """Interface whose ModuleAuth authenticates a SSO user, or raises error. The UI url is known from the state."""
    fake_auth = FakeModuleAuth(None, None, None, None)
    fake_auth.generate_voucher_from_user_result = {"jwt_token": "jwt"}

    def get_user_from_sso_callback(kind, domain, callback_data, callback_url_builder):
        fake_auth.sso_ui_redirect = ui_redirect
        if error:
            raise RequestException(error=error)
        return FakeUser("user@example.com", "token"), {}

    fake_auth.get_user_from_sso_callback = get_user_from_sso_callback
    fake_profile = FakeModuleUserProfile(None, None)
    fake_profile.is_user_profile_present_result = True
    patch_modules_on_interface(monkeypatch, fake_auth, fake_profile, FakeModuleUserSource)

    interface = InterfaceAuthUser(
        process={"test": "config"},
        system={"SYSTEM_SETTINGS": {"test": "value"}},
        default_domain={"AUTH_SETTINGS": {"test": "value"}, "USER_SOURCE": {}},
        user=ANONYMOUS_USER
    )
    return interface, fake_auth


def test_sso_callback_redirects_with_token(monkeypatch):
    """Success: redirection to the UI with the jwt token in the fragment, never in the query"""
    interface, _ = get_sso_interface(monkeypatch)
    interface.module_user_profile.folders = ONBOARDED_FOLDERS

    result = interface.sso_callback("openid", "example.com", {"code": "abc", "state": "s"}, lambda kind, domain: "")

    assert result == f"{UI_REDIRECT}#token=jwt"


def test_sso_callback_redirects_with_error(monkeypatch):
    """Failure after the state is read: redirection to the UI with the error code"""
    interface, _ = get_sso_interface(monkeypatch, error=err.ERROR_SSO_USER_NOT_FOUND)

    result = interface.sso_callback("openid", "example.com", {"code": "abc", "state": "s"}, lambda kind, domain: "")

    assert result == f"{UI_REDIRECT}#error={err.ERROR_SSO_USER_NOT_FOUND.c}"


def test_sso_callback_unknown_ui_redirect(monkeypatch):
    """Invalid state: the UI url is unknown, the error is returned as an API response"""
    interface, _ = get_sso_interface(monkeypatch, ui_redirect="", error=err.ERROR_SSO_INVALID_STATE)

    result, status_code = interface.sso_callback("openid", "example.com", {"code": "abc", "state": "s"}, lambda kind, domain: "")

    assert status_code == err.ERROR_SSO_INVALID_STATE.h
    assert result["error_code"] == err.ERROR_SSO_INVALID_STATE.c



def test_sso_callback_onboarding_failure_no_session(monkeypatch):
    """Onboarding failure: redirection to the UI with the error, and no session is created"""
    interface, fake_auth = get_sso_interface(monkeypatch)
    fake_profile = interface.module_user_profile
    fake_profile.is_user_profile_present_result = False
    fake_profile.create_user_profile = lambda *args: (_ for _ in ()).throw(
        RequestException(error=err.ERROR_IMAP_UNAIVALABLE)
    )

    result = interface.sso_callback("openid", "example.com", {"code": "abc", "state": "s"}, lambda kind, domain: "")

    assert result == f"{UI_REDIRECT}#error={err.ERROR_IMAP_UNAIVALABLE.c}"
    assert fake_auth.generate_voucher_from_user_args is None


# ========== Tests for check_user_and_fill_info (SSO) ==========

SSO_DOMAIN_SETTINGS = {"AUTH_SETTINGS": {"SOGO_D_AUTH_TYPE": "openid"}, "USER_SOURCE": {}}


class FakeSsoModuleUserSource(FakeModuleUserSource):
    """Fake ModuleUserSource for a SSO user, found or not"""
    user_found = True
    checked_users: list = []

    @staticmethod
    def init_from_domain_settings(domain_settings):
        return FakeSsoModuleUserSource(domain_settings["USER_SOURCE"])

    def check_user_without_password(self, user):
        FakeSsoModuleUserSource.checked_users.append(user)
        return FakeSsoModuleUserSource.user_found


def get_sso_check_interface(monkeypatch, token_valid=True, user_found=True):
    """Interface built with the domain settings of a SSO user, as the before_request does"""
    fake_auth = FakeModuleAuth(None, None, None, None)
    fake_auth.check_sso_access_token_args = None

    def check_sso_access_token(user, auth_settings):
        fake_auth.check_sso_access_token_args = (user, auth_settings)
        return token_valid

    fake_auth.check_sso_access_token = check_sso_access_token
    fake_profile = FakeModuleUserProfile(None, None)
    fake_profile.get_user_profile = lambda user: None
    FakeSsoModuleUserSource.user_found = user_found
    FakeSsoModuleUserSource.checked_users = []
    patch_modules_on_interface(monkeypatch, fake_auth, fake_profile, FakeSsoModuleUserSource)

    user = FakeUser("user@example.com", "token", authenticated=True)
    user.auth_kind = "openid"
    interface = InterfaceAuthUser(
        process={"test": "config"},
        system={"SYSTEM_SETTINGS": {"test": "value"}},
        default_domain=SSO_DOMAIN_SETTINGS,
        user=user
    )
    return interface, fake_auth, user


def test_check_user_and_fill_info_sso(monkeypatch):
    """Valid access token and user still in its user source"""
    interface, fake_auth, user = get_sso_check_interface(monkeypatch)

    success = interface.check_user_and_fill_info(user)

    assert success is True
    checked_user, auth_settings = fake_auth.check_sso_access_token_args
    assert checked_user is user
    assert auth_settings.SOGO_D_AUTH_TYPE == "openid"
    assert FakeSsoModuleUserSource.checked_users == [user]


def test_check_user_and_fill_info_sso_token_not_valid(monkeypatch):
    """Access token expired or revoked on the identity provider: the user is not authenticated anymore"""
    interface, _, user = get_sso_check_interface(monkeypatch, token_valid=False)

    success = interface.check_user_and_fill_info(user)

    assert success is False
    assert FakeSsoModuleUserSource.checked_users == []


def test_check_user_and_fill_info_sso_user_not_found(monkeypatch):
    """Valid access token but the user is not in its user source anymore"""
    interface, _, user = get_sso_check_interface(monkeypatch, user_found=False)

    assert interface.check_user_and_fill_info(user) is False


def test_check_user_and_fill_info_plain_domain_now_sso(monkeypatch):
    """Plain session of a domain that now uses a SSO: the session ends"""
    fake_auth = FakeModuleAuth(None, None, None, None)
    fake_auth.get_user_and_domain_user_sources_error = RequestException(error=err.ERROR_PLAIN_LOGIN_NOT_ALLOWED)
    patch_modules_on_interface(monkeypatch, fake_auth, FakeModuleUserProfile(None, None), FakeModuleUserSource)
    user = FakeUser("user@example.com", "secret", authenticated=True)
    user.auth_kind = "plain"
    interface = InterfaceAuthUser(
        process={"test": "config"},
        system={"SYSTEM_SETTINGS": {"test": "value"}},
        default_domain={"AUTH_SETTINGS": {"test": "value"}, "USER_SOURCE": {}},
        user=user
    )

    assert interface.check_user_and_fill_info(user) is False


# ========== Credentials checked again on each request ==========

def _session_user():
    from app.auth.User import User
    user = User("john", "secret", domain="example.com")
    user.login = "john@example.com"
    user.source_id = "ldap"
    user.ldap_dn = "uid=john,ou=users,dc=example,dc=com"
    user.session_id, user.session_key = "sid", "skey"
    return user


def _check_again(monkeypatch, new_dn, login_error=None):
    fake_auth = FakeModuleAuth(None, None, None, None)
    fake_auth.plain_login_args = None

    def get_plain_login_user_sources(login, login_domain=""):
        fake_auth.plain_login_args = (login, login_domain)
        if login_error:
            raise login_error
        return "example.com", {"ldap": {}}
    fake_auth.get_plain_login_user_sources = get_plain_login_user_sources

    class CheckingUserSource(FakeModuleUserSource):
        def check_login(self, user):
            self.check_login_args = (user.login, user.source_id, user.ldap_dn, user.domain)
            user.ldap_dn = new_dn
            return True

    us_instance = CheckingUserSource({})
    fake_profile = FakeModuleUserProfile(None, None)
    fake_profile.folders = ONBOARDED_FOLDERS
    patch_modules_on_interface(monkeypatch, fake_auth, fake_profile, lambda sources: us_instance)
    user = _session_user()
    interface = InterfaceAuthUser(process={"test": "config"}, system={"SYSTEM_SETTINGS": {"test": "value"}},
                                  default_domain={"AUTH_SETTINGS": {"test": "value"}, "USER_SOURCE": {}}, user=user)
    return interface.check_user_and_fill_info(user), user, us_instance, fake_auth


def test_check_again_checks_the_session_user_itself(monkeypatch):
    success, user, us_instance, fake_auth = _check_again(monkeypatch, "uid=john,ou=users,dc=example,dc=com")

    assert success is True
    assert fake_auth.plain_login_args == ("john@example.com", "")
    # the session user is checked: its source and DN are used, no new user is built
    assert us_instance.check_login_args == ("john@example.com", "ldap", "uid=john,ou=users,dc=example,dc=com", "example.com")
    assert (user.session_id, user.session_key) == ("sid", "skey")
    assert fake_auth.generate_voucher_from_user_args is None
    assert not getattr(fake_auth, "saved_sessions", [])       # same DN: the session is not saved again


def test_check_again_saves_the_session_when_the_dn_changed(monkeypatch):
    _, user, _, fake_auth = _check_again(monkeypatch, "uid=john,ou=moved,dc=example,dc=com")

    assert fake_auth.saved_sessions == [user]


def test_check_again_ends_the_session_when_the_domain_is_refused(monkeypatch):
    """E.g. the domain uses a SSO now"""
    success, _, us_instance, _ = _check_again(monkeypatch, "", login_error=RequestException(error=err.ERROR_PLAIN_LOGIN_NOT_ALLOWED))

    assert success is False
    assert us_instance.check_login_args is None


def test_plain_login_passes_the_picked_domain(monkeypatch):
    fake_auth = FakeModuleAuth(None, None, None, None)
    fake_auth.get_user_and_domain_user_sources_result = (FakeUser("john", "secret"), {})
    fake_us = FakeModuleUserSource({})
    fake_us.check_login_result = False
    patch_modules_on_interface(monkeypatch, fake_auth, FakeModuleUserProfile(None, None), lambda sources: fake_us)
    interface = InterfaceAuthUser(process={"test": "config"}, system={"SYSTEM_SETTINGS": {"test": "value"}},
                                  default_domain={"AUTH_SETTINGS": {"test": "value"}, "USER_SOURCE": {}}, user=ANONYMOUS_USER)

    interface.plain_login({"username": "john", "password": "secret", "domain": "acme.com"})

    assert fake_auth.get_user_and_domain_user_sources_args == ("john", "secret")
    assert fake_auth.login_domain_arg == "acme.com"


def test_get_login_mech_passes_the_picked_domain(monkeypatch):
    fake_auth = FakeModuleAuth(None, None, None, None)
    patch_modules_on_interface(monkeypatch, fake_auth, FakeModuleUserProfile(None, None), FakeModuleUserSource)
    interface = InterfaceAuthUser(process={"test": "config"}, system={"SYSTEM_SETTINGS": {"test": "value"}},
                                  default_domain={"AUTH_SETTINGS": {"test": "value"}, "USER_SOURCE": {}}, user=ANONYMOUS_USER)

    interface.get_login_mech("john", "", lambda kind, domain: "", login_domain="acme.com")

    assert fake_auth.get_login_mech_domain == "acme.com"


def test_plain_login_blocked_after_too_many_failures(monkeypatch):
    """A login blocked by SOGO_D_LOGIN_CHECK_*: refused with 429 before any password check, nothing recorded"""
    fake_auth = FakeModuleAuth(None, None, None, None)
    fake_auth.get_user_and_domain_user_sources_error = RequestException(error=err.ERROR_LOGIN_BLOCKED)
    fake_us_instance = FakeModuleUserSource({})
    patch_modules_on_interface(monkeypatch, fake_auth, FakeModuleUserProfile(None, None), lambda sources: fake_us_instance)
    interface = InterfaceAuthUser(
        process={"test": "config"},
        system={"SYSTEM_SETTINGS": {"test": "value"}},
        default_domain={"AUTH_SETTINGS": {"test": "value"}, "USER_SOURCE": {}},
        user=ANONYMOUS_USER
    )

    result, status_code = interface.plain_login({"username": "john@example.com", "password": "right"})

    assert status_code == 429
    assert result["error_code"] == err.ERROR_LOGIN_BLOCKED.c
    assert fake_us_instance.check_login_args is None
    assert getattr(fake_auth, "login_results", []) == []


# ========== Tests for the MFA step of plain_login and mfa_verify ==========

def _mfa_interface(monkeypatch, fake_auth=None):
    fake_auth = fake_auth or FakeModuleAuth(None, None, None, None)
    fake_auth.get_user_and_domain_user_sources_result = (FakeUser("testuser@example.com", "secret123"), {"source1": {}})
    fake_profile = FakeModuleUserProfile(None, None)
    fake_profile.is_user_profile_present_result = True
    fake_profile.folders = ONBOARDED_FOLDERS
    fake_us_instance = FakeModuleUserSource({})
    patch_modules_on_interface(monkeypatch, fake_auth, fake_profile, lambda sources: fake_us_instance)
    interface = InterfaceAuthUser(
        process={"test": "config"},
        system={"SYSTEM_SETTINGS": {"test": "value"}},
        default_domain={"AUTH_SETTINGS": {"test": "value"}, "USER_SOURCE": {}},
        user=ANONYMOUS_USER
    )
    return interface, fake_auth


def test_plain_login_mfa_required_issues_no_user_session(monkeypatch):
    """With an MFA method, only the MFA voucher is returned."""
    interface, fake_auth = _mfa_interface(monkeypatch)
    FakeModuleMfa.start_login_result = {"mfa_required": True, "provider": "totp", "mfa_token": "mfa-token"}

    result, status_code = interface.plain_login({"username": "testuser@example.com", "password": "secret123"}, ip="1.2.3.4")

    assert status_code == 200
    assert result["data"] == {"mfa_required": True, "provider": "totp", "mfa_token": "mfa-token"}
    assert fake_auth.generate_voucher_from_user_args is None
    mfa = FakeModuleMfa.instances[-1]
    assert mfa.auth_settings == {"auth_settings_for": "testuser@example.com"}
    assert mfa.start_login_args[1] == "1.2.3.4"


def test_plain_login_enrollment_required(monkeypatch):
    interface, fake_auth = _mfa_interface(monkeypatch)
    FakeModuleMfa.start_login_result = {"enrollment_required": True, "allowed_methods": ["totp"], "mfa_token": "t"}

    result, status_code = interface.plain_login({"username": "testuser@example.com", "password": "secret123"})

    assert status_code == 200
    assert result["data"]["enrollment_required"] is True
    assert fake_auth.generate_voucher_from_user_args is None


def test_plain_login_mfa_error(monkeypatch):
    interface, fake_auth = _mfa_interface(monkeypatch)
    def boom(self, user, ip=None):
        raise RequestException("no profile", err.ERROR_USER_PROFILE_NOT_FOUND)
    monkeypatch.setattr(FakeModuleMfa, "start_login", boom)

    result, status_code = interface.plain_login({"username": "testuser@example.com", "password": "secret123"})

    assert status_code == err.ERROR_USER_PROFILE_NOT_FOUND.h
    assert fake_auth.generate_voucher_from_user_args is None


class FakeMfaSession:
    """Fake MfaSession."""
    def __init__(self, stage="verify"):
        self.uid = "testuser@example.com"
        self.domain = "example.com"
        self.stage = stage


def test_mfa_verify_without_session(monkeypatch):
    interface, _ = _mfa_interface(monkeypatch)
    result, status_code = interface.mfa_verify(None, "123456")
    assert status_code == 401
    assert result["error_code"] == err.ERROR_MFA_SESSION_INVALID.c


def test_mfa_verify_enroll_session_refused(monkeypatch):
    interface, _ = _mfa_interface(monkeypatch)
    result, _status = interface.mfa_verify(FakeMfaSession(stage="enroll"), "123456")
    assert result["error_code"] == err.ERROR_MFA_SESSION_INVALID.c


def test_mfa_verify_success(monkeypatch):
    interface, _ = _mfa_interface(monkeypatch)
    FakeModuleMfa.verify_login_result = FakeUser("testuser@example.com", "secret123")
    session = FakeMfaSession()

    result, status_code = interface.mfa_verify(session, "123456", "1.2.3.4")

    assert status_code == 200
    assert result["data"] == {"jwt_token": "user-voucher-testuser@example.com"}
    assert FakeModuleMfa.instances[-1].verify_login_args == (session, "123456", "1.2.3.4")
    # the login may not carry the domain (picked domain, domainless login): the MFA session keeps it
    assert FakeModuleMfa.instances[-1].auth_settings == {"auth_settings_for_domain": "example.com"}


def test_mfa_verify_wrong_code(monkeypatch):
    interface, _ = _mfa_interface(monkeypatch)
    FakeModuleMfa.verify_login_exception = RequestException("wrong", err.ERROR_MFA_CODE_INVALID)

    result, status_code = interface.mfa_verify(FakeMfaSession(), "000000")

    assert status_code == 400
    assert result["error_code"] == err.ERROR_MFA_CODE_INVALID.c


def test_plain_login_mfa_uses_the_picked_domain(monkeypatch):
    """The MFA settings come from the domain picked on the login page, as the password check"""
    interface, fake_auth = _mfa_interface(monkeypatch)
    FakeModuleMfa.start_login_result = {"mfa_required": True, "provider": "totp", "mfa_token": "mfa-token"}

    interface.plain_login({"username": "testuser", "password": "secret123", "domain": "example.com"})

    assert fake_auth.auth_settings_login_domain == "example.com"


# ========== Onboarding of a resource ==========

def _resource_onboarding(monkeypatch, found):
    """A resource logs in for the first time; found: what its user sources return for its uid."""
    from unittest.mock import MagicMock  # pylint: disable=import-outside-toplevel
    user_sources = MagicMock()
    user_sources.find_resources_by_uid.return_value = found
    monkeypatch.setattr("app.interface.auth.InterfaceAuthUser.ModuleUserSource.init_from_domain_settings",
                        lambda _settings: user_sources)
    interface = object.__new__(InterfaceAuthUser)
    interface._module_calendar = MagicMock()
    interface._module_calendar.ensure_resource_calendar.return_value = (FakeCalendarObject("room-cal"), True)
    interface._module_calendar.create_personal_calendar.return_value = FakeCalendarObject("plain-cal")
    resource = FakeUser("room1@example.com", "secret")
    resource.uid = "room1"
    calendar = interface._onboard_resource_calendar(resource, USER_DOMAIN_SETTINGS, "Europe/Paris")
    return interface, user_sources, calendar


def test_resource_logging_in_gets_its_resource_calendar(monkeypatch):
    """Created as on a first booking: flagged and shared with its default ACL, so it can still be booked."""
    from app.module.auth.model.UserSourceResource import UserSourceResource  # pylint: disable=import-outside-toplevel
    found = UserSourceResource(uid="room1", email="room1@example.com", cn="Room 1", source_id="ldap",
                               max_bookings=2, default_acl="view-date-time")
    interface, user_sources, calendar = _resource_onboarding(monkeypatch, {"room1": found})

    assert calendar.key == "room-cal"
    assert user_sources.find_resources_by_uid.call_args.kwargs["apply_visibility"] is False
    resource = interface._module_calendar.ensure_resource_calendar.call_args.args[0]
    assert (resource.uid, resource.default_acl, resource.max_bookings) == ("room1", "view-date-time", 2)
    interface._module_calendar.create_personal_calendar.assert_not_called()


def test_resource_not_found_at_login_gets_a_flagged_calendar(monkeypatch):
    interface, _, calendar = _resource_onboarding(monkeypatch, {})
    assert calendar.key == "plain-cal"
    interface._module_calendar.create_personal_calendar.assert_called_once_with(
        "room1", tz="Europe/Paris", is_resource=True)
