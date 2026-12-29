"""Unit tests for ModuleCalendar.set_attendance_status."""
from datetime import datetime, timezone
from unittest.mock import MagicMock

from app.module.calendar.model.CalendarUser import CalendarUser

import pytest

from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.module.calendar.imip.ImipProcessor import ImipProcessor
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.model.enums.EventVisibility import EventVisibility
from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.module.calendar.source.CalendarSource import CalendarSource
from app.utils import errors as err
from app.utils.exceptions import RequestException

_UTC = timezone.utc


def _dt(y, m, d, h=0):
    return datetime(y, m, d, h, tzinfo=_UTC)


def _make_event(**kwargs):
    defaults = dict(
        uid="evt@example.com",
        title="Meeting",
        date_start=_dt(2026, 6, 1, 9),
        date_end=_dt(2026, 6, 1, 10),
    )
    defaults.update(kwargs)
    return CalEvent(**defaults)


def _organizer(email="organizer@example.com"):
    return CalOrganizer(email=email, name="Alice")


def _attendee(email="attendee@example.com", status=AttendeeStatus.NEEDS_ACTION):
    return CalAttendee(email=email, name="Bob", status=status)


def _fake_user(uid="attendee@example.com"):
    user = MagicMock()
    user.uid = uid
    user.mail = uid
    return CalendarUser(user=user, owner=user)


class FakeAttendanceSource(CalendarSource):
    def __init__(self, calendar, events=None, writable=True):
        super().__init__(calendar)
        self._events = {e.key: e for e in (events or [])}
        self._writable = writable
        self.updated = []
        self.partstat_propagated = []

    def _fetch_events(self, start, end, search=None, object_names=None):
        return list(self._events.values())

    def is_writable(self):
        return self._writable

    def get_event(self, event_key):
        return self._events.get(event_key)

    def update_event(self, event):
        self._events[event.key] = event
        self.updated.append(event)
        self._calendar.ctag = (self._calendar.ctag or 0) + 1

    def propagate_partstat_to_copies(self, event, attendee_email, status):
        self.partstat_propagated.append((event.uid, attendee_email, status))

    def update_calendar(self, calendar):
        self._calendar = calendar


def _make_source(key="cal-key", events=None, writable=True):
    cal = CalCalendar(key=key, user_uid="attendee@example.com", name="Cal", ctag=0)
    return FakeAttendanceSource(cal, events=events, writable=writable)


def _build_module(sources: dict):
    module = object.__new__(ModuleCalendar)
    # The processors of the module are built with all its attributes
    module._agent = None
    module._files = MagicMock()
    sources_mock = MagicMock()
    sources_mock.get_all.return_value = list(sources.values())
    sources_mock.get_default.return_value = None
    sources_mock.find_by_uid.return_value = None

    def _require_event(uid, event_key):
        for s in sources.values():
            ev = s.get_event(event_key)
            if ev is not None:
                return s, ev
        raise RequestException(error=err.ERROR_CALENDAR_EVENT_NOT_FOUND)

    sources_mock.require_event.side_effect = _require_event
    module._sources = sources_mock
    module._imip = ImipProcessor(sources_mock)
    module._db = MagicMock()
    module._cache = MagicMock()
    module._acl = MagicMock()
    return module


class _FakeCache:
    """Keys of the locks taken (see CacheLock)."""

    def __init__(self):
        self.keys = {}

    def set(self, key, value, ttl, nx=False):
        if nx and key in self.keys:
            return False
        self.keys[key] = value
        return True

    def get(self, key, expected_type):
        return self.keys.get(key)

    def delete(self, *keys):
        for key in keys:
            self.keys.pop(key, None)


# ========== Tests for set_attendance_status ==========

def test_attendance_accepted():
    event = _make_event(key="evt-key", organizer=_organizer(), attendees=[_attendee("attendee@example.com")])
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})

    result = module.set_attendance_status(
        _fake_user("attendee@example.com"), "evt-key", AttendeeStatus.ACCEPTED, sequence=0,
    )

    assert result.attendees[0].status == AttendeeStatus.ACCEPTED
    assert len(source.updated) == 1


