"""Unit tests for InterfaceApiCalendarCalendar - calendar CRUD timezone defaulting and public subscription."""
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

from app.api.v1.calendar.schemas.calendar import CalendarCreateSchema
from app.auth.User import User
from app.interface.calendar.InterfaceApiCalendarCalendar import InterfaceApiCalendarCalendar
from app.interface.calendar.InterfaceApiCalendarEvent import InterfaceApiCalendarEvent
from app.interface.calendar.InterfaceApiCalendarExportImport import InterfaceApiCalendarExportImport
from app.interface.calendar.InterfaceApiCalendarFreeBusy import InterfaceApiCalendarFreeBusy
from app.module.calendar.CalendarConst import MAX_FREEBUSY_ATTENDEES
from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.module.calendar.model.enums.EventVisibility import EventVisibility
from app.module.calendar.serializer.CalCalendarDeserializerDict import CalCalendarDeserializerDict
from app.module.calendar.serializer.CalCalendarSerializerDict import CalCalendarSerializerDict
from app.module.calendar.serializer.CalCalendarsSerializerList import CalCalendarsSerializerList
from app.utils import errors as err
from app.utils.exceptions import RequestException


class _Interfaces(
    InterfaceApiCalendarCalendar, InterfaceApiCalendarEvent,
    InterfaceApiCalendarExportImport, InterfaceApiCalendarFreeBusy,
):
    """The calendar interfaces of the REST API these tests exercise, as one."""


def _build_interface(user_tz="Europe/Paris", subs=None):
    inter = object.__new__(_Interfaces)
    inter.user = User(uid="alice@example.com")
    inter.user.mail = "alice@example.com"
    inter.user.profile.folders = {"CALENDAR": {"OWNER": {}, "SUBS": dict(subs or {})}}
    inter.module = MagicMock()
    # Return the calendar passed in so we can assert on what was built.
    inter.module.create_calendar.side_effect = lambda user, cal: cal
    # Pure helpers keep their real behaviour; get_displayed_calendar goes through the mocked get_calendar.
    inter.module.with_personal_settings.side_effect = ModuleCalendar.with_personal_settings
    inter.module.split_personal_update.side_effect = ModuleCalendar.split_personal_update
    inter.module.get_displayed_calendar.side_effect = lambda user, key: ModuleCalendar.with_personal_settings(
        user, inter.module.get_calendar(user, key).calendar)
    inter._calendar_deserializer = CalCalendarDeserializerDict()
    inter._calendar_serializer = CalCalendarSerializerDict()
    inter._calendars_serializer = CalCalendarsSerializerList()
    inter._process_setting = MagicMock(SOGO_P_PUBLIC_BASE_URL="")
    inter._user_module = MagicMock()
    inter._user_module.get_partial_user_preferences.return_value = {"USER_GENERAL": {"SOGO_U_TIMEZONE": user_tz}}
    inter.settings = MagicMock(SOGO_D_CALENDAR_PUBLIC_LINK_ENABLED=True)
    return inter


def _created_calendar(inter) -> CalCalendar:
    return inter.module.create_calendar.call_args.args[1]


def test_create_calendar_defaults_to_user_timezone():
    inter = _build_interface(user_tz="Europe/Paris")
    inter.create_calendar({"name": "Work"})
    assert _created_calendar(inter).timezone == "Europe/Paris"


def test_create_calendar_loaded_without_timezone_takes_user_timezone():
    # The body as the API schema loads a request without timezone
    inter = _build_interface(user_tz="Europe/Paris")
    inter.create_calendar(CalendarCreateSchema().load({"name": "Work"}))
    assert _created_calendar(inter).timezone == "Europe/Paris"


def test_create_calendar_keeps_explicit_timezone():
    inter = _build_interface(user_tz="Europe/Paris")
    inter.create_calendar({"name": "Work", "timezone": "America/New_York"})
    assert _created_calendar(inter).timezone == "America/New_York"


def test_create_calendar_empty_timezone_falls_back_to_user():
    inter = _build_interface(user_tz="Asia/Tokyo")
    inter.create_calendar({"name": "Work", "timezone": ""})
    assert _created_calendar(inter).timezone == "Asia/Tokyo"


# ========== new-event preferences ==========

def test_create_calendar_wires_preferences_and_converts_default_type():
    inter = _build_interface()
    inter.create_calendar({"name": "Work", "default_type": "private",
                           "default_event_duration_min": 45, "include_in_freebusy": False})
    cal = _created_calendar(inter)
    assert cal.default_type == EventVisibility.PRIVATE
    assert cal.default_event_duration_min == 45
    assert cal.include_in_freebusy is False


