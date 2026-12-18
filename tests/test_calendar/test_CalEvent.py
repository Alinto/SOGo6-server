"""Unit tests for CalEvent model."""
import dataclasses
from datetime import datetime, timedelta, timezone

import pytest

from app.module.calendar.CalendarConst import (DEFAULT_REMINDER_MINUTES, MAX_EVENT_ALL_DAY_DURATION_HOURS,
                                               MAX_EVENT_DURATION_HOURS)
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalEventFile import CalEventFile
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
from app.module.calendar.model.CalReminder import CalReminder
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.model.enums.EventVisibility import EventVisibility
from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.module.calendar.model.enums.ReminderMethod import ReminderMethod
from app.utils import errors as err
from app.utils.exceptions import RequestException

_UTC = timezone.utc


def _dt(year, month, day, hour=0):
    return datetime(year, month, day, hour, tzinfo=_UTC)


def _make_event(**kwargs):
    defaults = dict(
        uid="evt@example.com",
        title="Test",
        date_start=_dt(2026, 6, 1, 9),
        date_end=_dt(2026, 6, 1, 10),
    )
    defaults.update(kwargs)
    return CalEvent(**defaults)


# ========== validate ==========

def test_validate_ok():
    event = _make_event()
    event.validate()


def test_validate_exact_max_duration():
    event = _make_event(
        date_start=_dt(2026, 6, 1, 0),
        date_end=_dt(2026, 6, 1, 0) + timedelta(hours=MAX_EVENT_DURATION_HOURS),
    )
    event.validate()


def test_validate_exceeds_max_duration():
    event = _make_event(
        date_start=_dt(2026, 6, 1, 0),
        date_end=_dt(2026, 6, 1, 0) + timedelta(hours=MAX_EVENT_DURATION_HOURS, minutes=1),
    )
    with pytest.raises(RequestException):
        event.validate()


@pytest.mark.parametrize("length, refused", [(512, False), (513, True)])
def test_validate_uid_too_long(length, refused):
    event = _make_event(uid="u" * length)
    if not refused:
        event.validate()
        return
    with pytest.raises(RequestException) as exc_info:
        event.validate()
    assert exc_info.value.error == err.ERROR_CALENDAR_JSON_PARSE_FAILED


def test_validate_all_day_within_cap():
    event = _make_event(
        all_day=True,
        date_start=_dt(2026, 6, 1),
        date_end=_dt(2026, 6, 5),
    )
    event.validate()


def test_validate_all_day_exact_max_duration():
    event = _make_event(
        all_day=True,
        date_start=_dt(2026, 6, 1),
        date_end=_dt(2026, 6, 1) + timedelta(hours=MAX_EVENT_ALL_DAY_DURATION_HOURS),
    )
    event.validate()


def test_validate_all_day_exceeds_max_duration():
    event = _make_event(
        all_day=True,
        date_start=_dt(2026, 6, 1),
        date_end=_dt(2026, 6, 1) + timedelta(hours=MAX_EVENT_ALL_DAY_DURATION_HOURS, minutes=1),
    )
    with pytest.raises(RequestException):
        event.validate()


def test_validate_timed_event_over_several_days():
    """A seminar from Monday 9:00 to Wednesday 17:00 is a valid event."""
    event = _make_event(date_start=_dt(2026, 6, 1, 9), date_end=_dt(2026, 6, 3, 17))
    event.validate()


def test_validate_no_dates():
    event = _make_event(date_start=None, date_end=None)
    event.validate()


def test_validate_end_before_start():
    event = _make_event(date_end=_dt(2026, 6, 1, 8))
    with pytest.raises(RequestException) as exc_info:
        event.validate()
    assert exc_info.value.error == err.ERROR_CALENDAR_END_BEFORE_START


def test_validate_end_at_start():
    _make_event(date_end=_dt(2026, 6, 1, 9)).validate()


def test_validate_task_without_duration_limit():
    _make_event(component_type=ComponentType.TASK, date_end=_dt(2026, 6, 4, 9)).validate()


