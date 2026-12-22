"""Unit tests for CalendarSourceDb behaviour that is not a thin pass-through to the repository.

Focused on _upsert_reminder_if_relevant - the future-occurrence filter that keeps
sogo_calendar_reminders free of triggers that can never fire.
"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
from app.module.calendar.model.CalReminder import CalReminder
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.module.calendar.model.enums.ReminderMethod import ReminderMethod
from app.module.calendar.source.CalendarSourceDb import CalendarSourceDb
from app.utils import errors as err
from app.utils.exceptions import RequestException

_UTC = timezone.utc


def _dt(year, month, day, hour=0):
    return datetime(year, month, day, hour, tzinfo=_UTC)


def _build_source():
    source = object.__new__(CalendarSourceDb)
    source._calendar = CalCalendar(user_uid="u", name="C", key="cal-k", ctag=0)
    source._repo_reminder = MagicMock()
    return source


def _event(date_start, date_end, **kwargs):
    return CalEvent(uid="e@x", title="T", key="e-k", date_start=date_start, date_end=date_end, **kwargs)


# ========== propagate_partstat_to_copies ==========

def test_propagate_partstat_of_occurrence_does_not_touch_master():
    """Accepting a single occurrence must mirror only to the matching detached occurrence, not masters."""
    source = _build_source()
    source._repo_event = MagicMock()
    # The series of the other calendar is read with the occurrence, which none of them detached
    master = _event(_dt(2026, 6, 25, 8), _dt(2026, 6, 25, 9), calendar_key="org-k",
                    attendees=[CalAttendee(email="bob@example.com")])
    source._repo_event.find_all_rows_by_uid.return_value = [master]
    occ = _event(_dt(2026, 6, 25, 8), _dt(2026, 6, 25, 9), recurrence_id=_dt(2026, 6, 25, 8),
                 attendees=[CalAttendee(email="bob@example.com", status=AttendeeStatus.ACCEPTED)])
    source.propagate_partstat_to_copies(occ, "bob@example.com", AttendeeStatus.ACCEPTED)
    _, kwargs = source._repo_event.find_all_rows_by_uid.call_args
    assert kwargs["recurrence_id"] == _dt(2026, 6, 25, 8)
    source._repo_event.update.assert_not_called()


def test_propagate_partstat_of_occurrence_detaches_it_for_the_organizer():
    """The organizer holds the series without the occurrence answered: it is detached there to carry the answer.
    A calendar whose series cancelled this slot is left as is."""
    source = _build_source()
    source._repo_event = MagicMock()
    source._repo_calendar = MagicMock()
    weekly = CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY)
    slot = _dt(2026, 6, 25, 8)
    master = _event(_dt(2026, 6, 18, 8), _dt(2026, 6, 18, 9), calendar_key="org-k", recurrence_rule=weekly,
                    attendees=[CalAttendee(email="bob@example.com")])
    cancelled = replace(master, calendar_key="other-k", recurrence_exceptions=[slot])
    # The series of the other calendars, none of which has detached the occurrence
    source._repo_event.find_all_rows_by_uid.return_value = [master, cancelled]
    detached = replace(master, key="occ-k", recurrence_id=slot, recurrence_rule=None,
                       attendees=[CalAttendee(email="bob@example.com")])
    organizer_source = MagicMock()
    organizer_source.get_or_create_occurrence.return_value = detached
    source._source_of = MagicMock(return_value=organizer_source)
    occurrence = _event(slot, _dt(2026, 6, 25, 9), recurrence_id=slot,
                        attendees=[CalAttendee(email="bob@example.com", status=AttendeeStatus.ACCEPTED)])

    source.propagate_partstat_to_copies(occurrence, "bob@example.com", AttendeeStatus.ACCEPTED)

    source._source_of.assert_called_once_with("org-k")
    organizer_source.get_or_create_occurrence.assert_called_once_with(master, slot)
    assert detached.attendees[0].status == AttendeeStatus.ACCEPTED
    assert source._repo_event.update.call_args[0][0] is detached


def test_propagate_partstat_of_occurrence_detached_already():
    """The rows read hold the series and the occurrence answered: only the occurrence is written, none detached."""
    source = _build_source()
    source._repo_event = MagicMock()
    source._repo_calendar = MagicMock()
    weekly = CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY)
    slot = _dt(2026, 6, 25, 8)
    master = _event(_dt(2026, 6, 18, 8), _dt(2026, 6, 18, 9), calendar_key="org-k", recurrence_rule=weekly,
                    attendees=[CalAttendee(email="bob@example.com")])
    detached = replace(master, key="occ-k", recurrence_id=slot, recurrence_rule=None,
                       attendees=[CalAttendee(email="bob@example.com")])
    source._repo_event.find_all_rows_by_uid.return_value = [master, detached]
    source._source_of = MagicMock()
    occurrence = _event(slot, _dt(2026, 6, 25, 9), recurrence_id=slot,
                        attendees=[CalAttendee(email="bob@example.com", status=AttendeeStatus.ACCEPTED)])

    source.propagate_partstat_to_copies(occurrence, "bob@example.com", AttendeeStatus.ACCEPTED)

    source._source_of.assert_not_called()
    assert [call.args[0].key for call in source._repo_event.update.call_args_list] == ["occ-k"]


def test_propagate_partstat_of_occurrence_not_generated_by_the_series():
    """A date the series of the other calendar does not give is never detached there."""
    source = _build_source()
    source._repo_event = MagicMock()
    source._repo_calendar = MagicMock()
    weekly = CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY)
    master = _event(_dt(2026, 6, 18, 8), _dt(2026, 6, 18, 9), calendar_key="org-k", recurrence_rule=weekly,
                    attendees=[CalAttendee(email="bob@example.com")])

    source._repo_event.find_all_rows_by_uid.return_value = [master]
    source._source_of = MagicMock()
    slot = _dt(2026, 6, 26, 8)
    occurrence = _event(slot, _dt(2026, 6, 26, 9), recurrence_id=slot,
                        attendees=[CalAttendee(email="bob@example.com", status=AttendeeStatus.ACCEPTED)])
    source.propagate_partstat_to_copies(occurrence, "bob@example.com", AttendeeStatus.ACCEPTED)
    source._source_of.assert_not_called()


def test_source_of_a_subscribed_calendar():
    """A calendar subscribed to a feed is read only: no source to write in it."""
    source = _build_source()
    source._db = MagicMock()
    source._repo_calendar = MagicMock()
    source._repo_calendar.find_by_key_only.return_value = CalCalendar(
        user_uid="u", name="Feed", key="feed-k", source_type=CalendarSourceType.ICS
    )
    assert source._source_of("feed-k") is None


def test_propagate_partstat_of_series_reaches_occurrences_not_answered_apart():
    source = _build_source()
    source._repo_event = MagicMock()
    source._repo_calendar = MagicMock()
    copy = _event(_dt(2026, 6, 18, 8), _dt(2026, 6, 18, 9), calendar_key="org-k",
                  attendees=[CalAttendee(email="bob@example.com")])
    pending = replace(copy, key="pending-k", recurrence_id=_dt(2026, 6, 25, 8),
                      attendees=[CalAttendee(email="bob@example.com")])
    declined = replace(copy, key="declined-k", recurrence_id=_dt(2026, 7, 2, 8),
                       attendees=[CalAttendee(email="bob@example.com", status=AttendeeStatus.DECLINED)])
    source._repo_event.find_all_rows_by_uid.return_value = [copy, pending, declined]
    series = _event(_dt(2026, 6, 18, 8), _dt(2026, 6, 18, 9),
                    attendees=[CalAttendee(email="bob@example.com", status=AttendeeStatus.ACCEPTED)])

    source.propagate_partstat_to_copies(series, "bob@example.com", AttendeeStatus.ACCEPTED)

    assert pending.attendance_status_for("bob@example.com") == AttendeeStatus.ACCEPTED
    assert declined.attendance_status_for("bob@example.com") == AttendeeStatus.DECLINED


def test_propagate_partstat_reads_the_rows_of_the_uid_once():
    """An answer to the series reads the rows of the UID once, the detached occurrences of each copy with them."""
    source = _build_source()
    source._repo_event = MagicMock()
    source._repo_calendar = MagicMock()
    copy = _event(_dt(2026, 6, 18, 8), _dt(2026, 6, 18, 9), calendar_key="org-k",
                  attendees=[CalAttendee(email="bob@example.com")])
    pending = replace(copy, key="pending-k", recurrence_id=_dt(2026, 6, 25, 8),
                      attendees=[CalAttendee(email="bob@example.com")])
    # An occurrence of another calendar, which holds no copy of the series
    elsewhere = replace(pending, key="elsewhere-k", calendar_key="alice-k",
                        attendees=[CalAttendee(email="bob@example.com")])
    source._repo_event.find_all_rows_by_uid.return_value = [copy, pending, elsewhere]
    series = _event(_dt(2026, 6, 18, 8), _dt(2026, 6, 18, 9),
                    attendees=[CalAttendee(email="bob@example.com", status=AttendeeStatus.ACCEPTED)])

    source.propagate_partstat_to_copies(series, "bob@example.com", AttendeeStatus.ACCEPTED)

    source._repo_event.find_all_rows_by_uid.assert_called_once_with(
        "e@x", exclude_calendar_key="cal-k", recurrence_id=None
    )
    source._repo_event.find_detached_occurrences.assert_not_called()
    assert [call.args[0].key for call in source._repo_event.update.call_args_list] == ["e-k", "pending-k"]


def test_propagate_partstat_carries_the_reply_couple():
    """The copies must record the same reply couple as the origin row, or they would accept a replay it refused."""
    source = _build_source()
    source._repo_event = MagicMock()
    source._repo_calendar = MagicMock()
    copy = _event(_dt(2026, 6, 25, 8), _dt(2026, 6, 25, 9), calendar_key="org-k",
                  attendees=[CalAttendee(email="bob@example.com", status=AttendeeStatus.NEEDS_ACTION)])
    source._repo_event.find_all_rows_by_uid.return_value = [copy]
    origin_att = CalAttendee(email="bob@example.com", status=AttendeeStatus.ACCEPTED,
                             reply_sequence=1, reply_dtstamp=_dt(2026, 6, 25, 10))
    origin = _event(_dt(2026, 6, 25, 8), _dt(2026, 6, 25, 9), attendees=[origin_att])

    source.propagate_partstat_to_copies(origin, "bob@example.com", AttendeeStatus.ACCEPTED)

    assert copy.attendees[0].status == AttendeeStatus.ACCEPTED
    assert copy.attendees[0].reply_sequence == 1
    assert copy.attendees[0].reply_dtstamp == _dt(2026, 6, 25, 10)


def test_propagate_partstat_bumps_the_ctag_of_the_calendars_updated():
    """A client comparing the ctag of the organizer's calendar must see the response of an attendee."""
    source = _build_source()
    source._repo_event = MagicMock()
    source._repo_event.update.side_effect = [None, None, RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)]
    source._repo_calendar = MagicMock()
    attendees = [CalAttendee(email="bob@example.com", status=AttendeeStatus.NEEDS_ACTION)]
    master = _event(_dt(2026, 6, 25, 8), _dt(2026, 6, 25, 9), calendar_key="org-k", attendees=attendees)
    occurrence = _event(_dt(2026, 6, 25, 8), _dt(2026, 6, 25, 9), calendar_key="org-k", attendees=attendees)
    failed = _event(_dt(2026, 6, 25, 8), _dt(2026, 6, 25, 9), calendar_key="bob-k", attendees=attendees)
    source._repo_event.find_all_rows_by_uid.return_value = [master, occurrence, failed]

    source.propagate_partstat_to_copies(master, "bob@example.com", AttendeeStatus.ACCEPTED)

    assert [call.args[0] for call in source._repo_calendar.increment_ctag.call_args_list] == ["org-k"]