def test_create_calendar_default_type_absent_stays_none():
    inter = _build_interface()
    inter.create_calendar({"name": "Work"})
    assert _created_calendar(inter).default_type is None


def test_update_calendar_converts_default_type_to_enum():
    inter = _build_interface()
    inter.module.get_calendar.return_value.calendar = CalCalendar(key="k", user_uid="alice@example.com", name="C")
    inter.module.update_calendar.side_effect = lambda user, key, cal: cal
    inter.update_calendar("k", {"default_type": "confidential"})
    merged = inter.module.update_calendar.call_args.args[2]
    assert merged.default_type == EventVisibility.CONFIDENTIAL


def test_update_calendar_default_type_null_clears():
    inter = _build_interface()
    inter.module.get_calendar.return_value.calendar = CalCalendar(
        key="k", user_uid="alice@example.com", name="C", default_type=EventVisibility.PRIVATE)
    inter.module.update_calendar.side_effect = lambda user, key, cal: cal
    inter.update_calendar("k", {"default_type": None})
    merged = inter.module.update_calendar.call_args.args[2]
    assert merged.default_type is None


# ========== personal name and color of a shared calendar ==========

def _shared_calendar(inter, name="Owner name", stored_subs_entry=None):
    calendar = CalCalendar(key="k", user_uid="bob@example.com", name=name, color="#000000")
    inter.module.get_calendar.return_value.calendar = calendar
    inter.module.update_calendar.side_effect = lambda user, key, cal: cal
    inter._user_module.update_folder_personal_settings.return_value = {
        "CALENDAR": {"SUBS": {"k": stored_subs_entry or {"display": True, "name": "Mine"}}},
    }
    return calendar


def test_get_calendar_shared_returns_personal_name():
    inter = _build_interface(subs={"k": {"display": True, "name": "Mine"}})
    _shared_calendar(inter)
    response, _ = inter.get_calendar("k")
    assert response["data"]["name"] == "Mine"


def test_get_calendar_shared_legacy_entry_keeps_owner_name():
    inter = _build_interface(subs={"k": True})
    _shared_calendar(inter)
    response, _ = inter.get_calendar("k")
    assert response["data"]["name"] == "Owner name"


def test_update_calendar_shared_name_only_writes_folders_not_calendar():
    inter = _build_interface(subs={"k": {"display": True, "name": "Owner name"}})
    _shared_calendar(inter)
    response, _ = inter.update_calendar("k", {"name": "Mine"})
    assert response["error_code"] == "S000000"
    assert response["data"]["name"] == "Mine"
    inter._user_module.update_folder_personal_settings.assert_called_once_with(
        "alice@example.com", "CALENDAR", "k", {"name": "Mine"}, owner_key="SUBS")
    inter.module.update_calendar.assert_not_called()


def test_update_calendar_shared_edit_form_is_personal_and_never_touches_calendar():
    # The UI edit form always sends name, color, description and timezone together, the last two as read: the owner's.
    inter = _build_interface(subs={"k": {"display": True, "name": "Owner name"}})
    calendar = _shared_calendar(inter, stored_subs_entry={"display": True, "name": "Mine", "color": "#FFFFFF"})
    response, _ = inter.update_calendar("k", {"name": "Mine", "color": "#FFFFFF", "description": None,
                                              "timezone": "UTC"})
    assert response["error_code"] == "S000000"
    assert (response["data"]["name"], response["data"]["color"]) == ("Mine", "#FFFFFF")
    inter._user_module.update_folder_personal_settings.assert_called_once_with(
        "alice@example.com", "CALENDAR", "k", {"name": "Mine", "color": "#FFFFFF"}, owner_key="SUBS")
    inter.module.update_calendar.assert_not_called()
    assert (calendar.name, calendar.color, calendar.description) == ("Owner name", "#000000", None)


def test_update_calendar_shared_owner_fields_only_is_a_no_op():
    inter = _build_interface(subs={"k": {"display": True, "name": "Owner name"}})
    _shared_calendar(inter)
    response, _ = inter.update_calendar("k", {"is_default": False})
    assert response["error_code"] == "S000000"
    inter.module.update_calendar.assert_not_called()
    inter._user_module.update_folder_personal_settings.assert_not_called()


