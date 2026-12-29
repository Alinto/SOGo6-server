"""Unit tests for the life of a resource booking: invitations from outside SOGo (the resource is a plain attendee,
ImipProcessor, EventProcessor), free/busy of a resource, and the administration of calendars and bookings
(CalendarAdminProcessor)."""
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from app.auth.User import User
from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.module.calendar.admin.CalendarAdminProcessor import CalendarAdminProcessor
from app.module.calendar.booking.ResourceBookingEngine import ResourceBookingEngine
from app.module.calendar.event.EventProcessor import EventProcessor
from app.module.calendar.freebusy.FreeBusyEngine import FreeBusyEngine, FreeBusyPrefs
from app.module.calendar.imip.ImipMethod import ImipMethod
from app.module.calendar.imip.ImipProcessor import ImipProcessor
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


# ---------- Invitations from outside SOGo: a resource is a plain attendee ----------

_IMIP_HANDLERS = ("process_request", "process_reply", "process_cancel", "process_proposal", "process_proposal_decline")


@pytest.mark.parametrize("method, handler", [
    (ImipMethod.REQUEST, "process_request"), (ImipMethod.REPLY, "process_reply"), (ImipMethod.CANCEL, "process_cancel"),
])
def test_imip_never_touches_a_resource_calendar(monkeypatch, method, handler):
    """Only a local organizer books a resource: an invitation from outside SOGo, its updates and its
    cancellation act on the owner's calendar only, even when a resource is among the attendees."""
    sources = MagicMock()
    processor = ImipProcessor(sources)
    handlers = MagicMock()
    for name in _IMIP_HANDLERS:
        setattr(processor, name, getattr(handlers, name))
    monkeypatch.setattr("app.module.calendar.imip.ImipProcessor.ImipParser.detect_method", lambda _bytes: method)
    calendar_user = CalendarUser(user=User("me"), owner=User("me"))

    processor.process(calendar_user, b"ics", "org@ext.org")

    assert [call.args[0].uid for call in getattr(handlers, handler).call_args_list] == ["me"]
    assert len(handlers.method_calls) == 1
    assert not sources.method_calls


def test_answering_an_invitation_never_books(monkeypatch):
    """Accepting an invitation records the answer and nothing else: no lock, no booking."""
    sources = MagicMock()
    sources.require_event.return_value = (MagicMock(), _event(attendees=[CalAttendee(email=_ROOM)]))
    bookings = MagicMock()
    processor = EventProcessor(db=MagicMock(), sources=sources, acl=MagicMock(), cache=None, files=MagicMock(),
                               calendars=MagicMock(), bookings=bookings)
    calendar_user = CalendarUser(user=User("me"), owner=User("me"))
    monkeypatch.setattr("app.module.calendar.event.EventProcessor.AttendanceEngine.apply_response",
                        lambda **_kwargs: _event())
    processor.set_attendance_status(calendar_user, "key-evt", AttendeeStatus.ACCEPTED, 0)
    assert not bookings.method_calls


# ---------- Free/busy of a resource ----------

def _busy(engine_periods):
    return [(p.date_start.hour, p.date_start.minute, p.date_end.hour, p.date_end.minute) for p in engine_periods]


def test_resource_without_limit_is_always_free():
    assert not FreeBusyEngine().compute_resource([_event()], _dt(0), _dt(23), 0, _ROOM)


def test_resource_busy_from_the_first_booking_when_forceable():
    periods = FreeBusyEngine().compute_resource([_event(start=9, end=10)], _dt(0), _dt(23), -1, _ROOM)
    assert _busy(periods) == [(9, 0, 10, 0)]


def test_resource_busy_only_when_the_limit_is_reached():
    events = [_event("a", 9, 11), _event("b", 10, 12), _event("c", 13, 14)]
    assert _busy(FreeBusyEngine().compute_resource(events, _dt(0), _dt(23), 2, _ROOM)) == [(10, 0, 11, 0)]
    assert _busy(FreeBusyEngine().compute_resource(events, _dt(0), _dt(23), 1, _ROOM)) == [(9, 0, 12, 0), (13, 0, 14, 0)]


def test_resource_ignores_cancelled_and_free_bookings_and_clips_to_the_range():
    events = [_event("a", 8, 12), _event("b", 9, 10, status=EventStatus.CANCELLED), _event("c", 9, 10, show_as=ShowAs.FREE)]
    periods = FreeBusyEngine().compute_resource(events, _dt(10), _dt(11), 1, _ROOM)
    assert _busy(periods) == [(10, 0, 11, 0)]
    assert periods[0].title is None


def test_back_to_back_bookings_do_not_overlap():
    events = [_event("a", 9, 10), _event("b", 10, 11)]
    assert not FreeBusyEngine().compute_resource(events, _dt(0), _dt(23), 2, _ROOM)


@pytest.mark.parametrize("status, holds", [
    (AttendeeStatus.ACCEPTED, True), (AttendeeStatus.NEEDS_ACTION, True),
    (AttendeeStatus.DECLINED, False), (AttendeeStatus.DELEGATED, False),
])
def test_free_busy_and_booking_count_the_same_bookings(status, holds):
    """A booking the resource declined or delegated frees its slot for both: the form never shows a room busy
    that can be booked, nor free when the booking is refused."""
    booking = _event("a", 9, 10, attendees=[CalAttendee(email="Room1@example.org", status=status)])
    busy = bool(FreeBusyEngine().compute_resource([booking], _dt(0), _dt(23), 1, "Room1@example.org"))
    conflicts = ResourceBookingEngine().check(_event("new", 9, 10, attendees=[CalAttendee(email=_ROOM)]),
                                              _room(max_bookings=1), [booking])
    assert busy is holds
    assert bool(conflicts) is holds