def test_propagate_partstat_of_master_targets_masters():
    """Accepting the whole series targets the master copies (recurrence_id None)."""
    source = _build_source()
    source._repo_event = MagicMock()
    source._repo_event.find_all_rows_by_uid.return_value = []
    master = _event(_dt(2026, 6, 25, 8), _dt(2026, 6, 25, 9),
                    attendees=[CalAttendee(email="bob@example.com", status=AttendeeStatus.ACCEPTED)])
    source.propagate_partstat_to_copies(master, "bob@example.com", AttendeeStatus.ACCEPTED)
    _, kwargs = source._repo_event.find_all_rows_by_uid.call_args
    assert kwargs["recurrence_id"] is None


def test_propagate_partstat_bumps_once_the_ctag_of_the_calendars_written():
    """Each row changed is written, the ctag of its calendar incremented once, not the one of a row it fails to
    write."""
    source = _build_source()
    source._repo_event = MagicMock()
    source._repo_event.update.side_effect = [None, None, RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)]
    source._repo_calendar = MagicMock()

    def row(calendar_key):
        return _event(_dt(2026, 6, 25, 8), _dt(2026, 6, 25, 9), calendar_key=calendar_key,
                      attendees=[CalAttendee(email="bob@example.com", status=AttendeeStatus.NEEDS_ACTION)])

    source._repo_event.find_all_rows_by_uid.return_value = [row("org-k"), row("org-k"), row("bob-k")]

    source.propagate_partstat_to_copies(row("cal-k"), "bob@example.com", AttendeeStatus.ACCEPTED)

    assert source._repo_event.update.call_count == 3
    assert [call.args[0] for call in source._repo_calendar.increment_ctag.call_args_list] == ["org-k"]


