"""Unit tests for the life of a resource booking in ModuleCalendar: booking on the acceptance of an invitation,
iMIP updates and cancellations, free/busy of a resource, and the administration of calendars and bookings."""
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from app.auth.User import User
from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.module.calendar.booking.ResourceBookingException import ResourceBookingException
from app.module.calendar.freebusy.FreeBusyEngine import FreeBusyEngine, FreeBusyPrefs
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalResource import CalResource
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.module.calendar.model.enums.EventStatus import EventStatus
from app.module.calendar.model.enums.ShowAs import ShowAs
from app.utils import errors as err
from app.utils.exceptions import RequestException

_UTC = timezone.utc
_ROOM = "room1@example.org"


def _dt(hour, minute=0):
    return datetime(2026, 6, 1, hour, minute, tzinfo=_UTC)


def _event(uid="evt", start=9, end=10, attendees=None, **kwargs):
    return CalEvent(uid=uid, key=f"key-{uid}", title="Meeting", date_start=_dt(start), date_end=_dt(end),
                    attendees=attendees if attendees is not None else [], **kwargs)


def _room(max_bookings=1):
    return CalResource(uid="room1", email=_ROOM, name="Room 1", max_bookings=max_bookings)


def _calendar(key, owner):
    return CalCalendar(key=key, user_uid=owner, name=key, source_type=CalendarSourceType.LOCAL)


# ---------- Booking when an invitation is accepted ----------

def _consent_module(resource_holds_event=False):
    module = object.__new__(ModuleCalendar)
    room_source = MagicMock()
    room_source.get_master_event_by_uid.return_value = _event() if resource_holds_event else None
    module._sources = MagicMock()
    module._sources.get.return_value = room_source
    module.ensure_resource_calendar = MagicMock(return_value=(_calendar("room-cal", "room1"), False))
    module._book_resources = MagicMock()
    return module, room_source


def test_accepting_books_the_resource_of_the_invitation():
    module, room_source = _consent_module()
    own_source = MagicMock()
    event = _event(attendees=[CalAttendee(email="Room1@example.org"), CalAttendee(email="me@example.org")])

    module._book_resources_on_consent("me", own_source, event, [_room()], force=True)

    module._book_resources.assert_called_once_with("me", event, [_room()], True)
    own_source.update_event_or_fail.assert_called_once()
    copy = room_source.insert_event.call_args.args[0]
    assert (copy.uid, copy.key, copy.calendar_key, copy.reminders) == ("evt", None, "room-cal", [])


def test_resource_already_holding_the_event_is_not_booked_again():
    module, room_source = _consent_module(resource_holds_event=True)
    own_source = MagicMock()
    module._book_resources_on_consent("me", own_source, _event(attendees=[CalAttendee(email=_ROOM)]), [_room()], False)
    module._book_resources.assert_not_called()
    own_source.update_event_or_fail.assert_not_called()
    room_source.insert_event.assert_not_called()


def test_refused_booking_saves_nothing():
    module, room_source = _consent_module()
    module._book_resources.side_effect = ResourceBookingException(err.ERROR_CALENDAR_RESOURCE_BUSY, [])
    own_source = MagicMock()
    with pytest.raises(ResourceBookingException):
        module._book_resources_on_consent("me", own_source, _event(attendees=[CalAttendee(email=_ROOM)]), [_room()], False)
    own_source.update_event_or_fail.assert_not_called()
    room_source.insert_event.assert_not_called()


@pytest.mark.parametrize("event", [
    _event(attendees=[CalAttendee(email="bob@example.org")]),                               # resource not invited
    _event(attendees=[CalAttendee(email=_ROOM)], status=EventStatus.CANCELLED),              # holds no slot
    _event(attendees=[CalAttendee(email=_ROOM)], show_as=ShowAs.FREE),
])
def test_nothing_to_book(event):
    module, room_source = _consent_module()
    module._book_resources_on_consent("me", MagicMock(), event, [_room()], False)
    module._book_resources.assert_not_called()
    room_source.insert_event.assert_not_called()


@pytest.mark.parametrize("status, books", [
    (AttendeeStatus.ACCEPTED, True), (AttendeeStatus.TENTATIVE, True), (AttendeeStatus.DECLINED, False),
])
def test_only_a_positive_answer_books(status, books):
    module = object.__new__(ModuleCalendar)
    source = MagicMock()
    module._sources = MagicMock()
    module._sources.require_event.return_value = (source, _event(attendees=[CalAttendee(email=_ROOM)]))
    module._acl = MagicMock()
    # Stop right after the booking step: the rest of the answer is tested elsewhere
    module._book_resources_on_consent = MagicMock(side_effect=RuntimeError("booked"))
    calendar_user = CalendarUser(user=User("me"), owner=User("me"))
    try:
        module.set_attendance_status(calendar_user, "key-evt", status, 0, resources=[_room()])
    except Exception:  # pylint: disable=broad-exception-caught
        pass
    assert module._book_resources_on_consent.called is books


# ---------- iMIP: the resource follows the organizer ----------

