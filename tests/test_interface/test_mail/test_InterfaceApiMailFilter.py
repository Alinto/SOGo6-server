# pylint: disable=invalid-sequence-index
from app.config.settings.DomainSettings import MailSettingsObj
from app.interface.mail.InterfaceApiMailFilter import InterfaceApiMailFilter
from app.utils.exceptions import RequestException
from app.utils import errors as err
from app.utils.constants import (
    FILTER_SECTION_FILTERS,
    FILTER_SECTION_VACATION,
    FILTER_SECTION_FORWARD,
    FILTER_SECTION_NOTIFICATION,
)


class InterfaceApiMailFilterWithInjectedConf(InterfaceApiMailFilter):
    """Subclass of InterfaceApiMailFilter that allows injecting modules directly for testing."""

    def __init__(self, filter_module, user_module=None, mail_settings=None, user_source_module=None):
        """Initialize with injected modules for testing.

        Does not call the parent __init__ to avoid requiring all the parameters it needs.
        The filter_module and user_module are set directly so tests can inject fake/mock modules.
        """
        self.filter_module = filter_module
        self.user_module = user_module
        self.mail_settings = MailSettingsObj(mail_settings)
        self.user = FakeUser()
        self._user_source_module = user_source_module


class FakeModuleFilter:
    """
    Fake ModuleFilter for testing InterfaceApiMailFilter.
    All methods mirror the ModuleFilter public API (get_section / set_section).
    """

    def __init__(self):
        # --- Memorisation des args pour vérification ---
        self.get_section_args = None
        self.set_section_args = None

        # --- Résultats configurables par test ---
        self.get_section_result = None
        self.set_section_result = {}

    def get_section(self, section_key):
        """Read one section from the stored filters column."""
        self.get_section_args = section_key
        return self.get_section_result

    def set_section(self, section_key, value):
        """Replace one section of the stored filters column and push to Sieve."""
        self.set_section_args = (section_key, value)
        return self.set_section_result


class FakeModuleUserProfile:
    """
    Fake ModuleUserProfile for testing InterfaceApiMailFilter._get_user_timezone.
    """

    def __init__(self, timezone="Europe/Paris"):
        self.timezone = timezone
        self.get_partial_user_preferences_args = None

    def get_partial_user_preferences(self, uid, subparent):
        """Return a minimal user preferences dict with a timezone entry."""
        self.get_partial_user_preferences_args = (uid, subparent)
        return {"USER_GENERAL": {"SOGO_U_TIMEZONE": self.timezone}}


class FakeUser:
    """Minimal fake user: uid for _get_user_timezone, cn for the vacation templates."""
    uid = "testuser"
    cn = "Test User"


def make_interface(fake_filter_module, fake_user_module=None, mail_settings=None, user_source_module=None):
    """Create an InterfaceApiMailFilterWithInjectedConf with the given fake modules."""
    return InterfaceApiMailFilterWithInjectedConf(fake_filter_module, fake_user_module, mail_settings, user_source_module)


VACATION_TEMPLATES = {
    "SOGO_D_VACATION_TEMPLATE_SUBJECT": "Out of office: %{username}",
    "SOGO_D_VACATION_TEMPLATE_TEXT": "Hello,\n%{username} is away.\n-- ACME",
}


# ========== Tests for set_filters ==========

def test_set_filters_success():
    """Test setting the filters list successfully."""
    fake_module = FakeModuleFilter()
    filters = [{"enabled": 1, "name": "Rule1", "actions": [], "conditions": []}]
    fake_module.set_section_result = {FILTER_SECTION_FILTERS: filters}
    interface = make_interface(fake_module)

    result, status_code = interface.set_filters(filters)

    assert status_code == 200
    assert result["data"] == {FILTER_SECTION_FILTERS: filters}
    assert fake_module.set_section_args == (FILTER_SECTION_FILTERS, filters)


def test_set_filters_module_exception():
    """Test error handling when set_filters raises a RequestException (profile not found)."""
    fake_module = FakeModuleFilter()
    fake_module.set_section = lambda *args: (_ for _ in ()).throw(
        RequestException("Profile not found", err.ERROR_USER_PROFILE_NOT_FOUND)
    )
    interface = make_interface(fake_module)

    result, status_code = interface.set_filters([])

    assert result["error_code"] == "S000317"
    assert status_code == 404


