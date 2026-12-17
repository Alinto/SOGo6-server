"""Unit tests for moving an event to another calendar (ModuleCalendar.move_event / update_event target)."""
import dataclasses
from datetime import datetime, timezone
from itertools import count
from unittest.mock import MagicMock

import pytest

from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.CalendarPermissionAction import CalendarPermissionAction
from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.module.calendar.rrule.RecurrenceScopeProcessor import EventAction
from app.module.calendar.source.CalendarSource import CalendarSource
from app.utils import errors as err
from app.utils.exceptions import BugException, RequestException

_UTC = timezone.utc
_OWNER = "user@example.com"
_COLLEAGUE = "colleague@example.com"
_KEYS = count(1)


def _dt(year, month, day, hour=0):
    return datetime(year, month, day, hour, tzinfo=_UTC)


def _make_event(**kwargs):
    defaults = dict(
        uid="evt@example.com",
        key="evt-key",
        title="Test",
        date_start=_dt(2026, 3, 1, 9),
        date_end=_dt(2026, 3, 1, 10),
    )
    defaults.update(kwargs)
    return CalEvent(**defaults)


class MemorySource(CalendarSource):
    """In-memory writable source: rows keyed by event key, soft deletes kept apart."""

    def __init__(self, key, owner=_OWNER, writable=True, fail_insert_after=None):
        super().__init__(CalCalendar(key=key, user_uid=owner, name=key, ctag=0))
        self.rows = {}
        self.deleted_keys = []
        self._writable = writable
        self._fail_insert_after = fail_insert_after

    def add(self, *events):
        for event in events:
            event.calendar_key = self.calendar.key
            self.rows[event.key] = event
        return self

    def _fetch_events(self, start, end, search=None):
        return list(self.rows.values())

    def is_writable(self):
        return self._writable

    def get_event(self, event_key):
        return self.rows.get(event_key)

    def get_master_event_by_uid(self, uid):
        return next((e for e in self.rows.values() if e.uid == uid and e.recurrence_id is None), None)

    def get_event_by_recurrence_id(self, uid, recurrence_id):
        return next((e for e in self.rows.values() if e.uid == uid and e.recurrence_id == recurrence_id), None)

    def get_series(self, uid):
        master = self.get_master_event_by_uid(uid)
        detached = [e for e in self.rows.values() if e.uid == uid and e.recurrence_id is not None]
        return ([master] if master else []) + detached

    def insert_event(self, event):
        if self._fail_insert_after is not None and len(self.rows) >= self._fail_insert_after:
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_INSERT_FAILED)
        event.key = f"new-{next(_KEYS)}"
        event.db_id = 1
        self.rows[event.key] = event
        self.calendar.ctag += 1
        return event

    def update_event(self, event):
        self.rows[event.key] = event
        self.calendar.ctag += 1

    def delete_by_key(self, key):
        self.rows.pop(key, None)
        self.deleted_keys.append(key)
        self.calendar.ctag += 1

    def split_event(self, uid, until, from_dt):
        """Truncate the series at until, like CalendarSourceDb (COUNT becomes UNTIL)."""
        master = self.get_master_event_by_uid(uid)
        if master is None or master.recurrence_rule is None:
            return []
        master.recurrence_rule = dataclasses.replace(master.recurrence_rule, until=until, count=None)
        return [(master, EventAction.UPDATE)]


def _user(uid=_OWNER):
    user = MagicMock()
    user.uid = uid
    user.mail = uid
    return user


def _calendar_user(uid=_OWNER):
    user = _user(uid)
    return CalendarUser(user=user, owner=user)