def test_propagate_partstat_leaves_the_rows_without_the_attendee():
    """A row of the UID that does not invite the attendee, as an event of someone else given the same UID, is never
    written."""
    source = _build_source()
    source._repo_event = MagicMock()
    source._repo_calendar = MagicMock()
    stranger = _event(_dt(2026, 6, 18, 8), _dt(2026, 6, 18, 9), calendar_key="other-k",
                      attendees=[CalAttendee(email="alice@example.com")])
    source._repo_event.find_all_rows_by_uid.return_value = [stranger]
    answered = CalAttendee(email="bob@example.com", status=AttendeeStatus.ACCEPTED)

    source.propagate_partstat_to_copies(replace(stranger, calendar_key="cal-k", attendees=[answered]),
                                        "bob@example.com", AttendeeStatus.ACCEPTED)

    source._repo_event.update.assert_not_called()
    source._repo_calendar.increment_ctag.assert_not_called()


def test_propagate_partstat_of_occurrence_not_detached_in_a_series_without_the_attendee():
    source = _build_source()
    source._repo_event = MagicMock()
    weekly = CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY)
    stranger = _event(_dt(2026, 6, 18, 8), _dt(2026, 6, 18, 9), calendar_key="other-k", recurrence_rule=weekly,
                      attendees=[CalAttendee(email="alice@example.com")])

    source._repo_event.find_all_rows_by_uid.return_value = [stranger]
    source._source_of = MagicMock(return_value=None)
    slot = _dt(2026, 6, 25, 8)
    occurrence = _event(slot, _dt(2026, 6, 25, 9), recurrence_id=slot,
                        attendees=[CalAttendee(email="bob@example.com", status=AttendeeStatus.ACCEPTED)])

    source.propagate_partstat_to_copies(occurrence, "bob@example.com", AttendeeStatus.ACCEPTED)

    source._source_of.assert_not_called()