# ========== is_organized_by ==========

def test_is_organized_by_matches():
    event = _make_event(organizer=CalOrganizer(email="bob@example.com"))
    assert event.is_organized_by("bob@example.com") is True
    assert event.is_organized_by("alice@example.com") is False


def test_is_organized_by_ignores_case():
    event = _make_event(organizer=CalOrganizer(email="bob@example.com"))
    assert event.is_organized_by("Bob@Example.com") is True


def test_is_organized_by_false_without_organizer():
    event = _make_event(organizer=None)
    assert event.is_organized_by("bob@example.com") is False


# ========== is_attending ==========

def _att(email, status):
    return CalAttendee(email=email, status=status)


def test_is_attending_personal_event_without_attendees():
    event = _make_event()
    assert event.is_attending("bob@example.com") is True


def test_is_attending_accepted_or_tentative():
    event = _make_event(attendees=[
        _att("acc@example.com", AttendeeStatus.ACCEPTED),
        _att("tent@example.com", AttendeeStatus.TENTATIVE),
    ])
    assert event.is_attending("acc@example.com") is True
    assert event.is_attending("tent@example.com") is True


def test_is_attending_false_for_declined_or_needs_action():
    event = _make_event(attendees=[
        _att("dec@example.com", AttendeeStatus.DECLINED),
        _att("na@example.com", AttendeeStatus.NEEDS_ACTION),
    ])
    assert event.is_attending("dec@example.com") is False
    assert event.is_attending("na@example.com") is False


def test_is_attending_true_for_non_attendee_identity():
    event = _make_event(attendees=[_att("someone@example.com", AttendeeStatus.DECLINED)])
    assert event.is_attending("organizer@example.com") is True


# ========== set_attendance ==========

def test_set_attendance_updates_matching_attendee():
    event = _make_event(attendees=[_att("bob@example.com", AttendeeStatus.NEEDS_ACTION)])
    assert event.set_attendance("bob@example.com", AttendeeStatus.ACCEPTED) is True
    assert event.attendees[0].status == AttendeeStatus.ACCEPTED


def test_set_attendance_returns_false_when_not_an_attendee():
    event = _make_event(attendees=[_att("bob@example.com", AttendeeStatus.NEEDS_ACTION)])
    assert event.set_attendance("someone@example.com", AttendeeStatus.ACCEPTED) is False
    assert event.attendees[0].status == AttendeeStatus.NEEDS_ACTION


def test_set_attendance_ignores_case():
    event = _make_event(attendees=[_att("john.doe@example.com", AttendeeStatus.NEEDS_ACTION)])
    assert event.set_attendance("John.Doe@Example.com", AttendeeStatus.ACCEPTED) is True
    assert event.attendees[0].status == AttendeeStatus.ACCEPTED


# ========== accepts_revision ==========

def test_accepts_revision_refuses_older():
    event = _make_event(sequence=2)
    assert event.accepts_revision(1) is False


def test_accepts_revision_allows_same_or_newer():
    event = _make_event(sequence=2)
    assert event.accepts_revision(2) is True
    assert event.accepts_revision(3) is True


# ========== has_scheduling_changes ==========

def test_has_scheduling_changes_on_move():
    event = _make_event()
    moved = _make_event(date_start=_dt(2026, 6, 2, 9), date_end=_dt(2026, 6, 2, 10))
    assert event.has_scheduling_changes(moved) is True


def test_has_scheduling_changes_false_for_cosmetic_edit():
    event = _make_event(title="Old")
    renamed = _make_event(title="New")
    assert event.has_scheduling_changes(renamed) is False


def test_has_scheduling_changes_false_for_an_occurrence_excluded():
    """RFC 6638 section 3.2.8: excluding an instance reschedules none, reinstating one does."""
    series = _make_event(recurrence_rule=CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY),
                         recurrence_exceptions=[_dt(2026, 6, 8, 9)])
    excluded = dataclasses.replace(series, recurrence_exceptions=[_dt(2026, 6, 8, 9), _dt(2026, 6, 15, 9)])
    assert series.has_scheduling_changes(excluded) is False
    assert excluded.has_scheduling_changes(series) is True