def _build_module(*sources, denied=(), masked=()):
    """ModuleCalendar over the given sources.

    ``denied`` lists (calendar key, action) pairs the ACL refuses, ``masked`` the calendar keys
    where the user sees only the date and time of the events.
    """
    by_key = {s.calendar.key: s for s in sources}
    module = object.__new__(ModuleCalendar)
    module._db = MagicMock()
    module._cache = MagicMock()
    module._acl = MagicMock()
    module._acl.get_permissions.side_effect = lambda calendar, calendar_user: calendar.key

    def _check(permissions, action, event=None, calendar_user=None):
        if (permissions, action) in denied:
            raise RequestException(error=err.ERROR_CALENDAR_ACCESS_DENIED)

    module._acl.check_permission.side_effect = _check
    module._acl.can_see_details.side_effect = lambda permissions, event: permissions not in masked
    sources_mock = MagicMock()
    sources_mock.get_by_key.side_effect = lambda uid, key: by_key.get(key)
    sources_mock.get_owned.side_effect = lambda uid: [s for s in sources if s.calendar.user_uid == uid]

    def _require_event(uid, event_key):
        for source in sources:
            event = source.get_event(event_key)
            if event is not None:
                return source, event
        raise RequestException(error=err.ERROR_CALENDAR_EVENT_NOT_FOUND)

    sources_mock.require_event.side_effect = _require_event
    module._sources = sources_mock
    return module


def _recurring_series():
    master = _make_event(
        key="master-key",
        recurrence_rule=CalRecurrenceRule(frequency=RecurrenceFrequency.DAILY, count=5),
        recurrence_exceptions=[_dt(2026, 3, 2, 9)],
    )
    occurrence = _make_event(
        key="occ-key", title="Moved slot", recurrence_id=_dt(2026, 3, 2, 9),
        date_start=_dt(2026, 3, 2, 11), date_end=_dt(2026, 3, 2, 12),
    )
    return master, occurrence


# ========== move_event ==========

def test_move_event_moves_the_row_and_returns_it_with_a_new_key():
    source = MemorySource("cal-a").add(_make_event())
    target = MemorySource("cal-b")
    module = _build_module(source, target)

    moved = module.move_event(_calendar_user(), "evt-key", "cal-b")

    assert moved.calendar_key == "cal-b"
    assert moved.key != "evt-key"
    assert moved.uid == "evt@example.com"
    assert list(target.rows) == [moved.key]
    assert not source.rows
    assert source.deleted_keys == ["evt-key"]


def test_move_event_keeps_content_and_sequence():
    source = MemorySource("cal-a").add(_make_event(title="Lunch", sequence=3))
    target = MemorySource("cal-b")
    module = _build_module(source, target)

    moved = module.move_event(_calendar_user(), "evt-key", "cal-b")

    assert moved.title == "Lunch"
    assert moved.sequence == 3


def test_move_event_to_its_own_calendar_changes_nothing():
    source = MemorySource("cal-a").add(_make_event())
    module = _build_module(source)

    moved = module.move_event(_calendar_user(), "evt-key", "cal-a")

    assert moved.key == "evt-key"
    assert not source.deleted_keys


def test_move_event_moves_master_and_detached_occurrences():
    master, occurrence = _recurring_series()
    source = MemorySource("cal-a").add(master, occurrence)
    target = MemorySource("cal-b")
    module = _build_module(source, target)

    module.move_event(_calendar_user(), "occ-key", "cal-b")

    moved = target.get_series("evt@example.com")
    assert [e.recurrence_id for e in moved] == [None, _dt(2026, 3, 2, 9)]
    assert moved[1].title == "Moved slot"
    assert moved[0].recurrence_exceptions == [_dt(2026, 3, 2, 9)]
    assert not source.rows


def test_move_event_from_an_occurrence_returns_the_moved_occurrence():
    master, occurrence = _recurring_series()
    source = MemorySource("cal-a").add(master, occurrence)
    target = MemorySource("cal-b")
    module = _build_module(source, target)

    moved = module.move_event(_calendar_user(), "occ-key", "cal-b")

    assert moved.recurrence_id == _dt(2026, 3, 2, 9)
    assert moved.calendar_key == "cal-b"