def test_set_filters_sieve_exception():
    """Test error handling when set_filters raises a Sieve-related RequestException."""
    fake_module = FakeModuleFilter()
    fake_module.set_section = lambda *args: (_ for _ in ()).throw(
        RequestException("Sieve connection failed", err.ERROR_SIEVE_CONNECTION_FAILED)
    )
    interface = make_interface(fake_module)

    result, status_code = interface.set_filters([])

    assert result["error_code"] == "S001501"
    assert status_code >= 500


# ========== Tests for set_vacation ==========

def test_set_vacation_success_with_timezone():
    """Test setting vacation when a timezone is already provided — user_module must not be called."""
    fake_module = FakeModuleFilter()
    vacation_input = {"enabled": 1, "text": "I am on vacation", "timezone": "Europe/London"}
    fake_module.set_section_result = {FILTER_SECTION_VACATION: vacation_input}
    fake_user_module = FakeModuleUserProfile(timezone="Europe/Paris")
    interface = make_interface(fake_module, fake_user_module)

    result, status_code = interface.set_vacation(vacation_input)

    assert status_code == 200
    assert result["data"] == {FILTER_SECTION_VACATION: vacation_input}
    # Timezone already set — user_module must NOT have been queried
    assert fake_user_module.get_partial_user_preferences_args is None
    # The value forwarded to set_section must preserve the original timezone
    assert fake_module.set_section_args[1]["timezone"] == "Europe/London"


def test_set_vacation_success_without_timezone_injects_user_tz():
    """Test that the user's timezone is injected when vacation carries no timezone."""
    fake_module = FakeModuleFilter()
    vacation_input = {"enabled": 1, "text": "I am on vacation"}
    fake_module.set_section_result = {FILTER_SECTION_VACATION: vacation_input}
    fake_user_module = FakeModuleUserProfile(timezone="America/New_York")
    interface = make_interface(fake_module, fake_user_module)
    interface.user = FakeUser()

    result, status_code = interface.set_vacation(vacation_input)

    assert status_code == 200
    # The timezone injected into set_section must be the one from user preferences
    assert fake_module.set_section_args[1]["timezone"] == "America/New_York"
    # The original dict is mutated by set_vacation to include the timezone
    assert vacation_input["timezone"] == "America/New_York"


def test_set_vacation_without_timezone_defaults_to_utc_when_user_module_fails():
    """Test that UTC is used as fallback when user_module raises an exception."""
    fake_module = FakeModuleFilter()
    vacation_input = {"enabled": 1, "text": "I am on vacation"}
    fake_module.set_section_result = {FILTER_SECTION_VACATION: vacation_input}
    fake_user_module = FakeModuleUserProfile()
    fake_user_module.get_partial_user_preferences = lambda *args: (_ for _ in ()).throw(
        Exception("DB error")
    )
    interface = make_interface(fake_module, fake_user_module)
    interface.user = FakeUser()

    result, status_code = interface.set_vacation(vacation_input)

    assert status_code == 200
    assert fake_module.set_section_args[1]["timezone"] == "UTC"


def test_set_vacation_module_exception():
    """Test error handling when set_vacation raises a RequestException (update failed)."""
    fake_module = FakeModuleFilter()
    fake_module.set_section = lambda *args: (_ for _ in ()).throw(
        RequestException("Update failed", err.ERROR_USER_PROFILE_UPDATE_FAILED)
    )
    interface = make_interface(fake_module)

    result, status_code = interface.set_vacation({"enabled": 1, "text": "Away", "timezone": "UTC"})

    assert result["error_code"] == "S000318"
    assert status_code >= 500


# ========== Tests for set_forward ==========

def test_set_forward_success():
    """Test setting forward settings successfully."""
    fake_module = FakeModuleFilter()
    forward_input = {"enabled": 1, "forwardAddress": "other@example.com"}
    fake_module.set_section_result = {FILTER_SECTION_FORWARD: forward_input}
    interface = make_interface(fake_module)

    result, status_code = interface.set_forward(forward_input)

    assert status_code == 200
    assert result["data"] == {FILTER_SECTION_FORWARD: forward_input}
    assert fake_module.set_section_args == (FILTER_SECTION_FORWARD, forward_input)


def test_set_forward_module_exception():
    """Test error handling when set_forward raises a RequestException (profile not found)."""
    fake_module = FakeModuleFilter()
    fake_module.set_section = lambda *args: (_ for _ in ()).throw(
        RequestException("Profile not found", err.ERROR_USER_PROFILE_NOT_FOUND)
    )
    interface = make_interface(fake_module)

    result, status_code = interface.set_forward({"enabled": 1, "forwardAddress": "x@x.com"})

    assert result["error_code"] == "S000317"
    assert status_code == 404