def test_has_scheduling_changes_false_for_a_series_ended_earlier():
    series = _make_event(recurrence_rule=CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY, count=10))
    shortened = dataclasses.replace(
        series, recurrence_rule=CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY, count=4)
    )
    assert series.has_scheduling_changes(shortened) is False
    assert shortened.has_scheduling_changes(series) is True


def test_has_scheduling_changes_when_the_series_starts_or_stops():
    single = _make_event()
    series = dataclasses.replace(single, recurrence_rule=CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY))
    assert single.has_scheduling_changes(series) is True
    assert series.has_scheduling_changes(single) is True


# ========== reset_attendee_responses ==========

def test_reset_attendee_responses_resets_attendees_but_not_organizer():
    event = _make_event(
        organizer=CalOrganizer(email="boss@example.com"),
        attendees=[
            _att("boss@example.com", AttendeeStatus.ACCEPTED),
            _att("bob@example.com", AttendeeStatus.ACCEPTED),
        ],
    )
    event.reset_attendee_responses()
    by_email = {a.email: a for a in event.attendees}
    assert by_email["bob@example.com"].status == AttendeeStatus.NEEDS_ACTION
    assert by_email["bob@example.com"].rsvp is True
    assert by_email["boss@example.com"].status == AttendeeStatus.ACCEPTED


def test_reset_attendee_responses_keeps_the_organizer_listed_in_another_case():
    event = _make_event(
        organizer=CalOrganizer(email="Boss@Example.com"),
        attendees=[_att("boss@example.com", AttendeeStatus.ACCEPTED)],
    )
    event.reset_attendee_responses()
    assert event.attendees[0].status == AttendeeStatus.ACCEPTED


def test_with_attendees_of_lists_once_an_attendee_written_in_another_case():
    series = _make_event(attendees=[_att("bob@example.com", AttendeeStatus.ACCEPTED)])
    occurrence = _make_event(
        recurrence_id=_dt(2026, 6, 8, 9),
        attendees=[_att("Bob@Example.com", AttendeeStatus.ACCEPTED), _att("eve@example.com", AttendeeStatus.ACCEPTED)],
    )
    assert [a.email for a in series.with_attendees_of([occurrence]).attendees] == ["bob@example.com", "eve@example.com"]


# ========== apply_defaults - calendar-level defaults ==========

def test_apply_defaults_visibility_uses_calendar_default():
    event = _make_event()
    event.apply_defaults(default_visibility=EventVisibility.PRIVATE)
    assert event.visibility == EventVisibility.PRIVATE


def test_apply_defaults_visibility_global_fallback_public():
    event = _make_event()
    event.apply_defaults()
    assert event.visibility == EventVisibility.PUBLIC


def test_apply_defaults_visibility_keeps_explicit_value():
    event = _make_event(visibility=EventVisibility.CONFIDENTIAL)
    event.apply_defaults(default_visibility=EventVisibility.PRIVATE)
    assert event.visibility == EventVisibility.CONFIDENTIAL


def test_apply_defaults_duration_fills_missing_end():
    event = _make_event(date_start=_dt(2026, 6, 1, 9), date_end=None)
    event.apply_defaults(default_duration_min=30)
    assert event.date_end == _dt(2026, 6, 1, 9) + timedelta(minutes=30)


def test_apply_defaults_duration_skips_when_end_present():
    event = _make_event(date_start=_dt(2026, 6, 1, 9), date_end=_dt(2026, 6, 1, 10))
    event.apply_defaults(default_duration_min=30)
    assert event.date_end == _dt(2026, 6, 1, 10)


def test_apply_defaults_duration_skips_all_day():
    event = _make_event(date_start=_dt(2026, 6, 1), date_end=None, all_day=True)
    event.apply_defaults(default_duration_min=30)
    assert event.date_end is None