def test_propagate_partstat_leaves_the_rows_unchanged():
    """A copy already holding the answer, with its reply couple, is not written again: its tag would change for
    nothing."""
    source = _build_source()
    source._repo_event = MagicMock()
    source._repo_calendar = MagicMock()
    answer = CalAttendee(email="bob@example.com", status=AttendeeStatus.ACCEPTED,
                         reply_sequence=1, reply_dtstamp=_dt(2026, 6, 25, 10))
    copy = _event(_dt(2026, 6, 25, 8), _dt(2026, 6, 25, 9), calendar_key="org-k", attendees=[replace(answer)])
    source._repo_event.find_all_rows_by_uid.return_value = [copy]

    source.propagate_partstat_to_copies(
        _event(_dt(2026, 6, 25, 8), _dt(2026, 6, 25, 9), attendees=[replace(answer)]),
        "bob@example.com", AttendeeStatus.ACCEPTED,
    )

    source._repo_event.update.assert_not_called()
    source._repo_calendar.increment_ctag.assert_not_called()


# ========== listing of object names ==========

def test_fetch_tasks_of_object_names():
    source = _build_source()
    source._repo_event = MagicMock()
    source._repo_event.find_by_calendar.return_value = []
    source.get_all_tasks(expand=False, object_names=["e.ics"])
    kwargs = source._repo_event.find_by_calendar.call_args.kwargs
    assert (kwargs["component_type"], kwargs["object_names"]) == (ComponentType.TASK, ["e.ics"])