def test_set_forward_sieve_exception():
    """Test error handling when set_forward raises a Sieve push RequestException."""
    fake_module = FakeModuleFilter()
    fake_module.set_section = lambda *args: (_ for _ in ()).throw(
        RequestException("Sieve push failed", err.ERROR_SIEVE_PUSH_FAILED)
    )
    interface = make_interface(fake_module)

    result, status_code = interface.set_forward({"enabled": 1, "forwardAddress": "x@x.com"})

    assert result["error_code"] == "S001508"
    assert status_code >= 500


# ========== Tests for set_notification ==========

def test_set_notification_success():
    """Test setting notification settings successfully."""
    fake_module = FakeModuleFilter()
    notification_input = {"enabled": 1, "method": "mailto:admin@example.com"}
    fake_module.set_section_result = {FILTER_SECTION_NOTIFICATION: notification_input}
    interface = make_interface(fake_module)

    result, status_code = interface.set_notification(notification_input)

    assert status_code == 200
    assert result["data"] == {FILTER_SECTION_NOTIFICATION: notification_input}
    assert fake_module.set_section_args == (FILTER_SECTION_NOTIFICATION, notification_input)


def test_set_notification_module_exception():
    """Test error handling when set_notification raises a Sieve RequestException."""
    fake_module = FakeModuleFilter()
    fake_module.set_section = lambda *args: (_ for _ in ()).throw(
        RequestException("Sieve push failed", err.ERROR_SIEVE_PUSH_FAILED)
    )
    interface = make_interface(fake_module)

    result, status_code = interface.set_notification({"enabled": 1, "method": "mailto:x@x.com"})

    assert result["error_code"] == "S001508"
    assert status_code >= 500


# ========== Tests for get_filters ==========

def test_get_filters_success():
    """Test fetching the filters list successfully."""
    fake_module = FakeModuleFilter()
    filters_value = [{"enabled": 1, "name": "Rule1", "actions": [], "conditions": []}]
    fake_module.get_section_result = filters_value
    interface = make_interface(fake_module)

    result, status_code = interface.get_filters()

    assert status_code == 200
    assert result["data"] == {"filters": filters_value}
    assert fake_module.get_section_args == FILTER_SECTION_FILTERS


def test_get_filters_returns_none_when_not_set():
    """Test that get_filters wraps None correctly when no filters are stored."""
    fake_module = FakeModuleFilter()
    fake_module.get_section_result = None
    interface = make_interface(fake_module)

    result, status_code = interface.get_filters()

    assert status_code == 200
    assert result["data"] == {"filters": None}


def test_get_filters_module_exception():
    """Test error handling when get_filters raises a RequestException (profile not found)."""
    fake_module = FakeModuleFilter()
    fake_module.get_section = lambda *args: (_ for _ in ()).throw(
        RequestException("Profile not found", err.ERROR_USER_PROFILE_NOT_FOUND)
    )
    interface = make_interface(fake_module)

    result, status_code = interface.get_filters()

    assert result["error_code"] == "S000317"
    assert status_code == 404


# ========== Tests for get_vacation ==========

def test_get_vacation_success():
    """Test fetching vacation settings successfully."""
    fake_module = FakeModuleFilter()
    vacation_value = {"enabled": 1, "text": "I am on vacation", "timezone": "Europe/Paris"}
    fake_module.get_section_result = vacation_value
    interface = make_interface(fake_module)

    result, status_code = interface.get_vacation()

    assert status_code == 200
    assert result["data"] == {"vacation": vacation_value}
    assert fake_module.get_section_args == FILTER_SECTION_VACATION


def test_get_vacation_returns_none_when_not_set():
    """Test that get_vacation wraps None correctly when no vacation is configured."""
    fake_module = FakeModuleFilter()
    fake_module.get_section_result = None
    interface = make_interface(fake_module)

    result, status_code = interface.get_vacation()

    assert status_code == 200
    assert result["data"] == {"vacation": None}