def test_move_event_unknown_target_raises_not_found():
    source = MemorySource("cal-a").add(_make_event())
    module = _build_module(source)

    with pytest.raises(RequestException) as exc_info:
        module.move_event(_calendar_user(), "evt-key", "missing")
    assert exc_info.value.error == err.ERROR_CALENDAR_NOT_FOUND
    assert "evt-key" in source.rows


def test_move_event_needs_delete_on_source():
    source = MemorySource("cal-a").add(_make_event())
    target = MemorySource("cal-b")
    module = _build_module(source, target, denied=[("cal-a", CalendarPermissionAction.DELETE)])

    with pytest.raises(RequestException) as exc_info:
        module.move_event(_calendar_user(), "evt-key", "cal-b")
    assert exc_info.value.error == err.ERROR_CALENDAR_ACCESS_DENIED
    assert not target.rows


def test_move_event_needs_create_on_target():
    source = MemorySource("cal-a").add(_make_event())
    target = MemorySource("cal-b")
    module = _build_module(source, target, denied=[("cal-b", CalendarPermissionAction.CREATE)])

    with pytest.raises(RequestException) as exc_info:
        module.move_event(_calendar_user(), "evt-key", "cal-b")
    assert exc_info.value.error == err.ERROR_CALENDAR_ACCESS_DENIED
    assert "evt-key" in source.rows


def test_move_event_to_read_only_source_raises_not_supported():
    source = MemorySource("cal-a").add(_make_event())
    target = MemorySource("cal-b", writable=False)
    module = _build_module(source, target)

    with pytest.raises(RequestException) as exc_info:
        module.move_event(_calendar_user(), "evt-key", "cal-b")
    assert exc_info.value.error == err.ERROR_CALENDAR_NOT_SUPPORTED


def test_move_event_refuses_target_holding_the_same_uid():
    source = MemorySource("cal-a").add(_make_event())
    target = MemorySource("cal-b").add(_make_event(key="other-key"))
    module = _build_module(source, target)

    with pytest.raises(RequestException) as exc_info:
        module.move_event(_calendar_user(), "evt-key", "cal-b")
    assert exc_info.value.error == err.ERROR_CALENDAR_EVENT_MOVE_DUPLICATE
    assert "evt-key" in source.rows


def test_move_event_needs_to_see_the_whole_event():
    """A user who sees only the date and time must not copy the hidden details elsewhere."""
    source = MemorySource("cal-a").add(_make_event())
    target = MemorySource("cal-b")
    module = _build_module(source, target, masked=["cal-a"])

    with pytest.raises(RequestException) as exc_info:
        module.move_event(_calendar_user(), "evt-key", "cal-b")
    assert exc_info.value.error == err.ERROR_CALENDAR_ACCESS_DENIED
    assert "evt-key" in source.rows


def test_move_event_without_attendees_to_another_owner_gives_it_to_them():
    source = MemorySource("cal-a").add(_make_event(organizer=CalOrganizer(email=_OWNER), sequence=2))
    target = MemorySource("cal-shared", owner=_COLLEAGUE)
    module = _build_module(source, target)

    moved = module.move_event(_calendar_user(), "evt-key", "cal-shared", CalOrganizer(email=_COLLEAGUE))

    assert moved.calendar_key == "cal-shared"
    assert moved.organizer.email == _COLLEAGUE
    assert moved.sequence == 2


def test_move_event_without_organizer_to_another_owner_keeps_no_organizer():
    source = MemorySource("cal-a").add(_make_event())
    target = MemorySource("cal-shared", owner=_COLLEAGUE)
    module = _build_module(source, target)

    moved = module.move_event(_calendar_user(), "evt-key", "cal-shared", CalOrganizer(email=_COLLEAGUE))

    assert moved.organizer is None


def test_move_event_to_another_owner_needs_the_new_organizer():
    source = MemorySource("cal-a").add(_make_event())
    target = MemorySource("cal-shared", owner=_COLLEAGUE)
    module = _build_module(source, target)

    with pytest.raises(BugException):
        module.move_event(_calendar_user(), "evt-key", "cal-shared")
    assert "evt-key" in source.rows