def test_attendance_written_under_the_lock_of_the_event():
    """Two answers written at once into the copies of one event would lose one: the copy is read again, and the answer
    written, under the lock of the event, by its UID."""
    event = _make_event(key="evt-key", organizer=_organizer(), attendees=[_attendee("attendee@example.com")])
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    module._cache = _FakeCache()
    reads, writes = [], []
    require_event = module._sources.require_event.side_effect

    def read(*args):
        reads.append(set(module._cache.keys))
        return require_event(*args)

    module._sources.require_event.side_effect = read
    update_event = source.update_event
    source.update_event = lambda written: (writes.append(set(module._cache.keys)), update_event(written))

    module.set_attendance_status(_fake_user("attendee@example.com"), "evt-key", AttendeeStatus.ACCEPTED, sequence=0)

    lock = {"calendar_event_lock:" + event.uid}
    assert (reads[-1], writes) == (lock, [lock])
    assert not module._cache.keys


def test_attendance_declined():
    event = _make_event(key="evt-key", organizer=_organizer(), attendees=[_attendee("attendee@example.com")])
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})

    result = module.set_attendance_status(
        _fake_user("attendee@example.com"), "evt-key", AttendeeStatus.DECLINED, sequence=0,
    )

    assert result.attendees[0].status == AttendeeStatus.DECLINED


def test_attendance_tentative():
    event = _make_event(key="evt-key", organizer=_organizer(), attendees=[_attendee("attendee@example.com")])
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})

    result = module.set_attendance_status(
        _fake_user("attendee@example.com"), "evt-key", AttendeeStatus.TENTATIVE, sequence=0,
    )

    assert result.attendees[0].status == AttendeeStatus.TENTATIVE


def test_attendance_user_not_attendee_is_rejected():
    """Answering for an event one was not invited to is reported, not silently accepted."""
    event = _make_event(key="evt-key", organizer=_organizer(), attendees=[_attendee("other@example.com")])
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})

    with pytest.raises(RequestException) as exc_info:
        module.set_attendance_status(_fake_user("attendee@example.com"), "evt-key", AttendeeStatus.ACCEPTED, sequence=0)

    assert exc_info.value.error == err.ERROR_CALENDAR_NOT_ATTENDEE
    assert event.attendees[0].status == AttendeeStatus.NEEDS_ACTION
    assert len(source.updated) == 0


def test_attendance_already_current_skips_write():
    """Re-sending the current status must not touch the DB - the ETag would move for nothing."""
    event = _make_event(
        key="evt-key", organizer=_organizer(),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.ACCEPTED)],
    )
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})

    result = module.set_attendance_status(_fake_user(), "evt-key", AttendeeStatus.ACCEPTED, sequence=0)

    assert result.attendees[0].status == AttendeeStatus.ACCEPTED
    assert len(source.updated) == 0
    assert source.partstat_propagated == []


def test_attendance_on_obsolete_revision_is_rejected():
    """A caller reporting the revision it was shown is refused once the organizer has moved the slot."""
    event = _make_event(
        key="evt-key", sequence=3, organizer=_organizer(),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.NEEDS_ACTION)],
    )
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})

    with pytest.raises(RequestException) as exc_info:
        module.set_attendance_status(_fake_user(), "evt-key", AttendeeStatus.ACCEPTED, sequence=2)

    assert exc_info.value.error == err.ERROR_CALENDAR_EVENT_REVISION_OBSOLETE
    assert event.attendees[0].status == AttendeeStatus.NEEDS_ACTION
    assert len(source.updated) == 0


