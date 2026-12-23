"""Unit tests for resource booking in ModuleCalendar: resource calendar creation, access and auto-accept."""
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from app.factory.share.RepositoryAcl import AclEntry
from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.module.calendar.booking.ResourceBookingException import ResourceBookingException
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalResource import CalResource
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.CalUserType import CalUserType
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.exceptions import RequestException

_UTC = timezone.utc
_ROOM = "room1@example.org"
_VIEW_DATETIME = {"public": "view-date-time", "confidential": "view-date-time", "private": "view-date-time",
                  "can_create_objects": False, "can_erase_objects": False}
_NONE = {"public": "none", "confidential": "none", "private": "none",
         "can_create_objects": False, "can_erase_objects": False}


def _event(uid="new", attendees=None):
    return CalEvent(uid=uid, title="Meeting", date_start=datetime(2026, 6, 1, 9, tzinfo=_UTC),
                    date_end=datetime(2026, 6, 1, 10, tzinfo=_UTC), attendees=attendees or [])


def _room(max_bookings=1, default_acl="view-date-time"):
    return CalResource(uid="room1", email=_ROOM, name="Room 1", max_bookings=max_bookings, default_acl=default_acl)


def _entry(to_user, rights):
    return AclEntry(resource_type="calendar", key="room-cal", owner="room1", to_user=to_user, rights=rights)


def _build_module(bookings=None, entries=None, has_calendar=True):
    """Module whose resource calendar holds bookings; entries are the ACL entries by to_user."""
    module = object.__new__(ModuleCalendar)
    calendar = CalCalendar(key="room-cal", user_uid="room1", name="Room 1", source_type=CalendarSourceType.LOCAL)
    source = MagicMock()
    source.calendar = calendar
    source.get_all_events.return_value = list(bookings or [])
    source.save_calendar.side_effect = lambda cal: cal
    module._sources = MagicMock()
    module._sources.get_default.return_value = source if has_calendar else None
    module._sources.get.return_value = source
    acl = dict(entries if entries is not None else {cs.ANYONE_TO_USER: _entry(cs.ANYONE_TO_USER, _VIEW_DATETIME)})
    module._share = MagicMock()
    module._share.get_entry.side_effect = lambda to_user, key: acl.get(to_user)
    return module


# ---------- Resource calendar ----------

def test_existing_resource_calendar_is_kept_as_is():
    module = _build_module()
    calendar, created = module.ensure_resource_calendar(_room())
    assert (calendar.key, created) == ("room-cal", False)
    module._share.add_permissions.assert_not_called()


def test_resource_calendar_is_created_with_the_default_share():
    module = _build_module(has_calendar=False)
    calendar, created = module.ensure_resource_calendar(_room(default_acl="view-all"))
    assert created is True
    assert (calendar.user_uid, calendar.name, calendar.is_default) == ("room1", "Room 1", True)
    module._share.add_permissions.assert_called_once_with(cs.ANYONE_TO_USER, calendar.key, "room1", {
        "public": "view-all", "confidential": "view-all", "private": "view-all",
        "can_create_objects": False, "can_erase_objects": False,
    })


def test_resource_calendar_without_default_share():
    module = _build_module(has_calendar=False)
    _, created = module.ensure_resource_calendar(_room(default_acl="none"))
    assert created is True
    module._share.add_permissions.assert_not_called()


# ---------- Booking ----------

def test_free_resource_is_accepted():
    event = _event(attendees=[CalAttendee(email="Room1@example.org", rsvp=True), CalAttendee(email="bob@example.org")])
    _build_module()._book_resources("alice", event, [_room()], force=False)
    room, bob = event.attendees
    assert (room.status, room.rsvp, room.cutype) == (AttendeeStatus.ACCEPTED, False, CalUserType.RESOURCE)
    assert bob.status == AttendeeStatus.NEEDS_ACTION


def test_room_cutype_is_kept():
    event = _event(attendees=[CalAttendee(email=_ROOM, cutype=CalUserType.ROOM)])
    _build_module()._book_resources("alice", event, [_room()], force=False)
    assert event.attendees[0].cutype == CalUserType.ROOM


def test_resource_not_invited_is_ignored():
    module = _build_module()
    event = _event(attendees=[CalAttendee(email="bob@example.org")])
    module._book_resources("alice", event, [_room()], force=False)
    module._sources.get_default.assert_not_called()


@pytest.mark.parametrize("entries", [
    {},                                                                  # no share at all
    {cs.ANYONE_TO_USER: _entry(cs.ANYONE_TO_USER, _NONE)},
    {cs.ANYONE_TO_USER: _entry(cs.ANYONE_TO_USER, _VIEW_DATETIME),       # the organizer's own share wins
     "alice": _entry("alice", _NONE)},
])
def test_organizer_without_access_cannot_book(entries):
    event = _event(attendees=[CalAttendee(email=_ROOM)])
    with pytest.raises(RequestException) as raised:
        _build_module(entries=entries)._book_resources("alice", event, [_room()], force=False)
    assert raised.value.error == err.ERROR_CALENDAR_RESOURCE_ACCESS_DENIED


def test_organizer_with_own_share_can_book():
    event = _event(attendees=[CalAttendee(email=_ROOM)])
    _build_module(entries={"alice": _entry("alice", _VIEW_DATETIME)})._book_resources("alice", event, [_room()], force=False)
    assert event.attendees[0].status == AttendeeStatus.ACCEPTED


def test_full_resource_is_refused_even_forced():
    event = _event(attendees=[CalAttendee(email=_ROOM)])
    with pytest.raises(ResourceBookingException) as raised:
        _build_module(bookings=[_event(uid="other")])._book_resources("alice", event, [_room(1)], force=True)
    assert raised.value.error == err.ERROR_CALENDAR_RESOURCE_MAX_BOOKINGS
    assert [c.forceable for c in raised.value.conflicts] == [False]
    assert event.attendees[0].status == AttendeeStatus.NEEDS_ACTION


def test_busy_resource_conflict_can_be_forced():
    event = _event(attendees=[CalAttendee(email=_ROOM)])
    module = _build_module(bookings=[_event(uid="other")])
    with pytest.raises(ResourceBookingException) as raised:
        module._book_resources("alice", event, [_room(-1)], force=False)
    assert raised.value.error == err.ERROR_CALENDAR_RESOURCE_BUSY

    module._book_resources("alice", event, [_room(-1)], force=True)
    assert event.attendees[0].status == AttendeeStatus.ACCEPTED


def test_resource_calendar_is_created_on_first_booking():
    module = _build_module(has_calendar=False)
    module._sources.get_default.side_effect = [None, None]  # ensure_resource_calendar, then create_personal_calendar
    event = _event(attendees=[CalAttendee(email=_ROOM)])
    module._book_resources("alice", event, [_room()], force=False)
    module._share.add_permissions.assert_called_once()
    assert event.attendees[0].status == AttendeeStatus.ACCEPTED