def test_get_vacation_proposes_templates_when_never_set():
    """No vacation saved yet: the domain templates are proposed, with the user's name"""
    fake_module = FakeModuleFilter()
    interface = make_interface(fake_module, mail_settings=VACATION_TEMPLATES)

    result, status_code = interface.get_vacation()

    assert status_code == 200
    assert result["data"] == {"vacation": {"custom_subject": "Out of office: Test User",
                                           "auto_reply_text": "Hello,\nTest User is away.\n-- ACME"}}
    assert fake_module.set_section_args is None  # proposed only, never stored


def test_get_vacation_templates_fill_only_empty_fields():
    """The user's own text is kept; only the empty subject gets the template"""
    fake_module = FakeModuleFilter()
    fake_module.get_section_result = {"enabled": True, "custom_subject": "", "auto_reply_text": "My own text"}
    interface = make_interface(fake_module, mail_settings=VACATION_TEMPLATES)

    result, _ = interface.get_vacation()

    assert result["data"]["vacation"] == {"enabled": True, "custom_subject": "Out of office: Test User",
                                          "auto_reply_text": "My own text"}


def test_get_vacation_templates_use_uid_without_full_name():
    fake_module = FakeModuleFilter()
    interface = make_interface(fake_module, mail_settings={"SOGO_D_VACATION_TEMPLATE_TEXT": "%{username} is away"})
    interface.user.cn = ""

    result, _ = interface.get_vacation()

    assert result["data"]["vacation"] == {"auto_reply_text": "testuser is away"}


def test_get_vacation_module_exception():
    """Test error handling when get_vacation raises a RequestException (profile not found)."""
    fake_module = FakeModuleFilter()
    fake_module.get_section = lambda *args: (_ for _ in ()).throw(
        RequestException("Profile not found", err.ERROR_USER_PROFILE_NOT_FOUND)
    )
    interface = make_interface(fake_module)

    result, status_code = interface.get_vacation()

    assert result["error_code"] == "S000317"
    assert status_code == 404


# ========== Tests for get_forward ==========

def test_get_forward_success():
    """Test fetching forward settings successfully."""
    fake_module = FakeModuleFilter()
    forward_value = {"enabled": 1, "forwardAddress": "other@example.com"}
    fake_module.get_section_result = forward_value
    interface = make_interface(fake_module)

    result, status_code = interface.get_forward()

    assert status_code == 200
    assert result["data"] == {"forward": forward_value}
    assert fake_module.get_section_args == FILTER_SECTION_FORWARD


def test_get_forward_returns_none_when_not_set():
    """Test that get_forward wraps None correctly when no forward is configured."""
    fake_module = FakeModuleFilter()
    fake_module.get_section_result = None
    interface = make_interface(fake_module)

    result, status_code = interface.get_forward()

    assert status_code == 200
    assert result["data"] == {"forward": None}


def test_get_forward_module_exception():
    """Test error handling when get_forward raises a RequestException (profile not found)."""
    fake_module = FakeModuleFilter()
    fake_module.get_section = lambda *args: (_ for _ in ()).throw(
        RequestException("Profile not found", err.ERROR_USER_PROFILE_NOT_FOUND)
    )
    interface = make_interface(fake_module)

    result, status_code = interface.get_forward()

    assert result["error_code"] == "S000317"
    assert status_code == 404


# ========== Tests for get_notification ==========

def test_get_notification_success():
    """Test fetching notification settings successfully."""
    fake_module = FakeModuleFilter()
    notification_value = {"enabled": 1, "method": "mailto:admin@example.com"}
    fake_module.get_section_result = notification_value
    interface = make_interface(fake_module)

    result, status_code = interface.get_notification()

    assert status_code == 200
    assert result["data"] == {"notification": notification_value}
    assert fake_module.get_section_args == FILTER_SECTION_NOTIFICATION


def test_get_notification_returns_none_when_not_set():
    """Test that get_notification wraps None correctly when no notification is configured."""
    fake_module = FakeModuleFilter()
    fake_module.get_section_result = None
    interface = make_interface(fake_module)

    result, status_code = interface.get_notification()

    assert status_code == 200
    assert result["data"] == {"notification": None}


def test_get_notification_module_exception():
    """Test error handling when get_notification raises a RequestException (Sieve command failed)."""
    fake_module = FakeModuleFilter()
    fake_module.get_section = lambda *args: (_ for _ in ()).throw(
        RequestException("Sieve command failed", err.ERROR_SIEVE_COMMAND_FAILED)
    )
    interface = make_interface(fake_module)

    result, status_code = interface.get_notification()

    assert result["error_code"] == "S001504"
    assert status_code >= 500


