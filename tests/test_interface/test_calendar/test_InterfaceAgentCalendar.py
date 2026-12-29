"""Unit tests for InterfaceAgentCalendar - the user of a job."""

from unittest.mock import MagicMock, patch

from app.interface.calendar.InterfaceAgentCalendar import InterfaceAgentCalendar

_IFACE = "app.interface.calendar.InterfaceAgentCalendar"


def test_load_user_with_the_settings_of_its_domain():
    process, default, domain = MagicMock(), {"default": True}, {"domain": True}
    # autospec: a change of signature of the settings functions must fail here, not in the worker
    with (
        patch(f"{_IFACE}.init_get_request_settings", autospec=True, return_value=({}, default, {})),
        patch(f"{_IFACE}.init_get_user_domain_settings", autospec=True, return_value=domain) as user_domain,
        patch(f"{_IFACE}.ModuleUserProfile") as profile,
    ):
        user, _ = InterfaceAgentCalendar._load_user_with_settings(
            process, "alice@example.com", default_domain_settings=default
        )
    assert (user.uid, user.mail) == ("alice@example.com", "alice@example.com")
    user_domain.assert_called_once_with(user, default)
    profile.assert_called_once_with(process, domain)
    profile.return_value.get_user_profile.assert_called_once_with(user)
