"""Unit tests for ResourceBookingEngine: when a resource accepts a booking (max simultaneous bookings N)."""
from datetime import datetime, timedelta, timezone

import pytest

from app.module.calendar.booking.ResourceBookingEngine import MAX_CONFLICTS_PER_RESOURCE, ResourceBookingEngine
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
from app.module.calendar.model.CalResource import CalResource
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.EventStatus import EventStatus
from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.module.calendar.model.enums.ShowAs import ShowAs

_UTC = timezone.utc
_ROOM = "room1@example.org"


def _dt(day, hour, minute=0):
    return datetime(2026, 6, day, hour, minute, tzinfo=_UTC)


def _event(uid="new", start=_dt(1, 9), end=_dt(1, 10), **kwargs):
    return CalEvent(uid=uid, title="Meeting", date_start=start, date_end=end, **kwargs)


def _room(max_bookings):
    return CalResource(uid="room1", email=_ROOM, name="Room 1", max_bookings=max_bookings)


def _check(event, max_bookings, bookings):
    return ResourceBookingEngine().check(event, _room(max_bookings), bookings)


# ---------- Decision by N ----------

def test_free_resource_accepts():
    for max_bookings in (-1, 1, 3):
        assert not _check(_event(), max_bookings, [])


def test_no_limit_always_accepts():
    busy = [_event(uid=f"b{i}") for i in range(5)]
    assert not _check(_event(), 0, busy)


def test_limit_reached_is_refused_and_not_forceable():
    conflicts = _check(_event(), 1, [_event(uid="other")])
    assert len(conflicts) == 1
    conflict = conflicts[0]
    assert (conflict.resource_email, conflict.resource_name) == (_ROOM, "Room 1")
    assert (conflict.date_start, conflict.date_end) == (_dt(1, 9), _dt(1, 10))
    assert conflict.forceable is False


def test_limit_not_reached_accepts():
    assert not _check(_event(), 2, [_event(uid="other")])


def test_minus_one_conflicts_at_first_booking_and_is_forceable():
    conflicts = _check(_event(), -1, [_event(uid="other", start=_dt(1, 9, 30), end=_dt(1, 11))])
    assert [c.forceable for c in conflicts] == [True]


def test_counts_simultaneous_bookings_not_all_overlapping_ones():
    # Two bookings one after the other within 9:00-11:00: never more than one at a time
    event = _event(start=_dt(1, 9), end=_dt(1, 11))
    busy = [_event(uid="a", start=_dt(1, 9), end=_dt(1, 10)), _event(uid="b", start=_dt(1, 10), end=_dt(1, 11))]
    assert not _check(event, 2, busy)
    # Two overlapping bookings reach the limit of 2
    busy = [_event(uid="a", start=_dt(1, 9), end=_dt(1, 10)), _event(uid="b", start=_dt(1, 9, 30), end=_dt(1, 11))]
    assert len(_check(event, 2, busy)) == 2


def test_adjacent_booking_does_not_overlap():
    assert not _check(_event(), 1, [_event(uid="before", start=_dt(1, 8), end=_dt(1, 9))])


# ---------- Bookings that never count ----------

@pytest.mark.parametrize("booking", [
    _event(uid="new"),                                           # the event itself (an update)
    _event(uid="other", status=EventStatus.CANCELLED),
    _event(uid="other", show_as=ShowAs.FREE),
    _event(uid="other", attendees=[CalAttendee(email="ROOM1@example.org", status=AttendeeStatus.DECLINED)]),
    _event(uid="other", attendees=[CalAttendee(email=_ROOM, status=AttendeeStatus.DELEGATED)]),
])
def test_booking_ignored(booking):
    assert not _check(_event(), 1, [booking])


def test_accepted_booking_counts():
    booking = _event(uid="other", attendees=[CalAttendee(email=_ROOM, status=AttendeeStatus.ACCEPTED)])
    assert _check(_event(), 1, [booking])


@pytest.mark.parametrize("event", [
    _event(status=EventStatus.CANCELLED),
    _event(show_as=ShowAs.FREE),
])
def test_event_holding_no_slot_is_not_checked(event):
    assert not _check(event, 1, [_event(uid="other")])


# ---------- Recurring events ----------

def test_series_conflicts_on_a_later_occurrence():
    series = _event(recurrence_rule=CalRecurrenceRule(frequency=RecurrenceFrequency.DAILY, count=5))
    conflicts = _check(series, 1, [_event(uid="other", start=_dt(4, 9), end=_dt(4, 10))])
    assert [(c.date_start, c.date_end) for c in conflicts] == [(_dt(4, 9), _dt(4, 10))]


def test_series_without_conflict_accepts():
    series = _event(recurrence_rule=CalRecurrenceRule(frequency=RecurrenceFrequency.DAILY, count=5))
    assert not _check(series, 1, [_event(uid="other", start=_dt(4, 11), end=_dt(4, 12))])


def test_window_of_an_endless_series_is_bounded():
    series = _event(recurrence_rule=CalRecurrenceRule(frequency=RecurrenceFrequency.DAILY))
    start, end = ResourceBookingEngine().booking_window(series)
    assert start == _dt(1, 9)
    assert end == _dt(1, 9) + timedelta(days=365)


def test_occurrence_is_checked_alone():
    occurrence = _event(start=_dt(3, 9), end=_dt(3, 10), recurrence_id=_dt(3, 9),
                        recurrence_rule=CalRecurrenceRule(frequency=RecurrenceFrequency.DAILY, count=5))
    assert not _check(occurrence, 1, [_event(uid="other", start=_dt(4, 9), end=_dt(4, 10))])


def test_conflicts_are_capped():
    series = _event(recurrence_rule=CalRecurrenceRule(frequency=RecurrenceFrequency.DAILY, count=60))
    busy = [_event(uid=f"b{day}", start=_dt(1, 9) + timedelta(days=day), end=_dt(1, 10) + timedelta(days=day))
            for day in range(60)]
    assert len(_check(series, 1, busy)) == MAX_CONFLICTS_PER_RESOURCE