@pytest.mark.parametrize("owner_fields", [{"description": "taken"}, {"is_default": True}, {"timezone": "Asia/Tokyo"}])
def test_update_calendar_shared_owner_field_changed_is_refused(owner_fields):
    """A field of the owner changed by the user it shares the calendar with is refused, never ignored: nothing is
    written, its own name and color included."""
    inter = _build_interface(subs={"k": {"display": True, "name": "Owner name"}})
    _shared_calendar(inter)
    response, _ = inter.update_calendar("k", {"name": "Mine", "color": "#FFFFFF", **owner_fields})
    assert response["error_code"] == err.ERROR_CALENDAR_ACCESS_DENIED.c
    inter.module.update_calendar.assert_not_called()
    inter._user_module.update_folder_personal_settings.assert_not_called()


def test_update_calendar_shared_not_subscribed_returns_folder_error():
    inter = _build_interface()
    _shared_calendar(inter)
    inter._user_module.update_folder_personal_settings.side_effect = RequestException(error=err.ERROR_FOLDER_KEY_NOT_FOUND)
    response, _ = inter.update_calendar("k", {"name": "Mine"})
    assert response["error_code"] == err.ERROR_FOLDER_KEY_NOT_FOUND.c
    inter.module.update_calendar.assert_not_called()


def test_update_calendar_owner_renames_calendar_row():
    inter = _build_interface()
    inter.module.get_calendar.return_value.calendar = CalCalendar(key="k", user_uid="alice@example.com", name="Old")
    inter.module.update_calendar.side_effect = lambda user, key, cal: cal
    inter.update_calendar("k", {"name": "New"})
    assert inter.module.update_calendar.call_args.args[2].name == "New"
    inter._user_module.update_folder_personal_settings.assert_not_called()


def test_subscribed_calendar_keys_reads_display_of_dict_entries():
    inter = _build_interface(subs={"shown": {"display": True, "name": "A"}, "hidden": {"display": False, "name": "B"},
                                   "legacy": True})
    inter.user.folders["CALENDAR"]["OWNER"] = {"mine": True, "off": False}
    assert inter._subscribed_calendar_keys() == {"mine", "shown", "legacy"}


# ========== public subscription ==========

_FAKE_URL = "https://host/api/user/v1/public/calendars/tok123"


@patch("app.utils.api.external_url.url_for", return_value=_FAKE_URL)
def test_enable_subscription_returns_token_and_url(_url_for):
    inter = _build_interface()
    inter.module.enable_subscription.return_value = "tok123"
    response, _ = inter.enable_subscription("cal-key")
    assert response["error_code"] == "S000000"
    assert response["data"]["share_token"] == "tok123"
    assert response["data"]["public_url"] == _FAKE_URL


def test_enable_subscription_translates_error():
    inter = _build_interface()
    inter.module.enable_subscription.side_effect = RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
    response, _ = inter.enable_subscription("cal-key")
    assert response["error_code"] == err.ERROR_CALENDAR_NOT_FOUND.c
    assert response["data"] is None


def test_enable_subscription_translates_public_link_disabled():
    inter = _build_interface()
    inter.module.enable_subscription.side_effect = RequestException(error=err.ERROR_CALENDAR_PUBLIC_LINK_DISABLED)
    response, _ = inter.enable_subscription("cal-key")
    assert response["error_code"] == err.ERROR_CALENDAR_PUBLIC_LINK_DISABLED.c


@patch("app.utils.api.external_url.url_for", return_value=_FAKE_URL)
def test_disable_subscription_returns_calendar_without_url(_url_for):
    inter = _build_interface()
    cal = CalCalendar(key="cal-key", user_uid="alice@example.com", name="Cal", share_token=None)
    source = MagicMock()
    source.calendar = cal
    inter.module.get_calendar.return_value = source
    response, _ = inter.disable_subscription("cal-key")
    assert response["error_code"] == "S000000"
    assert response["data"]["public_url"] is None


def test_export_public_calendar_returns_text_calendar():
    inter = _build_interface()
    inter.module.get_calendar_by_share_token.return_value = MagicMock(user_uid="owner@example.com")
    inter._calendar_settings_by_uid = MagicMock(return_value=MagicMock())
    inter.module.export_by_share_token.return_value = "BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n"
    body, status, headers = inter.export_public_calendar("tok123")
    assert status == 200
    assert body.startswith("BEGIN:VCALENDAR")
    assert headers["Content-Type"] == "text/calendar; charset=utf-8"
    # The domain settings handed to the export are the calendar OWNER's ones.
    inter._calendar_settings_by_uid.assert_called_once_with("owner@example.com")