def test_apply_defaults_duration_skips_task():
    event = _make_event(date_start=_dt(2026, 6, 1, 9), date_end=None, component_type=ComponentType.TASK)
    event.apply_defaults(default_duration_min=30)
    assert event.date_end is None


# ========== resolve_reminder_offsets ==========

def test_resolve_reminder_offsets_uses_calendar_default():
    event = _make_event(reminders=[CalReminder(method=ReminderMethod.POPUP)])
    event.resolve_reminder_offsets(20)
    assert event.reminders[0].minutes_before == 20


def test_resolve_reminder_offsets_global_fallback():
    event = _make_event(reminders=[CalReminder(method=ReminderMethod.POPUP)])
    event.resolve_reminder_offsets(None)
    assert event.reminders[0].minutes_before == DEFAULT_REMINDER_MINUTES


def test_resolve_reminder_offsets_keeps_explicit_offset():
    event = _make_event(reminders=[CalReminder(method=ReminderMethod.POPUP, minutes_before=5)])
    event.resolve_reminder_offsets(20)
    assert event.reminders[0].minutes_before == 5


# ========== normalize_all_day ==========

def test_normalize_all_day_advances_zero_duration_end():
    start = _dt(2026, 4, 28)
    event = _make_event(all_day=True, date_start=start, date_end=start)
    event.normalize_all_day()
    assert event.date_end == _dt(2026, 4, 29)


def test_normalize_all_day_on_the_last_day():
    # The day after the last day of the calendar does not exist: the end is the end of this day
    start = _dt(9999, 12, 31)
    event = _make_event(all_day=True, date_start=start, date_end=start)
    event.normalize_all_day()
    assert event.date_end == datetime(9999, 12, 31, 23, 59, 59, tzinfo=_UTC)


def test_normalize_all_day_leaves_valid_end_untouched():
    event = _make_event(all_day=True, date_start=_dt(2026, 4, 28), date_end=_dt(2026, 4, 30))
    event.normalize_all_day()
    assert event.date_end == _dt(2026, 4, 30)


def test_normalize_all_day_ignores_timed_event():
    start = _dt(2026, 4, 28, 9)
    event = _make_event(all_day=False, date_start=start, date_end=start)
    event.normalize_all_day()
    assert event.date_end == start


def test_normalize_all_day_keeps_due_date_of_task():
    start = _dt(2026, 4, 28)
    task = _make_event(component_type=ComponentType.TASK, all_day=True, date_start=start, date_end=start)
    task.normalize_all_day()
    assert task.date_end == start


# ========== overlaps ==========

@pytest.mark.parametrize(
    "date_start, date_end, component_type, overlaps",
    [
        ((11, 9, 23), (11, 10, 0), ComponentType.EVENT, False),
        ((11, 10, 9), (11, 10, 10), ComponentType.EVENT, True),
        ((11, 11, 0), (11, 11, 1), ComponentType.EVENT, False),
        ((11, 10, 0), (11, 10, 0), ComponentType.EVENT, True),
        ((11, 9, 9), None, ComponentType.TASK, False),
        ((11, 10, 9), None, ComponentType.TASK, True),
        ((11, 1, 9), (11, 10, 0), ComponentType.TASK, False),
        ((11, 1, 9), (11, 10, 9), ComponentType.TASK, True),
    ],
)
def test_overlaps_as_rfc_4791(date_start, date_end, component_type, overlaps):
    event = _make_event(
        component_type=component_type,
        date_start=datetime(2026, *date_start, tzinfo=_UTC),
        date_end=datetime(2026, *date_end, tzinfo=_UTC) if date_end else None,
    )
    assert event.overlaps(start=_dt(2026, 11, 10), end=_dt(2026, 11, 11)) is overlaps


@pytest.mark.parametrize("start, end", [(None, _dt(2026, 11, 11)), (_dt(2026, 11, 10), None), (None, None)])
def test_overlaps_open_range(start, end):
    event = _make_event(date_start=_dt(2026, 11, 10, 9), date_end=_dt(2026, 11, 10, 10))
    assert event.overlaps(start=start, end=end)