# ========== Forward / notify address constraints (SOGO_D_*_SCOPE, _WHITELIST, _BLACKLIST) ==========

class FakeModuleUserSource:
    """Fake ModuleUserSource.is_email_known: visible users, and users only known without visibility rules."""

    def __init__(self, visible=(), hidden=()):
        self.visible = set(visible)
        self.hidden = set(hidden)
        self.calls = []

    def is_email_known(self, user_auth, email, visible_only):
        self.calls.append((email, visible_only))
        return email in self.visible or (not visible_only and email in self.hidden)


USERS = FakeModuleUserSource(visible={"bob@acme.org"}, hidden={"ceo@acme.org"})


def _forward(addresses):
    return {"forward_address": addresses, "enabled": True, "keep_copy": False, "always_send": False}


def _set_forward(settings, addresses, users=USERS):
    users.calls.clear()
    return make_interface(FakeModuleFilter(), mail_settings=settings, user_source_module=users).set_forward(_forward(addresses))


def test_forward_scope_all_without_blacklist_looks_nothing_up():
    result, status = _set_forward({}, ["anyone@gmail.com"])

    assert status == 200
    assert not USERS.calls


def test_forward_blacklist_refuses_domain_or_address_case_insensitively():
    settings = {"SOGO_D_FORWARD_BLACKLIST": ["Spam.example", "bad@gmail.com"]}

    result, status = _set_forward(settings, ["x@spam.EXAMPLE", "bad@gmail.com", "ok@gmail.com"])

    assert status == 403
    assert result["error_code"] == err.ERROR_MAIL_FILTER_ADDRESS_NOT_ALLOWED.c
    assert result["data"] == {"refused_addresses": ["x@spam.EXAMPLE", "bad@gmail.com"]}


def test_forward_scope_domain_needs_a_visible_user():
    result, status = _set_forward({"SOGO_D_FORWARD_SCOPE": "domain"}, ["bob@acme.org", "ceo@acme.org", "x@gmail.com"])

    assert status == 403
    assert result["data"] == {"refused_addresses": ["ceo@acme.org", "x@gmail.com"]}
    assert ("ceo@acme.org", True) in USERS.calls


def test_forward_scope_user_sources_ignores_visibility():
    result, status = _set_forward({"SOGO_D_FORWARD_SCOPE": "user_sources"}, ["bob@acme.org", "ceo@acme.org"])

    assert status == 200
    assert ("ceo@acme.org", False) in USERS.calls


def test_forward_whitelist_allows_outside_the_scope_but_blacklist_wins():
    settings = {"SOGO_D_FORWARD_SCOPE": "domain", "SOGO_D_FORWARD_WHITELIST": ["partner.org", "spam.example"],
                "SOGO_D_FORWARD_BLACKLIST": ["spam.example"]}

    result, status = _set_forward(settings, ["a@partner.org", "b@spam.example"])

    assert status == 403
    assert result["data"] == {"refused_addresses": ["b@spam.example"]}
    assert not USERS.calls


def test_notification_uses_the_notify_settings():
    interface = make_interface(FakeModuleFilter(), mail_settings={"SOGO_D_NOTIFY_SCOPE": "domain",
                                                                  "SOGO_D_FORWARD_SCOPE": "all"},
                               user_source_module=USERS)

    result, status = interface.set_notification({"enabled": True, "notify_addresses": ["x@gmail.com"]})

    assert status == 403
    assert result["data"] == {"refused_addresses": ["x@gmail.com"]}


def test_filters_redirect_and_notify_actions_are_checked():
    fake_module = FakeModuleFilter()
    interface = make_interface(fake_module, mail_settings={"SOGO_D_FORWARD_SCOPE": "domain",
                                                           "SOGO_D_NOTIFY_SCOPE": "domain"},
                               user_source_module=USERS)
    filters = [{"name": "f", "enabled": True, "rules": {}, "actions": [
        {"method": "redirect", "arguments": {"addresses": ["bob@acme.org", "x@gmail.com"]}},
        {"method": "notify", "arguments": {"method": "mailto:y@gmail.com,bob@acme.org?subject=hi"}},
        {"method": "fileinto", "arguments": {"folders": ["INBOX"]}},
    ]}]

    result, status = interface.set_filters(filters)

    assert status == 403
    assert result["data"] == {"refused_addresses": ["x@gmail.com", "y@gmail.com"]}
    assert fake_module.set_section_args is None