def test_module_freebusy_of_a_resource():
    module = object.__new__(ModuleCalendar)
    module._sources = MagicMock()
    module._sources.get_freebusy_events.return_value = [_event()]
    assert not module.get_freebusy("room1", _dt(0), _dt(23), FreeBusyPrefs(), resource=_room(0))
    module._sources.get_freebusy_events.assert_not_called()
    assert len(module.get_freebusy("room1", _dt(0), _dt(23), FreeBusyPrefs(), resource=_room(1))) == 1
    module._sources.get_freebusy_events.assert_called_once_with("room1", _dt(0), _dt(23))


# ---------- Administration ----------

def _admin_processor(owned=None):
    sources = MagicMock()
    sources.get_all_owned.return_value = owned or []
    return CalendarAdminProcessor(db=MagicMock(), sources=sources, resources=MagicMock(), events=MagicMock())


def _source(key, owner, events=None):
    source = MagicMock()
    source.calendar = _calendar(key, owner)
    by_key = {event.key: event for event in events or []}
    source.get_event.side_effect = by_key.get
    return source


def test_admin_calendar_must_belong_to_the_owner():
    processor = _admin_processor([_source("cal-1", "bob")])
    with pytest.raises(RequestException) as raised:
        processor.delete_event("bob", "cal-2", "key-evt")
    assert raised.value.error == err.ERROR_CALENDAR_NOT_FOUND


def test_admin_delete_event_from_one_calendar():
    source = _source("room-cal", "room1", [_event()])
    processor = _admin_processor([source])
    assert processor.delete_event("room1", "room-cal", "key-evt").uid == "evt"
    source.delete_event.assert_called_once_with("evt")
    with pytest.raises(RequestException) as raised:
        processor.delete_event("room1", "room-cal", "unknown")
    assert raised.value.error == err.ERROR_CALENDAR_EVENT_NOT_FOUND


def test_admin_list_events_checks_the_range(monkeypatch):
    processor = _admin_processor([_source("room-cal", "room1")])
    with pytest.raises(RequestException) as raised:
        processor.list_events("room1", "room-cal", _dt(10), _dt(9))
    assert raised.value.error == err.ERROR_CALENDAR_INVALID_DATE_RANGE
    with pytest.raises(RequestException) as raised:
        processor.list_events("room1", "room-cal", _dt(0), _dt(0) + timedelta(days=367))
    assert raised.value.error == err.ERROR_CALENDAR_DATE_RANGE_TOO_LARGE
    found = MagicMock(return_value=[(_event(), True)])
    monkeypatch.setattr("app.module.calendar.admin.CalendarAdminProcessor.RepositoryEvent.find_rows_for_admin", found)
    assert processor.list_events("room1", "room-cal", _dt(0), _dt(23), include_deleted=True) == [(_event(), True)]
    assert found.call_args.args[-4:] == ("room-cal", _dt(0), _dt(23), True)


def test_admin_clean():
    processor = _admin_processor([_source("room-cal", "room1")])
    processor._events.clean.return_value = 3
    assert processor.clean("room1", "room-cal") == 3
    processor._events.clean.assert_called_once_with(calendar_key="room-cal")
    processor.clean("room1")
    processor._events.clean.assert_called_with(user_uid="room1")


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
    processor = _admin_processor()
    processor._resources.ensure_resource_calendar.return_value = (room_source.calendar, False)
    processor._sources.get.return_value = room_source
    processor._sources._resolve_attendee_source.side_effect = lambda email, **_kw: {
        "alice@example.org": alice_source, "bob@example.org": bob_source}.get(email)
    monkeypatch.setattr("app.module.calendar.admin.CalendarAdminProcessor.RepositoryEvent.find_detached_occurrences",
                        lambda _self, _key, _uid: [])

    event, organizer_uid = processor.remove_resource(_room(), "key-evt")

    room_source.delete_event.assert_called_once_with("evt")
    assert organizer_uid == "alice"
    # The administrator updates bookings already made: resource calendars are not filtered out
    assert {call.kwargs.get("any_resource") for call in processor._sources._resolve_attendee_source.call_args_list} == {
        True}
    assert event is alice_copy
    for copy in (alice_copy, bob_copy):
        assert [a.email for a in copy.attendees] == ["bob@example.org"]
        assert copy.sequence == 3


def test_admin_remove_resource_with_an_external_organizer():
    booked = _event(attendees=[CalAttendee(email=_ROOM)], organizer=CalOrganizer(email="org@ext.org"), sequence=0)
    room_source = _source("room-cal", "room1", [booked])
    processor = _admin_processor()
    processor._resources.ensure_resource_calendar.return_value = (room_source.calendar, False)
    processor._sources.get.return_value = room_source
    processor._sources._resolve_attendee_source.return_value = None

    event, organizer_uid = processor.remove_resource(_room(), "key-evt")

    assert organizer_uid is None
    assert (event.attendees, event.sequence) == ([], 1)
