"""Unit tests for the booking of the resources: their calendar, the right to book them, their auto-accept
(ResourceProcessor) and the lock of their bookings (EventProcessor)."""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.auth.User import User
from app.factory.share.RepositoryAcl import AclEntry
from app.manager.cache import RedisLock
from app.module.calendar.acl.CalendarAclEngine import CalendarAclEngine
from app.module.calendar.booking.ResourceBookingException import ResourceBookingException
from app.module.calendar.booking.ResourceProcessor import ResourceProcessor
from app.module.calendar.calendar.CalendarProcessor import CalendarProcessor
from app.module.calendar.event.EventProcessor import EventProcessor
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalResource import CalResource
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.CalUserType import CalUserType
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.exceptions import RequestException
from tests._redis_fakes import FakeLockCache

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


def _build_processor(bookings=None, entries=None, has_calendar=True):
    """Processor whose resource calendar holds bookings; entries are the ACL entries by to_user."""
    calendar = CalCalendar(key="room-cal", user_uid="room1", name="Room 1", source_type=CalendarSourceType.LOCAL)
    source = MagicMock()
    source.calendar = calendar
    source.get_all_events.return_value = list(bookings or [])
    source.save_calendar.side_effect = lambda cal: cal
    sources = MagicMock()
    sources.get_default.return_value = source if has_calendar else None
    sources.get.return_value = source
    acl = dict(entries if entries is not None else {cs.ANYONE_TO_USER: _entry(cs.ANYONE_TO_USER, _VIEW_DATETIME)})
    share = MagicMock()
    share.get_entry.side_effect = lambda to_user, key: acl.get(to_user)
    engine = CalendarAclEngine(share=share)
    return ResourceProcessor(sources=sources, acl=engine, calendars=CalendarProcessor(sources=sources, acl=engine))


def _book(processor, event, resources, force=False, booker_uid="alice"):
    processor.book_resources(booker_uid=booker_uid, event=event, resources=resources, force=force)


# ========== Resource calendar ==========

def test_existing_resource_calendar_is_kept_as_is():
    processor = _build_processor()
    calendar, created = processor.ensure_resource_calendar(_room())
    assert (calendar.key, created) == ("room-cal", False)
    processor._acl._share.add_permissions.assert_not_called()


def test_resource_calendar_is_created_with_the_default_share():
    processor = _build_processor(has_calendar=False)
    calendar, created = processor.ensure_resource_calendar(_room(default_acl="view-all"))
    assert created is True
    assert (calendar.user_uid, calendar.name, calendar.is_default) == ("room1", "Room 1", True)
    processor._acl._share.add_permissions.assert_called_once_with(cs.ANYONE_TO_USER, calendar.key, "room1", {
        "public": "view-all", "confidential": "view-all", "private": "view-all",
        "can_create_objects": False, "can_erase_objects": False,
    })


def test_resource_calendar_without_default_share():
    processor = _build_processor(has_calendar=False)
    _, created = processor.ensure_resource_calendar(_room(default_acl="none"))
    assert created is True
    processor._acl._share.add_permissions.assert_not_called()


# ========== Booking ==========

def test_free_resource_is_accepted():
    event = _event(attendees=[CalAttendee(email="Room1@example.org", rsvp=True), CalAttendee(email="bob@example.org")])
    _book(_build_processor(), event, [_room()])
    room, bob = event.attendees
    assert (room.status, room.rsvp, room.cutype) == (AttendeeStatus.ACCEPTED, False, CalUserType.RESOURCE)
    assert bob.status == AttendeeStatus.NEEDS_ACTION


def test_room_cutype_is_kept():
    event = _event(attendees=[CalAttendee(email=_ROOM, cutype=CalUserType.ROOM)])
    _book(_build_processor(), event, [_room()])
    assert event.attendees[0].cutype == CalUserType.ROOM


def test_resource_not_invited_is_ignored():
    processor = _build_processor()
    _book(processor, _event(attendees=[CalAttendee(email="bob@example.org")]), [_room()])
    processor._sources.get_default.assert_not_called()