def test_move_event_with_attendees_to_another_owner_changes_the_organizer():
    guest = CalAttendee(email="guest@example.com", status=AttendeeStatus.ACCEPTED)
    event = _make_event(organizer=CalOrganizer(email=_OWNER), attendees=[guest], sequence=1)
    source = MemorySource("cal-a").add(event)
    target = MemorySource("cal-shared", owner=_COLLEAGUE)
    module = _build_module(source, target)

    moved = module.move_event(_calendar_user(), "evt-key", "cal-shared", CalOrganizer(email=_COLLEAGUE))

    assert moved.organizer.email == _COLLEAGUE
    assert [(a.email, a.status) for a in moved.attendees] == [("guest@example.com", AttendeeStatus.ACCEPTED)]
    assert moved.sequence == 2
    assert not source.rows
    scope_result = module._sources.propagate.call_args.args[0]
    assert scope_result.result is moved
    assert scope_result.touched == [(moved, EventAction.UPDATE)]


def test_move_event_to_an_invited_owner_replaces_their_copy():
    """The new owner leaves the attendees and the moved event replaces their invitation."""
    event = _make_event(organizer=CalOrganizer(email=_OWNER),
                        attendees=[CalAttendee(email=_COLLEAGUE), CalAttendee(email="guest@example.com")])
    source = MemorySource("cal-a").add(event)
    target = MemorySource("cal-shared", owner=_COLLEAGUE)
    their_copy = _make_event(key="copy-key", organizer=CalOrganizer(email=_OWNER), attendees=list(event.attendees))
    their_default = MemorySource("cal-colleague", owner=_COLLEAGUE).add(their_copy)
    module = _build_module(source, target, their_default)

    moved = module.move_event(_calendar_user(), "evt-key", "cal-shared", CalOrganizer(email=_COLLEAGUE))

    assert [a.email for a in moved.attendees] == ["guest@example.com"]
    assert their_default.deleted_keys == ["copy-key"]
    assert list(target.rows) == [moved.key]


def test_move_event_to_an_invited_owner_holding_their_copy_in_the_target():
    event = _make_event(organizer=CalOrganizer(email=_OWNER), attendees=[CalAttendee(email=_COLLEAGUE)])
    source = MemorySource("cal-a").add(event)
    target = MemorySource("cal-shared", owner=_COLLEAGUE).add(_make_event(key="copy-key"))
    module = _build_module(source, target)

    moved = module.move_event(_calendar_user(), "evt-key", "cal-shared", CalOrganizer(email=_COLLEAGUE))

    assert list(target.rows) == [moved.key]
    assert moved.attendees == []
    assert moved.sequence == 0


def test_move_event_to_another_owner_already_holding_it_is_a_duplicate():
    """A row with the same UID in any calendar of the new owner, who is not invited, is a duplicate."""
    source = MemorySource("cal-a").add(_make_event(organizer=CalOrganizer(email=_OWNER)))
    target = MemorySource("cal-shared", owner=_COLLEAGUE)
    other = MemorySource("cal-colleague", owner=_COLLEAGUE).add(_make_event(key="other-key"))
    module = _build_module(source, target, other)

    with pytest.raises(RequestException) as exc_info:
        module.move_event(_calendar_user(), "evt-key", "cal-shared", CalOrganizer(email=_COLLEAGUE))
    assert exc_info.value.error == err.ERROR_CALENDAR_EVENT_MOVE_DUPLICATE
    assert "evt-key" in source.rows
    assert "other-key" in other.rows


def test_move_event_failed_copy_restores_the_replaced_copy():
    event = _make_event(organizer=CalOrganizer(email=_OWNER), attendees=[CalAttendee(email=_COLLEAGUE)])
    source = MemorySource("cal-a").add(event)
    target = MemorySource("cal-shared", owner=_COLLEAGUE, fail_insert_after=0)
    their_default = MemorySource("cal-colleague", owner=_COLLEAGUE).add(_make_event(key="copy-key", title="Theirs"))
    module = _build_module(source, target, their_default)

    with pytest.raises(RequestException):
        module.move_event(_calendar_user(), "evt-key", "cal-shared", CalOrganizer(email=_COLLEAGUE))
    assert [e.title for e in their_default.rows.values()] == ["Theirs"]
    assert "evt-key" in source.rows