def test_attendance_direct_answer_overrides_a_past_mail_reply():
    """A direct answer stamps the current time, so it always supersedes an older recorded reply."""
    att = _attendee("attendee@example.com", AttendeeStatus.DECLINED)
    att.reply_sequence = 0
    att.reply_dtstamp = _dt(2020, 6, 1, 10)
    event = _make_event(key="evt-key", organizer=_organizer(), attendees=[att])
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})

    result = module.set_attendance_status(_fake_user(), "evt-key", AttendeeStatus.ACCEPTED, sequence=0)

    assert result.attendees[0].status == AttendeeStatus.ACCEPTED
    assert result.attendees[0].reply_dtstamp > _dt(2020, 6, 1, 10)


def test_attendance_does_not_increment_sequence():
    """PARTSTAT update must not change SEQUENCE (RFC 5545 §3.8.7.4)."""
    event = _make_event(key="evt-key", sequence=3, organizer=_organizer(), attendees=[_attendee("attendee@example.com")])
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})

    result = module.set_attendance_status(
        _fake_user("attendee@example.com"), "evt-key", AttendeeStatus.ACCEPTED, sequence=3,
    )

    assert result.sequence == 3


def test_attendance_propagates_partstat_to_copies():
    """After updating own status, propagate_partstat_to_copies must be called."""
    event = _make_event(key="evt-key", organizer=_organizer(), attendees=[_attendee("attendee@example.com")])
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})

    module.set_attendance_status(_fake_user("attendee@example.com"), "evt-key", AttendeeStatus.ACCEPTED, sequence=0)

    assert len(source.partstat_propagated) == 1
    uid, email, status = source.partstat_propagated[0]
    assert uid == "evt@example.com"
    assert email == "attendee@example.com"
    assert status == AttendeeStatus.ACCEPTED


def test_attendance_bumps_ctag():
    event = _make_event(key="evt-key", organizer=_organizer(), attendees=[_attendee("attendee@example.com")])
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})

    module.set_attendance_status(_fake_user("attendee@example.com"), "evt-key", AttendeeStatus.ACCEPTED, sequence=0)

    assert source.calendar.ctag == 1


def test_attendance_event_not_found_raises():
    source = _make_source(events=[])
    module = _build_module({"cal-key": source})

    with pytest.raises(RequestException) as exc_info:
        module.set_attendance_status(_fake_user(), "nonexistent", AttendeeStatus.ACCEPTED, sequence=0)
    assert exc_info.value.error == err.ERROR_CALENDAR_EVENT_NOT_FOUND


def test_attendance_single_occurrence():
    """Declining a single occurrence creates a detached override and leaves master unchanged."""
    master = _make_event(
        key="evt-key", organizer=_organizer(),
        attendees=[_attendee("attendee@example.com")],
        recurrence_rule=CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY, count=4),
    )
    source = _make_source(events=[master])

    # Simulate get_or_create_occurrence: create a detached copy for the target date
    target_dt = _dt(2026, 6, 8, 9)
    occurrence = _make_event(
        key="evt-key-occ-20260608", uid=master.uid,
        organizer=_organizer(),
        attendees=[_attendee("attendee@example.com")],
        date_start=target_dt, date_end=_dt(2026, 6, 8, 10),
        recurrence_id=target_dt,
    )
    source.get_or_create_occurrence = lambda m, rid: occurrence

    module = _build_module({"cal-key": source})
    result = module.set_attendance_status(
        _fake_user("attendee@example.com"), "evt-key", AttendeeStatus.DECLINED, sequence=0, recurrence_id=target_dt,
    )

    assert result.recurrence_id == target_dt
    assert result.attendees[0].status == AttendeeStatus.DECLINED
    # Master attendee status unchanged
    assert master.attendees[0].status == AttendeeStatus.NEEDS_ACTION


def test_attendance_acl_denied_raises():
    event = _make_event(key="evt-key", organizer=_organizer(), attendees=[_attendee()])
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    module._acl.check_permission.side_effect = RequestException(error=err.ERROR_CALENDAR_ACCESS_DENIED)

    with pytest.raises(RequestException) as exc_info:
        module.set_attendance_status(_fake_user(), "evt-key", AttendeeStatus.ACCEPTED, sequence=0)
    assert exc_info.value.error == err.ERROR_CALENDAR_ACCESS_DENIED