def test_export_public_calendar_unknown_token_returns_error_envelope():
    inter = _build_interface()
    inter.module.get_calendar_by_share_token.side_effect = RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
    response, _ = inter.export_public_calendar("bad")
    assert response["error_code"] == err.ERROR_CALENDAR_NOT_FOUND.c
    assert response["data"] is None


@patch("app.utils.api.external_url.url_for", return_value=_FAKE_URL)
def test_get_calendar_includes_public_url_when_active(_url_for):
    inter = _build_interface()
    cal = CalCalendar(key="cal-key", user_uid="alice@example.com", name="Cal", share_token="tok123")
    source = MagicMock()
    source.calendar = cal
    inter.module.get_calendar.return_value = source
    response, _ = inter.get_calendar("cal-key")
    assert response["data"]["public_url"] == _FAKE_URL


def test_get_calendar_public_url_none_when_inactive():
    inter = _build_interface()
    cal = CalCalendar(key="cal-key", user_uid="alice@example.com", name="Cal", share_token=None)
    source = MagicMock()
    source.calendar = cal
    inter.module.get_calendar.return_value = source
    response, _ = inter.get_calendar("cal-key")
    assert response["data"]["public_url"] is None


@patch("app.utils.api.external_url.url_for", return_value="/api/user/v1/public/calendars/tok123")
def test_public_url_prefers_configured_base_url(_url_for):
    inter = _build_interface()
    inter._process_setting = MagicMock(SOGO_P_PUBLIC_BASE_URL="https://cal.example.com/")
    cal = CalCalendar(key="cal-key", user_uid="alice@example.com", name="Cal", share_token="tok123")
    source = MagicMock()
    source.calendar = cal
    inter.module.get_calendar.return_value = source
    response, _ = inter.get_calendar("cal-key")
    assert response["data"]["public_url"] == "https://cal.example.com/api/user/v1/public/calendars/tok123"


# ========== Tests for get_freebusy ==========

FB_BODY = {
    "target_uids": ["bob"],
    "start": datetime(2038, 3, 1, tzinfo=timezone.utc),
    "end": datetime(2038, 3, 2, tzinfo=timezone.utc),
}


def _freebusy_interface(found=True):
    inter = _build_interface()
    inter.module.get_freebusy.return_value = []
    inter._freebusy_serializer = MagicMock()
    inter._user_source_module = MagicMock()

    def _find(user, target):
        if found:
            target.source_id = "directory"
            target.mail = "Bob@Example.org"
            target.extra_mail = ["b.alias@example.org"]

    inter._user_source_module.get_contact_info_for_user.side_effect = _find
    return inter


def test_get_freebusy_passes_target_addresses():
    inter = _freebusy_interface()
    inter.get_freebusy(FB_BODY)
    assert inter.module.get_freebusy.call_args.kwargs["addresses"] == frozenset(
        {"bob@example.org", "b.alias@example.org"}
    )


def test_get_freebusy_unknown_target_no_address():
    inter = _freebusy_interface(found=False)
    inter.get_freebusy(FB_BODY)
    assert inter.module.get_freebusy.call_args.kwargs["addresses"] == frozenset()


def test_get_freebusy_too_many_targets():
    inter = _freebusy_interface()
    targets = [f"user{index}" for index in range(MAX_FREEBUSY_ATTENDEES + 1)]
    response, status = inter.get_freebusy({**FB_BODY, "target_uids": targets})
    assert response["error_code"] == err.ERROR_CALENDAR_FREEBUSY_TOO_MANY_ATTENDEES.c
    assert status == 400
    inter.module.get_freebusy.assert_not_called()


def test_get_freebusy_too_many_cases_of_one_target():
    inter = _freebusy_interface()
    targets = ["bob"] + ["Bob"] * MAX_FREEBUSY_ATTENDEES
    response, status = inter.get_freebusy({**FB_BODY, "target_uids": targets})
    assert response["error_code"] == err.ERROR_CALENDAR_FREEBUSY_TOO_MANY_ATTENDEES.c
    inter.module.get_freebusy.assert_not_called()


def test_get_freebusy_self_addresses():
    inter = _freebusy_interface()
    inter.get_freebusy({**FB_BODY, "target_uids": ["alice@example.com"]})
    assert inter.module.get_freebusy.call_args.kwargs["addresses"] == frozenset({"alice@example.com"})
    inter._user_source_module.get_contact_info_for_user.assert_not_called()