def test_move_event_with_attendees_between_own_calendars():
    event = _make_event(organizer=CalOrganizer(email=_OWNER), attendees=[CalAttendee(email="guest@example.com")])
    source = MemorySource("cal-a").add(event)
    target = MemorySource("cal-b")
    module = _build_module(source, target)

    moved = module.move_event(_calendar_user(), "evt-key", "cal-b")

    assert moved.attendees[0].email == "guest@example.com"


def test_move_invitation_between_own_calendars():
    invitation = _make_event(organizer=CalOrganizer(email="boss@example.com"),
                             attendees=[CalAttendee(email=_OWNER)])
    source = MemorySource("cal-a").add(invitation)
    target = MemorySource("cal-b")
    module = _build_module(source, target)

    moved = module.move_event(_calendar_user(), "evt-key", "cal-b")

    assert moved.organizer.email == "boss@example.com"


def test_move_invitation_to_another_owner_is_refused():
    invitation = _make_event(organizer=CalOrganizer(email="boss@example.com"),
                             attendees=[CalAttendee(email=_OWNER)])
    source = MemorySource("cal-a").add(invitation)
    target = MemorySource("cal-shared", owner="colleague@example.com")
    module = _build_module(source, target)

    with pytest.raises(RequestException) as exc_info:
        module.move_event(_calendar_user(), "evt-key", "cal-shared")
    assert exc_info.value.error == err.ERROR_CALENDAR_EVENT_MOVE_INVITATION_OWNER


def test_move_event_failed_copy_is_rolled_back():
    master, occurrence = _recurring_series()
    source = MemorySource("cal-a").add(master, occurrence)
    target = MemorySource("cal-b", fail_insert_after=1)
    module = _build_module(source, target)

    with pytest.raises(RequestException) as exc_info:
        module.move_event(_calendar_user(), "master-key", "cal-b")
    assert exc_info.value.error == err.ERROR_CALENDAR_EVENT_INSERT_FAILED
    assert not target.rows
    assert set(source.rows) == {"master-key", "occ-key"}
    assert not source.deleted_keys


# ========== update_event with a target calendar ==========

def test_update_event_applies_the_update_then_moves():
    event = _make_event()
    source = MemorySource("cal-a").add(event)
    target = MemorySource("cal-b")
    module = _build_module(source, target)

    result = module.update_event(_calendar_user(), "evt-key", dataclasses.replace(event, title="New title"),
                                 CalOrganizer(email=_OWNER), "cal-b")

    assert result.title == "New title"
    assert result.calendar_key == "cal-b"
    assert not source.rows


def test_update_event_without_target_does_not_move():
    event = _make_event()
    source = MemorySource("cal-a").add(event)
    module = _build_module(source)

    result = module.update_event(_calendar_user(), "evt-key", dataclasses.replace(event, title="New title"),
                                 CalOrganizer(email=_OWNER))

    assert result.key == "evt-key"
    assert result.calendar_key == "cal-a"


def test_update_event_refused_move_leaves_the_event_untouched():
    event = _make_event()
    source = MemorySource("cal-a").add(event)
    target = MemorySource("cal-b").add(_make_event(key="other-key"))
    module = _build_module(source, target)

    with pytest.raises(RequestException) as exc_info:
        module.update_event(_calendar_user(), "evt-key", dataclasses.replace(event, title="New title"),
                            CalOrganizer(email=_OWNER), "cal-b")
    assert exc_info.value.error == err.ERROR_CALENDAR_EVENT_MOVE_DUPLICATE
    assert source.rows["evt-key"].title == "Test"