def test_attendance_refused_on_event_shown_masked():
    def deny_private(permissions, action, event=None, calendar_user=None):
        if event is not None and event.visibility == EventVisibility.PRIVATE:
            raise RequestException(error=err.ERROR_CALENDAR_ACCESS_DENIED)

    event = _make_event(
        key="evt-key", visibility=EventVisibility.PRIVATE, organizer=_organizer(), attendees=[_attendee()]
    )
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    module._acl.check_permission.side_effect = deny_private
    with pytest.raises(RequestException) as exc_info:
        module.set_attendance_status(_fake_user(), "evt-key", AttendeeStatus.ACCEPTED, sequence=0)
    assert exc_info.value.error == err.ERROR_CALENDAR_ACCESS_DENIED
    assert source.updated == []


# ========== Tests for propose_new_time and answer_proposal ==========

def test_propose_new_time_keeps_the_answer():
    event = _make_event(key="evt-key", organizer=_organizer(), attendees=[_attendee(status=AttendeeStatus.ACCEPTED)])
    module = _build_module({"cal-key": _make_source(events=[event])})

    result = module.propose_new_time(_fake_user(), "evt-key", date_start=_dt(2026, 6, 1, 11), sequence=0)

    assert (result.attendees[0].status, result.proposed_start_for("attendee@example.com")) == (
        AttendeeStatus.ACCEPTED,
        _dt(2026, 6, 1, 11),
    )


@pytest.mark.parametrize(
    "event, sequence, error",
    [
        (_make_event(key="evt-key", organizer=_organizer("attendee@example.com"), attendees=[_attendee()]), 0,
         err.ERROR_CALENDAR_PROPOSAL_BY_ORGANIZER),
        (_make_event(key="evt-key", organizer=_organizer(), attendees=[_attendee()], sequence=2), 1,
         err.ERROR_CALENDAR_EVENT_REVISION_OBSOLETE),
        (_make_event(key="evt-key", organizer=_organizer(), attendees=[_attendee("bob@example.com")]), 0,
         err.ERROR_CALENDAR_NOT_ATTENDEE),
    ],
)
def test_propose_new_time_refused(event, sequence, error):
    """By the organizer itself, on a revision the attendee has not read, or by someone not invited."""
    module = _build_module({"cal-key": _make_source(events=[event])})
    with pytest.raises(RequestException) as exc_info:
        module.propose_new_time(_fake_user(), "evt-key", date_start=_dt(2026, 6, 1, 11), sequence=sequence)
    assert exc_info.value.error == error


def _organized_with_a_proposal():
    proposing = CalAttendee(email="bob@example.com", status=AttendeeStatus.TENTATIVE,
                            proposed_date_start=_dt(2026, 6, 1, 11))
    return _make_event(key="evt-key", organizer=_organizer("attendee@example.com"), attendees=[proposing])


def test_decline_new_time_drops_the_proposal():
    module = _build_module({"cal-key": _make_source(events=[_organized_with_a_proposal()])})

    result = module.answer_proposal(_fake_user(), "evt-key", accept=False, attendee_email="bob@example.com")

    assert (result.proposed_start_for("bob@example.com"), result.attendees[0].status) == (
        None,
        AttendeeStatus.TENTATIVE,
    )


@pytest.mark.parametrize(
    "event, attendee, error",
    [
        (_make_event(key="evt-key", organizer=_organizer(), attendees=[_attendee()]), "attendee@example.com",
         err.ERROR_CALENDAR_NOT_ORGANIZER),
        (_organized_with_a_proposal(), "carol@example.com", err.ERROR_CALENDAR_NOT_ATTENDEE),
    ],
)
def test_decline_new_time_refused(event, attendee, error):
    """By an attendee, or for someone not invited."""
    module = _build_module({"cal-key": _make_source(events=[event])})
    with pytest.raises(RequestException) as exc_info:
        module.answer_proposal(_fake_user(), "evt-key", accept=False, attendee_email=attendee)
    assert exc_info.value.error == error