@pytest.mark.parametrize("entries", [
    {},                                                                  # no share at all
    {cs.ANYONE_TO_USER: _entry(cs.ANYONE_TO_USER, _NONE)},
    {cs.ANYONE_TO_USER: _entry(cs.ANYONE_TO_USER, _VIEW_DATETIME),       # the organizer's own share wins
     "alice": _entry("alice", _NONE)},
])
def test_organizer_without_access_cannot_book(entries):
    event = _event(attendees=[CalAttendee(email=_ROOM)])
    with pytest.raises(RequestException) as raised:
        _book(_build_processor(entries=entries), event, [_room()])
    assert raised.value.error == err.ERROR_CALENDAR_RESOURCE_ACCESS_DENIED


def test_organizer_with_own_share_can_book():
    event = _event(attendees=[CalAttendee(email=_ROOM)])
    _book(_build_processor(entries={"alice": _entry("alice", _VIEW_DATETIME)}), event, [_room()])
    assert event.attendees[0].status == AttendeeStatus.ACCEPTED


def test_full_resource_is_refused_even_forced():
    event = _event(attendees=[CalAttendee(email=_ROOM)])
    with pytest.raises(ResourceBookingException) as raised:
        _book(_build_processor(bookings=[_event(uid="other")]), event, [_room(1)], force=True)
    assert raised.value.error == err.ERROR_CALENDAR_RESOURCE_MAX_BOOKINGS
    assert [c.forceable for c in raised.value.conflicts] == [False]
    assert event.attendees[0].status == AttendeeStatus.NEEDS_ACTION


def test_busy_resource_conflict_can_be_forced():
    event = _event(attendees=[CalAttendee(email=_ROOM)])
    processor = _build_processor(bookings=[_event(uid="other")])
    with pytest.raises(ResourceBookingException) as raised:
        _book(processor, event, [_room(-1)])
    assert raised.value.error == err.ERROR_CALENDAR_RESOURCE_BUSY

    _book(processor, event, [_room(-1)], force=True)
    assert event.attendees[0].status == AttendeeStatus.ACCEPTED


def test_resource_without_limit_reads_no_booking():
    """max_bookings = 0: the bookings never prevent it, so the calendar (a year of a series) is not read."""
    processor = _build_processor(bookings=[_event(uid="other")])
    event = _event(attendees=[CalAttendee(email=_ROOM)])
    _book(processor, event, [_room(0)])
    processor._sources.get.return_value.get_all_events.assert_not_called()
    assert event.attendees[0].status == AttendeeStatus.ACCEPTED


def test_resource_calendar_is_created_on_first_booking():
    processor = _build_processor(has_calendar=False)
    processor._sources.get_default.side_effect = [None, None]  # ensure_resource_calendar, then create_personal_calendar
    event = _event(attendees=[CalAttendee(email=_ROOM)])
    _book(processor, event, [_room()])
    processor._acl._share.add_permissions.assert_called_once()
    assert event.attendees[0].status == AttendeeStatus.ACCEPTED


# ========== Booking lock ==========

def test_resource_lock_keys():
    car = CalResource(uid="car", email="Car@Example.org", name="Car")
    assert ResourceProcessor.lock_keys({"resources": [_room(), car]}) == ["lock:resource:car", "lock:resource:room1"]
    # Two addresses of the same resource share one lock (and one key, taken once)
    other_address = CalResource(uid="room1", email="meeting-room@example.org", name="Room 1")
    assert ResourceProcessor.lock_keys({"resources": [_room(), other_address]}) == ["lock:resource:room1"]
    assert ResourceProcessor.lock_keys({"resources": None}) == []
    assert ResourceProcessor.lock_keys({}) == []


@pytest.fixture
def lock_cache(monkeypatch):
    """In-memory Redis for the booking locks, and a clock that does not make the tests wait."""
    fake = FakeLockCache()
    monkeypatch.setattr("app.service.sogo_cache", lambda: fake)
    clock = {"now": 0.0}
    def sleep(seconds):
        clock["now"] += seconds
    monkeypatch.setattr(RedisLock, "time", SimpleNamespace(monotonic=lambda: clock["now"], sleep=sleep))
    return fake