def test_update_adding_attendees_while_moving_to_another_owner():
    event = _make_event(organizer=CalOrganizer(email=_OWNER))
    source = MemorySource("cal-a").add(event)
    target = MemorySource("cal-shared", owner=_COLLEAGUE)
    module = _build_module(source, target)
    update = dataclasses.replace(event, attendees=[CalAttendee(email="guest@example.com")])

    result = module.update_event(_calendar_user(), "evt-key", update, CalOrganizer(email=_OWNER), "cal-shared",
                                 CalOrganizer(email=_COLLEAGUE))

    assert result.calendar_key == "cal-shared"
    assert result.organizer.email == _COLLEAGUE
    assert [a.email for a in result.attendees] == ["guest@example.com"]


def test_update_single_occurrence_moves_the_whole_series():
    """The "this occurrence" scope applies to the content, the calendar change applies to the series."""
    master, _ = _recurring_series()
    master.recurrence_exceptions = []
    source = MemorySource("cal-a").add(master)
    target = MemorySource("cal-b")
    module = _build_module(source, target)
    update = dataclasses.replace(master, title="Only this one", recurrence_id=_dt(2026, 3, 3, 9))

    result = module.update_event(_calendar_user(), "master-key", update, CalOrganizer(email=_OWNER), "cal-b")

    assert result.recurrence_id == _dt(2026, 3, 3, 9)
    assert result.title == "Only this one"
    assert result.calendar_key == "cal-b"
    moved = target.get_series("evt@example.com")
    assert [e.recurrence_id for e in moved] == [None, _dt(2026, 3, 3, 9)]
    assert moved[0].title == "Test"
    assert not source.rows


def test_update_this_and_following_calendar_only_moves_the_intact_series():
    """Only the calendar changes, from the first occurrence: the series must not be truncated."""
    master = _make_event(key="master-key", recurrence_rule=CalRecurrenceRule(frequency=RecurrenceFrequency.DAILY, count=5))
    source = MemorySource("cal-a").add(master)
    target = MemorySource("cal-b")
    module = _build_module(source, target)
    update = dataclasses.replace(master, recurrence_id=master.date_start, recurrence_range="THISANDFUTURE")

    result = module.update_event(_calendar_user(), "master-key", update, CalOrganizer(email=_OWNER), "cal-b")

    assert result.calendar_key == "cal-b"
    assert result.recurrence_rule.count == 5
    assert result.recurrence_rule.until is None
    assert [e.uid for e in target.rows.values()] == ["evt@example.com"]


def test_update_this_and_following_from_a_middle_occurrence_calendar_only_does_not_split():
    master = _make_event(key="master-key", recurrence_rule=CalRecurrenceRule(frequency=RecurrenceFrequency.DAILY, count=5))
    source = MemorySource("cal-a").add(master)
    target = MemorySource("cal-b")
    module = _build_module(source, target)
    # The form sends the clicked occurrence's dates.
    update = dataclasses.replace(
        master, recurrence_id=_dt(2026, 3, 3, 9), recurrence_range="THISANDFUTURE",
        date_start=_dt(2026, 3, 3, 9), date_end=_dt(2026, 3, 3, 10),
    )

    result = module.update_event(_calendar_user(), "master-key", update, CalOrganizer(email=_OWNER), "cal-b")

    assert result.uid == "evt@example.com"
    assert result.date_start == _dt(2026, 3, 1, 9)
    assert result.recurrence_rule.count == 5
    assert len(target.rows) == 1


def test_update_invitation_personal_fields_then_moves():
    invitation = _make_event(organizer=CalOrganizer(email="boss@example.com"),
                             attendees=[CalAttendee(email=_OWNER)])
    source = MemorySource("cal-a").add(invitation)
    target = MemorySource("cal-b")
    module = _build_module(source, target)

    result = module.update_event(_calendar_user(), "evt-key", dataclasses.replace(invitation),
                                 CalOrganizer(email=_OWNER), "cal-b")

    assert result.calendar_key == "cal-b"
    assert result.organizer.email == "boss@example.com"