def _imip_module():
    module = object.__new__(ModuleCalendar)
    module._imip = MagicMock()
    module._sources = MagicMock()
    return module


def test_imip_cancel_frees_the_resource(monkeypatch):
    module = _imip_module()
    monkeypatch.setattr("app.module.calendar.ModuleCalendar.ImipParser.detect_method",
                        lambda _bytes: __import__("app.module.calendar.imip.ImipMethod", fromlist=["ImipMethod"]).ImipMethod.CANCEL)
    calendar_user = CalendarUser(user=User("me"), owner=User("me"))

    assert module.process_imip(calendar_user, b"ics", "org@ext.org", resources=[_room()]) is None

    owners = [call.args[0].uid for call in module._imip.process_cancel.call_args_list]
    assert owners == ["me", "room1"]


def test_imip_request_updates_resource_copy_and_keeps_it_accepted(monkeypatch):
    from app.module.calendar.imip.ImipMethod import ImipMethod  # pylint: disable=import-outside-toplevel
    module = _imip_module()
    monkeypatch.setattr("app.module.calendar.ModuleCalendar.ImipParser.detect_method", lambda _bytes: ImipMethod.REQUEST)
    received = _event(attendees=[CalAttendee(email=_ROOM)])
    module._imip.process_request.return_value = received
    room_copy = _event(attendees=[CalAttendee(email=_ROOM)])
    my_copy = _event(attendees=[CalAttendee(email=_ROOM, status=AttendeeStatus.ACCEPTED)])
    room_source, my_source = MagicMock(), MagicMock()
    module._sources.find_by_uid.side_effect = lambda uid, _evt_uid: {"room1": (room_source, room_copy),
                                                                      "me": (my_source, my_copy)}.get(uid)
    calendar_user = CalendarUser(user=User("me"), owner=User("me"))

    module.process_imip(calendar_user, b"ics", "org@ext.org", resources=[_room()])

    assert [call.args[0].uid for call in module._imip.process_request.call_args_list] == ["me", "room1"]
    assert room_copy.attendees[0].status == AttendeeStatus.ACCEPTED
    room_source.update_event_or_fail.assert_called_once()
    my_source.update_event_or_fail.assert_not_called()         # already ACCEPTED


def test_imip_request_never_books_a_free_resource(monkeypatch):
    from app.module.calendar.imip.ImipMethod import ImipMethod  # pylint: disable=import-outside-toplevel
    module = _imip_module()
    monkeypatch.setattr("app.module.calendar.ModuleCalendar.ImipParser.detect_method", lambda _bytes: ImipMethod.REQUEST)
    module._imip.process_request.return_value = _event(attendees=[CalAttendee(email=_ROOM)])
    module._sources.find_by_uid.return_value = None
    module.process_imip(CalendarUser(user=User("me"), owner=User("me")), b"ics", "org@ext.org", resources=[_room()])
    assert [call.args[0].uid for call in module._imip.process_request.call_args_list] == ["me"]


def test_imip_attendee_emails_of_unreadable_payload():
    assert not ModuleCalendar.get_imip_attendee_emails(b"not a calendar")


# ---------- Free/busy of a resource ----------

def _busy(engine_periods):
    return [(p.date_start.hour, p.date_start.minute, p.date_end.hour, p.date_end.minute) for p in engine_periods]


def test_resource_without_limit_is_always_free():
    assert not FreeBusyEngine().compute_resource([_event()], _dt(0), _dt(23), 0)


def test_resource_busy_from_the_first_booking_when_forceable():
    periods = FreeBusyEngine().compute_resource([_event(start=9, end=10)], _dt(0), _dt(23), -1)
    assert _busy(periods) == [(9, 0, 10, 0)]


def test_resource_busy_only_when_the_limit_is_reached():
    events = [_event("a", 9, 11), _event("b", 10, 12), _event("c", 13, 14)]
    assert _busy(FreeBusyEngine().compute_resource(events, _dt(0), _dt(23), 2)) == [(10, 0, 11, 0)]
    assert _busy(FreeBusyEngine().compute_resource(events, _dt(0), _dt(23), 1)) == [(9, 0, 12, 0), (13, 0, 14, 0)]


def test_resource_ignores_cancelled_and_free_bookings_and_clips_to_the_range():
    events = [_event("a", 8, 12), _event("b", 9, 10, status=EventStatus.CANCELLED), _event("c", 9, 10, show_as=ShowAs.FREE)]
    periods = FreeBusyEngine().compute_resource(events, _dt(10), _dt(11), 1)
    assert _busy(periods) == [(10, 0, 11, 0)]
    assert periods[0].title is None


def test_back_to_back_bookings_do_not_overlap():
    events = [_event("a", 9, 10), _event("b", 10, 11)]
    assert not FreeBusyEngine().compute_resource(events, _dt(0), _dt(23), 2)


