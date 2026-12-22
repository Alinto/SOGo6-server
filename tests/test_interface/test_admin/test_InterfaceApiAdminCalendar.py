"""Unit tests for InterfaceApiAdminCalendar - resources, history and bookings of any calendar, ACL of any calendar."""
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from app.interface.admin import InterfaceApiAdminCalendar as interface_module
from app.interface.admin.InterfaceApiAdminCalendar import InterfaceApiAdminCalendar
from app.module.auth.model.UserSourceResource import UserSourceResource
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.module.calendar.serializer.CalCalendarsSerializerList import CalCalendarsSerializerList
from app.module.calendar.serializer.CalEventSerializerDict import CalEventSerializerDict
from app.utils import errors as err
from app.utils.exceptions import RequestException

_UTC = timezone.utc
_ROOM = UserSourceResource(uid="room1", email="room1@acme.org", cn="Room 1", source_id="ldap", max_bookings=1)


def _event(**kwargs):
    return CalEvent(uid="evt", key="key-evt", title="Meeting", date_start=datetime(2026, 6, 1, 9, tzinfo=_UTC),
                    date_end=datetime(2026, 6, 1, 10, tzinfo=_UTC), **kwargs)


@pytest.fixture(name="user_sources")
def fixture_user_sources(monkeypatch):
    """The user sources of every domain, and the domain settings loader."""
    user_sources = MagicMock()
    monkeypatch.setattr(interface_module.ModuleUserSource, "init_from_domain_settings", lambda _settings: user_sources)
    monkeypatch.setattr(interface_module, "init_get_domain_settings", lambda domain, _default: {"domain": domain})
    return user_sources


def _build_interface():
    inter = object.__new__(InterfaceApiAdminCalendar)
    inter.process_setting = MagicMock()
    inter._default_domain_settings = {}
    inter.module = MagicMock()
    inter._event_serializer = CalEventSerializerDict()
    inter._calendars_serializer = CalCalendarsSerializerList()
    return inter


def test_list_resources_with_their_calendar(user_sources):
    inter = _build_interface()
    user_sources.list_all_resources.return_value = [_ROOM]
    inter.module.admin_list_calendars.return_value = [
        CalCalendar(key="room-cal", user_uid="room1", name="Room 1", source_type=CalendarSourceType.LOCAL)]

    response, status = inter.list_resources("acme.org")

    assert status == 200
    assert response["data"]["resources"] == [{"uid": "room1", "name": "Room 1", "email": "room1@acme.org",
                                              "us_uid": "ldap", "max_bookings": 1, "calendar_key": "room-cal"}]
    assert user_sources.list_all_resources.call_args.args[0].domain == "acme.org"


def test_list_events_flags_deleted_ones():
    inter = _build_interface()
    inter.module.admin_list_events.return_value = [(_event(), True)]
    start, end = datetime(2026, 1, 1, tzinfo=_UTC), datetime(2026, 12, 31, tzinfo=_UTC)

    response, _ = inter.list_events("room1", "room-cal", start, end, include_deleted=True)

    assert [(e["uid"], e["is_deleted"]) for e in response["data"]["events"]] == [("evt", True)]
    inter.module.admin_list_events.assert_called_once_with("room1", "room-cal", start, end, True)


def test_unknown_resource(user_sources):
    inter = _build_interface()
    user_sources.find_resources_by_uid.return_value = {}
    response, status = inter.remove_resource_from_event("acme.org", "room9", "key-evt")
    assert (response["error_code"], status) == ("S000649", 404)
    inter.module.admin_remove_resource.assert_not_called()


def test_remove_resource_notifies_attendees_from_a_local_organizer(user_sources, monkeypatch):
    inter = _build_interface()
    user_sources.find_resources_by_uid.return_value = {"room1": _ROOM}
    event = _event(organizer=CalOrganizer(email="alice@acme.org"), attendees=[CalAttendee(email="bob@acme.org")])
    inter.module.admin_remove_resource.return_value = (event, "alice")
    as_organizer = MagicMock()
    monkeypatch.setattr(interface_module, "InterfaceApiCalendarCalendar", as_organizer)
    monkeypatch.setattr(interface_module, "ModuleUserProfile", MagicMock())

    response, status = inter.remove_resource_from_event("acme.org", "room1", "key-evt")

    assert status == 200
    assert response["data"]["notified"] is True
    assert inter.module.admin_remove_resource.call_args.args[0].email == "room1@acme.org"
    assert as_organizer.call_args.args[2].uid == "alice"
    sent = as_organizer.return_value._send_imip.call_args.args[0]
    assert sent.to_emails == ["bob@acme.org"]


def test_remove_resource_with_an_external_organizer_notifies_nobody(user_sources, monkeypatch):
    inter = _build_interface()
    user_sources.find_resources_by_uid.return_value = {"room1": _ROOM}
    inter.module.admin_remove_resource.return_value = (_event(), None)
    as_organizer = MagicMock()
    monkeypatch.setattr(interface_module, "InterfaceApiCalendarCalendar", as_organizer)

    response, _ = inter.remove_resource_from_event("acme.org", "room1", "key-evt")

    assert response["data"]["notified"] is False
    as_organizer.assert_not_called()


def test_delete_event_and_clean_errors_are_returned():
    inter = _build_interface()
    inter.module.admin_delete_event.side_effect = RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
    inter.module.admin_clean.return_value = 4
    assert inter.delete_event("bob", "cal", "key")[1] == 404
    assert inter.clean("bob", None)[0]["data"] == {"purged": 4}


def test_acl_is_managed_as_the_owner(monkeypatch):
    inter = _build_interface()
    as_owner = MagicMock()
    as_owner.return_value.put_calendar_share.return_value = ({"data": []}, 200)
    monkeypatch.setattr(interface_module, "InterfaceApiCalendarCalendar", as_owner)
    monkeypatch.setattr(interface_module, "init_get_domain_settings", lambda domain, _default: {"domain": domain})
    body = [{"user_class": "anyone", "rights": {}}]

    assert inter.put_acl("room1", "acme.org", "room-cal", body) == ({"data": []}, 200)

    settings, owner = as_owner.call_args.args[1:]
    assert (settings, owner.uid, owner.domain) == ({"domain": "acme.org"}, "room1", "acme.org")
    as_owner.return_value.put_calendar_share.assert_called_once_with("room-cal", body)