def _event_processor(bookings, own_source=None):
    """Processor of the events of alice's calendar, booking with bookings."""
    own_source = own_source or MagicMock()
    own_source.calendar = CalCalendar(key="cal", user_uid="alice", name="Cal", source_type=CalendarSourceType.LOCAL)
    own_source.get_master_event_by_uid.return_value = None
    calendars = MagicMock()
    calendars.get_calendar.return_value = own_source
    return EventProcessor(db=MagicMock(), sources=MagicMock(), acl=MagicMock(), cache=None, files=MagicMock(),
                          calendars=calendars, bookings=bookings)


def _create_event(bookings, resources, own_source=None, calendar_user=None):
    """Create an event inviting the room in alice's calendar."""
    alice = CalendarUser(user=User("alice"), owner=User("alice"))
    return _event_processor(bookings, own_source).create_event(
        calendar_user or alice, "cal", _event(attendees=[CalAttendee(email=_ROOM)]),
        CalOrganizer(email="alice@example.org"), resources=resources,
    )


def test_booking_holds_the_lock_of_its_resources(lock_cache):
    bookings = MagicMock()
    seen: list = []
    bookings.book_resources.side_effect = lambda **kwargs: seen.append(lock_cache.exists_each(["lock:resource:room1"]))
    _create_event(bookings, [_room()])
    assert seen == [[True]]          # held while booking
    assert lock_cache.locks == {}    # released after


def test_resource_being_booked_by_another_request_is_refused(lock_cache):
    lock_cache.hold("lock:resource:room1")
    bookings = MagicMock()
    own_source = MagicMock()
    with pytest.raises(RequestException) as raised:
        _create_event(bookings, [_room()], own_source)
    assert raised.value.error == err.ERROR_CALENDAR_RESOURCE_LOCKED
    bookings.book_resources.assert_not_called()
    own_source.insert_event.assert_not_called()
    assert lock_cache.acquire_calls > 1   # it waited for the other request before giving up


def test_event_without_resource_takes_no_lock(lock_cache):
    bookings = MagicMock()
    _create_event(bookings, [])
    assert lock_cache.acquire_calls == 0


def test_a_delegate_books_with_their_own_rights(lock_cache):
    """bob writes in alice's calendar: the resources were found as bob sees them, so bob's right to book counts."""
    bookings = _build_processor(entries={"bob": _entry("bob", _VIEW_DATETIME), "alice": _entry("alice", _NONE)})
    own_source = MagicMock()
    delegate = CalendarUser(user=User("bob"), owner=User("alice"))
    _create_event(bookings, [_room()], own_source, calendar_user=delegate)
    booked = own_source.insert_event.call_args.args[0]
    assert booked.attendees[0].status == AttendeeStatus.ACCEPTED


# ========== A new time accepted ==========

def test_accepting_a_proposal_books_the_resources_again():
    """The event moved to the start an attendee proposed is booked again on its new slot (see update_event)."""
    event = CalEvent(uid="evt", key="key-evt", title="Meeting", date_start=datetime(2026, 6, 1, 9, tzinfo=_UTC),
                     date_end=datetime(2026, 6, 1, 10, tzinfo=_UTC), organizer=CalOrganizer(email="alice@example.org"),
                     attendees=[CalAttendee(email="bob@example.org",
                                            proposed_date_start=datetime(2026, 6, 1, 11, tzinfo=_UTC)),
                                CalAttendee(email=_ROOM)])
    sources = MagicMock()
    sources.require_event.return_value = (MagicMock(), event)
    processor = EventProcessor(db=MagicMock(), sources=sources, acl=MagicMock(), cache=None, files=MagicMock(),
                               calendars=MagicMock(), bookings=MagicMock())
    processor.update_event = MagicMock()
    alice = User("alice")
    alice.mail = "alice@example.org"

    processor.answer_proposal(CalendarUser(user=alice, owner=alice), "key-evt", "bob@example.org", accept=True,
                              resources=[_room()])

    kwargs = processor.update_event.call_args.kwargs
    assert kwargs["resources"] == [_room()]
    assert kwargs["event_update"].date_start == datetime(2026, 6, 1, 11, tzinfo=_UTC)