def test_propose_new_time_for_an_occurrence_keeps_its_answer():
    """The answer of an occurrence declined apart is the one kept, not the answer of the series."""
    event = _make_event(key="evt-key", organizer=_organizer(), attendees=[_attendee(status=AttendeeStatus.ACCEPTED)])
    occurrence = _make_event(
        key="occ-key",
        organizer=_organizer(),
        attendees=[_attendee(status=AttendeeStatus.DECLINED)],
        recurrence_id=_dt(2026, 6, 8, 9),
        date_start=_dt(2026, 6, 8, 9),
        date_end=_dt(2026, 6, 8, 10),
    )
    source = _make_source(events=[event])
    source.get_event_by_recurrence_id = lambda uid, recurrence_id: occurrence
    module = _build_module({"cal-key": source})

    result = module.propose_new_time(
        _fake_user(), "evt-key", date_start=_dt(2026, 6, 8, 11), sequence=0, recurrence_id=_dt(2026, 6, 8, 9)
    )

    assert (result.attendees[0].status, result.proposed_start_for("attendee@example.com")) == (
        AttendeeStatus.DECLINED,
        _dt(2026, 6, 8, 11),
    )


def test_proposal_target_of_an_occurrence():
    """The proposal answered for an occurrence is the one of that detached occurrence, with its own attendees."""
    event = _organized_with_a_proposal()
    occurrence = _make_event(key="occ-key", organizer=_organizer("attendee@example.com"),
                             attendees=[CalAttendee(email="room@example.com")], recurrence_id=_dt(2026, 6, 8, 9))
    source = _make_source(events=[event])
    source.get_event_by_recurrence_id = lambda uid, recurrence_id: occurrence
    module = _build_module({"cal-key": source})
    assert module.get_proposal_target(_fake_user(), "evt-key") is event
    assert module.get_proposal_target(_fake_user(), "evt-key", recurrence_id=_dt(2026, 6, 8, 9)) is occurrence


def test_decline_new_time_without_proposal():
    """Nothing proposed: nothing to decline, no DECLINECOUNTER."""
    event = _make_event(
        key="evt-key", organizer=_organizer("attendee@example.com"), attendees=[_attendee("bob@example.com")]
    )
    module = _build_module({"cal-key": _make_source(events=[event])})
    with pytest.raises(RequestException) as exc_info:
        module.answer_proposal(_fake_user(), "evt-key", accept=False, attendee_email="bob@example.com")
    assert exc_info.value.error == err.ERROR_CALENDAR_NO_PROPOSAL


def test_propose_new_time_refused_on_a_task():
    """A task holds no time proposed: its key is no event's."""
    task = _make_event(
        key="evt-key", organizer=_organizer(), attendees=[_attendee()], component_type=ComponentType.TASK
    )
    module = _build_module({"cal-key": _make_source(events=[task])})
    with pytest.raises(RequestException) as exc_info:
        module.propose_new_time(_fake_user(), "evt-key", date_start=_dt(2026, 6, 1, 11), sequence=0)
    assert exc_info.value.error == err.ERROR_CALENDAR_EVENT_NOT_FOUND


@pytest.mark.parametrize("accept", [True, False])
def test_answer_proposal_refused_on_a_task(accept):
    proposing = CalAttendee(email="bob@example.com", status=AttendeeStatus.TENTATIVE,
                            proposed_date_start=_dt(2026, 6, 1, 11))
    task = _make_event(key="evt-key", organizer=_organizer("attendee@example.com"), attendees=[proposing],
                       component_type=ComponentType.TASK)
    module = _build_module({"cal-key": _make_source(events=[task])})
    with pytest.raises(RequestException) as exc_info:
        module.answer_proposal(_fake_user(), "evt-key", attendee_email="bob@example.com", accept=accept)
    assert exc_info.value.error == err.ERROR_CALENDAR_EVENT_NOT_FOUND