def test_module_freebusy_of_a_resource():
    module = object.__new__(ModuleCalendar)
    module._sources = MagicMock()
    module._sources.get_freebusy_events.return_value = [_event()]
    assert not module.get_freebusy("room1", _dt(0), _dt(23), FreeBusyPrefs(), resource=_room(0))
    module._sources.get_freebusy_events.assert_not_called()
    assert len(module.get_freebusy("room1", _dt(0), _dt(23), FreeBusyPrefs(), resource=_room(1))) == 1
    module._sources.get_freebusy_events.assert_called_once_with("room1", _dt(0), _dt(23))


# ---------- Administration ----------

def _admin_module(owned=None):
    module = object.__new__(ModuleCalendar)
    module._sources = MagicMock()
    module._db = MagicMock()
    module._sources.get_owned.return_value = owned or []
    return module


def _source(key, owner, events=None):
    source = MagicMock()
    source.calendar = _calendar(key, owner)
    by_key = {event.key: event for event in events or []}
    source.get_event.side_effect = by_key.get
    return source


def test_admin_calendar_must_belong_to_the_owner():
    module = _admin_module([_source("cal-1", "bob")])
    with pytest.raises(RequestException) as raised:
        module.admin_delete_event("bob", "cal-2", "key-evt")
    assert raised.value.error == err.ERROR_CALENDAR_NOT_FOUND


def test_admin_delete_event_from_one_calendar():
    source = _source("room-cal", "room1", [_event()])
    module = _admin_module([source])
    assert module.admin_delete_event("room1", "room-cal", "key-evt").uid == "evt"
    source.delete_event.assert_called_once_with("evt")
    with pytest.raises(RequestException) as raised:
        module.admin_delete_event("room1", "room-cal", "unknown")
    assert raised.value.error == err.ERROR_CALENDAR_EVENT_NOT_FOUND


def test_admin_list_events_checks_the_range(monkeypatch):
    module = _admin_module([_source("room-cal", "room1")])
    with pytest.raises(RequestException) as raised:
        module.admin_list_events("room1", "room-cal", _dt(10), _dt(9))
    assert raised.value.error == err.ERROR_CALENDAR_INVALID_DATE_RANGE
    found = MagicMock(return_value=[(_event(), True)])
    monkeypatch.setattr("app.module.calendar.ModuleCalendar.RepositoryEvent.find_rows_for_admin", found)
    assert module.admin_list_events("room1", "room-cal", _dt(0), _dt(23), include_deleted=True) == [(_event(), True)]
    assert found.call_args.args[-4:] == ("room-cal", _dt(0), _dt(23), True)


def test_admin_clean(monkeypatch):
    module = _admin_module([_source("room-cal", "room1")])
    module.clean = MagicMock(return_value=3)
    assert module.admin_clean("room1", "room-cal") == 3
    module.clean.assert_called_once_with(calendar_key="room-cal")
    module.admin_clean("room1")
    module.clean.assert_called_with(user_uid="room1")


def test_admin_remove_resource_from_every_local_copy(monkeypatch):
    attendees = [CalAttendee(email=_ROOM, status=AttendeeStatus.ACCEPTED), CalAttendee(email="bob@example.org")]
    organizer = CalOrganizer(email="alice@example.org")
    booked = _event(attendees=list(attendees), organizer=organizer, sequence=2)
    alice_copy = _event(attendees=list(attendees), organizer=organizer, sequence=2)
    bob_copy = _event(attendees=list(attendees), organizer=organizer, sequence=2)
    room_source = _source("room-cal", "room1", [booked])
    alice_source, bob_source = _source("alice-cal", "alice"), _source("bob-cal", "bob")
    alice_source.get_master_event_by_uid.return_value = alice_copy
    bob_source.get_master_event_by_uid.return_value = bob_copy
    module = _admin_module()
    module.ensure_resource_calendar = MagicMock(return_value=(room_source.calendar, False))
    module._sources.get.return_value = room_source
    module._sources._resolve_attendee_source.side_effect = {"alice@example.org": alice_source,
                                                           "bob@example.org": bob_source}.get
    monkeypatch.setattr("app.module.calendar.ModuleCalendar.RepositoryEvent.find_detached_occurrences",
                        lambda _self, _key, _uid: [])

    event, organizer_uid = module.admin_remove_resource(_room(), "key-evt")

    room_source.delete_event.assert_called_once_with("evt")
    assert organizer_uid == "alice"
    assert event is alice_copy
    for copy in (alice_copy, bob_copy):
        assert [a.email for a in copy.attendees] == ["bob@example.org"]
        assert copy.sequence == 3


def test_admin_remove_resource_with_an_external_organizer():
    booked = _event(attendees=[CalAttendee(email=_ROOM)], organizer=CalOrganizer(email="org@ext.org"), sequence=0)
    room_source = _source("room-cal", "room1", [booked])
    module = _admin_module()
    module.ensure_resource_calendar = MagicMock(return_value=(room_source.calendar, False))
    module._sources.get.return_value = room_source
    module._sources._resolve_attendee_source.return_value = None

    event, organizer_uid = module.admin_remove_resource(_room(), "key-evt")

    assert organizer_uid is None
    assert (event.attendees, event.sequence) == ([], 1)
