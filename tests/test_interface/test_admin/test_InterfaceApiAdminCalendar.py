"""Unit tests for InterfaceApiAdminCalendar - resources, history and bookings of any calendar, ACL of any calendar."""
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from app.config.settings.DomainSettings import UserSourceSettingsObj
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
_US = UserSourceSettingsObj({"US_UID": "ldap", "US_TYPE": "ldap", "US_FIELD_UID": "uid", "US_FIELD_CN": "cn", "US_MAIL": ["mail"]})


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
    inter.module.admin_resource_calendar_keys.return_value = {"room1": "room-cal"}

    response, status = inter.list_resources("acme.org")

    assert status == 200
    assert response["data"]["resources"] == [{"uid": "room1", "name": "Room 1", "email": "room1@acme.org",
                                              "us_uid": "ldap", "max_bookings": 1, "calendar_key": "room-cal"}]
    assert user_sources.list_all_resources.call_args.args[0].domain == "acme.org"
    inter.module.admin_resource_calendar_keys.assert_called_once_with(["room1"])  # one query for every resource


def test_list_events_flags_deleted_ones(monkeypatch):
    logger = MagicMock()
    monkeypatch.setattr(interface_module, "logger_api", logger)
    inter = _build_interface()
    inter.module.admin_list_events.return_value = [(_event(), True)]
    start, end = datetime(2026, 1, 1, tzinfo=_UTC), datetime(2026, 12, 31, tzinfo=_UTC)

    response, _ = inter.list_events("root", "room1", "room-cal", start, end, include_deleted=True)

    assert [(e["uid"], e["is_deleted"]) for e in response["data"]["events"]] == [("evt", True)]
    inter.module.admin_list_events.assert_called_once_with("room1", "room-cal", start, end, True)
    # Private events included: the read is logged with who read whose calendar
    assert logger.info.call_args.args[1:4] == ("root", "room-cal", "room1")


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
    monkeypatch.setattr(interface_module, "init_get_domain_settings",
                        lambda domain, _default: {"CALENDAR_CONTACT_SETTINGS": {}, "MAIL_SETTINGS": {}})
    monkeypatch.setattr(interface_module, "ModuleUserProfile", MagicMock())
    mail_outgoing = MagicMock()
    monkeypatch.setattr(interface_module, "ModuleMailOutgoing", lambda *_args: mail_outgoing)
    sender = MagicMock()
    monkeypatch.setattr(interface_module, "ImipSender", sender)
    messages = [MagicMock()]
    inter.module.build_imip_requests.return_value = messages

    response, status = inter.remove_resource_from_event("acme.org", "room1", "key-evt")

    assert status == 200
    assert response["data"]["notified"] is True
    assert inter.module.admin_remove_resource.call_args.args[0].email == "room1@acme.org"
    # The REQUEST is read again in the calendar of the organizer, and sent from its account
    calendar_user, event_key, _ = inter.module.build_imip_requests.call_args.args
    assert (calendar_user.owner.uid, event_key) == ("alice", "key-evt")
    sender.send_all.assert_called_once_with(mail_outgoing, messages)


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


def test_acl_is_managed_as_the_owner(monkeypatch, user_sources):
    inter = _build_interface()
    user_sources.find_user_for_admin.return_value = ({"uid": ["room1"], "mail": ["Room1@acme.org"]}, _US)
    as_owner = MagicMock()
    as_owner.return_value.put_calendar_share.return_value = ({"data": []}, 200)
    monkeypatch.setattr(interface_module, "InterfaceApiCalendarCalendar", as_owner)
    monkeypatch.setattr(interface_module, "init_get_domain_settings", lambda domain, _default: {"domain": domain})
    body = [{"user_class": "anyone", "rights": {}}]

    assert inter.put_acl("room1", "acme.org", "room-cal", body) == ({"data": []}, 200)

    settings, owner = as_owner.call_args.args[1:]
    assert (settings, owner.uid, owner.domain) == ({"domain": "acme.org"}, "room1", "acme.org")
    assert (owner.mail, owner.source_id) == ("Room1@acme.org", "ldap")  # from the directory, not the uid
    as_owner.return_value.put_calendar_share.assert_called_once_with("room-cal", body)


@pytest.mark.parametrize("call", ["get_acl", "put_acl", "patch_acl"])
def test_acl_of_an_owner_unknown_in_the_domain_is_refused(monkeypatch, user_sources, call):
    """The domain of the query string must know the owner: another domain's settings never apply."""
    inter = _build_interface()
    user_sources.find_user_for_admin.return_value = None
    as_owner = MagicMock()
    monkeypatch.setattr(interface_module, "InterfaceApiCalendarCalendar", as_owner)
    args = ("bob", "other.org", "cal") + (() if call == "get_acl" else ([],))
    response, status = getattr(inter, call)(*args)
    assert (response["error_code"], status) == (err.ERROR_CALENDAR_NOT_FOUND.c, 404)
    as_owner.assert_not_called()