# ========== insert_event ==========

def _insert(event, master=None):
    source = _build_source()
    source._repo_event = MagicMock()
    source._repo_event.insert.side_effect = lambda row, *args: row
    source._repo_event.find_master_by_uid.return_value = master
    source._repo_calendar = MagicMock()
    source.insert_event(event)
    return source._repo_event.insert.call_args.args[0]


def test_insert_event_named_after_its_uid():
    assert _insert(_event(_dt(2026, 6, 25, 8), _dt(2026, 6, 25, 9))).object_name == "e@x.ics"


def test_insert_event_keeps_the_name_given():
    event = _event(_dt(2026, 6, 25, 8), _dt(2026, 6, 25, 9), object_name="Meeting.ics")
    assert _insert(event).object_name == "Meeting.ics"


def test_insert_all_day_on_the_last_day():
    start = _dt(9999, 12, 31)
    inserted = _insert(_event(start, start, all_day=True))
    assert inserted.date_end == datetime(9999, 12, 31, 23, 59, 59, tzinfo=_UTC)


def test_insert_detached_occurrence_named_as_its_master():
    weekly = CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY)
    master = _event(_dt(2026, 6, 18, 8), _dt(2026, 6, 18, 9), object_name="Meeting.ics", recurrence_rule=weekly)
    occurrence = _event(_dt(2026, 6, 25, 10), _dt(2026, 6, 25, 11), recurrence_id=_dt(2026, 6, 25, 8))
    assert _insert(occurrence, master=master).object_name == "Meeting.ics"


# ========== realign_detached_occurrences ==========

def test_realign_detached_occurrences_resets_attendee_responses():
    source = _build_source()
    source._repo_event = MagicMock()
    occ = _event(_dt(2026, 6, 3, 9), _dt(2026, 6, 3, 10),
                 recurrence_id=_dt(2026, 6, 3, 9),
                 organizer=CalOrganizer(email="boss@example.com"),
                 attendees=[CalAttendee(email="bob@example.com", status=AttendeeStatus.ACCEPTED)])
    source._repo_event.find_detached_occurrences.return_value = [occ]
    source.realign_detached_occurrences(uid="e@x", old_start=_dt(2026, 6, 1, 9), new_start=_dt(2026, 6, 2, 9))
    assert occ.attendees[0].status == AttendeeStatus.NEEDS_ACTION
    source._repo_event.update.assert_called_once()