# ========== Tests for participation_for ==========

BOB = frozenset({"bob@example.org", "b.alias@example.org"})


def test_participation_for_organizer():
    event = _make_event(organizer=CalOrganizer(email="Bob@Example.org"))
    assert event.participation_for(BOB) == AttendeeStatus.ACCEPTED


def test_participation_for_attendee():
    event = _make_event(attendees=[CalAttendee(email="bob@example.org", status=AttendeeStatus.TENTATIVE)])
    assert event.participation_for(BOB) == AttendeeStatus.TENTATIVE


def test_participation_for_alias():
    event = _make_event(attendees=[CalAttendee(email="B.Alias@example.org", status=AttendeeStatus.DECLINED)])
    assert event.participation_for(BOB) == AttendeeStatus.DECLINED


def test_participation_for_stranger():
    event = _make_event(
        organizer=CalOrganizer(email="alice@example.org"),
        attendees=[CalAttendee(email="carol@example.org", status=AttendeeStatus.ACCEPTED)],
    )
    assert event.participation_for(BOB) is None


def test_participation_for_no_address():
    event = _make_event(organizer=CalOrganizer(email="bob@example.org"))
    assert event.participation_for(frozenset()) is None


# ========== files ==========

def test_files_propagated_to_attendee_copy():
    master = _make_event(files=[CalEventFile(key="k1", filename="a.pdf", mime_type="application/pdf", size=3)])
    copy = _make_event()
    copy.apply_propagatable_fields(master)
    assert copy.files == master.files


def test_organizer_content_keeps_files():
    stored = _make_event(files=[CalEventFile(key="k1", filename="a.pdf", mime_type="application/pdf", size=3)])
    parsed = _make_event(title="Moved")
    stored.apply_organizer_content(parsed)
    assert stored.title == "Moved"
    assert [f.key for f in stored.files] == ["k1"]


# ========== files_within ==========


def _file(key, size):
    return CalEventFile(key=key, filename=f"{key}.txt", mime_type="text/plain", size=size)


def test_files_within_skips_one_too_big():
    """A file the limit no longer holds is left out, a smaller one after it still fits."""
    event = CalEvent(files=[_file("a", 3), _file("b", 5), _file("c", 2)])
    assert [file.key for file in event.files_within(6)] == ["a", "c"]


def test_files_within_without_limit():
    event = CalEvent(files=[_file("a", 3), _file("b", 5)])
    assert [file.key for file in event.files_within(None)] == ["a", "b"]


_PROPOSED = datetime(2037, 6, 1, 11, tzinfo=_UTC)


def test_set_attendance_sets_and_clears_proposal():
    event = _make_event(attendees=[CalAttendee(email="bob@example.com")])
    event.set_attendance("bob@example.com", AttendeeStatus.TENTATIVE, proposed_date_start=_PROPOSED)
    assert event.proposed_start_for("bob@example.com") == _PROPOSED
    # A new answer without proposal replaces the previous one
    event.set_attendance("bob@example.com", AttendeeStatus.ACCEPTED)
    assert event.proposed_start_for("bob@example.com") is None


def test_reset_attendee_responses_clears_proposals():
    event = _make_event(
        organizer=CalOrganizer(email="alice@example.com"),
        attendees=[CalAttendee(email="bob@example.com", proposed_date_start=_PROPOSED)],
    )
    event.reset_attendee_responses()
    assert event.proposed_start_for("bob@example.com") is None


def test_has_revision_changes_ignores_proposals():
    """The client of the organizer writing the event back without the proposal of an attendee makes no new revision."""
    stored = _make_event(attendees=[CalAttendee(email="bob@example.com", proposed_date_start=_PROPOSED)])
    written = _make_event(attendees=[CalAttendee(email="bob@example.com")])
    assert not stored.has_revision_changes(written)