def test_move_detached_slots_keeps_times_and_answers():
    """The writer of a series moved gives the times of the occurrences it keeps: their slots alone follow it."""
    source = _build_source()
    source._repo_event = MagicMock()
    occ = _event(_dt(2026, 6, 3, 11), _dt(2026, 6, 3, 12),
                 recurrence_id=_dt(2026, 6, 3, 9),
                 organizer=CalOrganizer(email="boss@example.com"),
                 attendees=[CalAttendee(email="bob@example.com", status=AttendeeStatus.ACCEPTED)])
    source._repo_event.find_detached_occurrences.return_value = [occ]
    source.move_detached_slots(uid="e@x", old_start=_dt(2026, 6, 1, 9), new_start=_dt(2026, 6, 1, 10))
    assert (occ.recurrence_id, occ.date_start, occ.attendees[0].status) == (
        _dt(2026, 6, 3, 10), _dt(2026, 6, 3, 11), AttendeeStatus.ACCEPTED
    )
    source._repo_event.update.assert_called_once()


# ========== split_event ==========

def test_split_event_is_a_new_revision():
    """The series truncated has a new RRULE: a new revision (RFC 5545 section 3.8.7.4), as written by a DAV client."""
    source = _build_source()
    source._repo_event = MagicMock()
    source._repo_calendar = MagicMock()
    weekly = CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY, count=5)
    source._repo_event.find_master_by_uid.return_value = _event(
        _dt(2026, 6, 4, 8), _dt(2026, 6, 4, 9), recurrence_rule=weekly, sequence=2
    )
    source._repo_event.find_detached_occurrences.return_value = []
    ((truncated, _),) = source.split_event(uid="e@x", until=_dt(2026, 6, 18, 7), from_dt=_dt(2026, 6, 18, 8))
    assert truncated.sequence == 3


# ========== _prepare_for_persistence - normalization + reminder resolution ==========

def test_prepare_for_persistence_normalizes_all_day():
    source = _build_source()
    start = _dt(2026, 4, 28)
    evt = _event(start, start, all_day=True)
    source._prepare_for_persistence(evt)
    assert evt.date_end == _dt(2026, 4, 29)


def test_prepare_for_persistence_resolves_reminder_from_calendar_default():
    source = _build_source()
    source._calendar.default_alarm_duration_min = 25
    evt = _event(_dt(2026, 4, 28, 9), _dt(2026, 4, 28, 10),
                 reminders=[CalReminder(method=ReminderMethod.POPUP)])
    source._prepare_for_persistence(evt)
    assert evt.reminders[0].minutes_before == 25


def test_upsert_relevant_when_non_recurring_future():
    source = _build_source()
    future = datetime.now(_UTC) + timedelta(days=7)
    source._upsert_reminder_if_relevant(_event(future, future + timedelta(hours=1)))
    source._repo_reminder.upsert.assert_called_once()
    source._repo_reminder.delete.assert_not_called()


def test_upsert_skipped_when_non_recurring_past():
    source = _build_source()
    past = datetime.now(_UTC) - timedelta(days=7)
    source._upsert_reminder_if_relevant(_event(past, past + timedelta(hours=1)))
    source._repo_reminder.upsert.assert_not_called()
    source._repo_reminder.delete.assert_called_once_with("e-k")


def test_upsert_relevant_when_task_without_due_date_starts_later():
    source = _build_source()
    future = datetime.now(_UTC) + timedelta(days=7)
    source._upsert_reminder_if_relevant(_event(future, None, component_type=ComponentType.TASK))
    source._repo_reminder.upsert.assert_called_once()


def test_upsert_relevant_when_recurring_unbounded():
    source = _build_source()
    past = datetime.now(_UTC) - timedelta(days=365)
    rule = CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY)  # no UNTIL/COUNT -> unbounded
    source._upsert_reminder_if_relevant(_event(past, past + timedelta(hours=1), recurrence_rule=rule))
    source._repo_reminder.upsert.assert_called_once()


def test_upsert_skipped_when_recurring_ended_in_the_past():
    source = _build_source()
    past = datetime.now(_UTC) - timedelta(days=365)
    rule = CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY, count=3)  # 3 weeks after past -> still past
    source._upsert_reminder_if_relevant(_event(past, past + timedelta(hours=1), recurrence_rule=rule))
    source._repo_reminder.upsert.assert_not_called()
    source._repo_reminder.delete.assert_called_once_with("e-k")


def test_upsert_skipped_when_date_start_missing():
    source = _build_source()
    evt = CalEvent(uid="e@x", title="T", key="e-k")
    source._upsert_reminder_if_relevant(evt)
    source._repo_reminder.upsert.assert_not_called()
    source._repo_reminder.delete.assert_called_once_with("e-k")


def test_propagate_partstat_carries_proposal():
    """The organizer reads on its event the start its attendee proposes."""
    source = _build_source()
    source._repo_event = MagicMock()
    source._repo_calendar = MagicMock()
    copy = _event(_dt(2026, 6, 25, 8), _dt(2026, 6, 25, 9), calendar_key="org-k",
                  attendees=[CalAttendee(email="bob@example.com")])
    source._repo_event.find_all_rows_by_uid.return_value = [copy]
    origin_att = CalAttendee(email="bob@example.com", status=AttendeeStatus.TENTATIVE, reply_sequence=0,
                             reply_dtstamp=_dt(2026, 6, 25, 7), proposed_date_start=_dt(2026, 6, 25, 10))
    origin = _event(_dt(2026, 6, 25, 8), _dt(2026, 6, 25, 9), attendees=[origin_att])

    source.propagate_partstat_to_copies(origin, "bob@example.com", AttendeeStatus.TENTATIVE)

    assert copy.attendees[0].proposed_date_start == _dt(2026, 6, 25, 10)


def test_get_or_create_occurrence_without_proposals():
    """The start an attendee proposes for a series is not the one of an occurrence detached from it."""
    source = _build_source()
    source.get_event_by_recurrence_id = lambda uid, recurrence_id: None
    source.insert_event = lambda event: event
    master = _event(_dt(2026, 6, 25, 8), _dt(2026, 6, 25, 9),
                    attendees=[CalAttendee(email="bob@example.com", proposed_date_start=_dt(2026, 6, 25, 10))])
    occurrence = source.get_or_create_occurrence(master, _dt(2026, 6, 26, 8))
    assert occurrence.proposed_start_for("bob@example.com") is None
    assert master.proposed_start_for("bob@example.com") == _dt(2026, 6, 25, 10)


def test_propagate_partstat_proposal_alone_leaves_the_occurrences():
    """The answer of the series unchanged, its occurrences answered with it are not written again."""
    source = _build_source()
    source._repo_event = MagicMock()
    source._repo_calendar = MagicMock()
    copy = _event(_dt(2026, 6, 25, 8), _dt(2026, 6, 25, 9), calendar_key="org-k",
                  attendees=[CalAttendee(email="bob@example.com", status=AttendeeStatus.TENTATIVE)])
    occurrence = replace(copy, key="occ-k", recurrence_id=_dt(2026, 6, 26, 8),
                         attendees=[CalAttendee(email="bob@example.com", status=AttendeeStatus.TENTATIVE)])
    source._repo_event.find_all_rows_by_uid.return_value = [copy, occurrence]
    origin = _event(_dt(2026, 6, 25, 8), _dt(2026, 6, 25, 9), attendees=[
        CalAttendee(email="bob@example.com", status=AttendeeStatus.TENTATIVE, proposed_date_start=_dt(2026, 6, 25, 10))
    ])

    source.propagate_partstat_to_copies(origin, "bob@example.com", AttendeeStatus.TENTATIVE)

    assert [call.args[0].key for call in source._repo_event.update.call_args_list] == ["e-k"]
