import dataclasses
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
from app.module.calendar.model.CalReminder import CalReminder
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.module.calendar.model.enums.ReminderMethod import ReminderMethod
from app.module.calendar.model.enums.ScheduleAgent import ScheduleAgent
from app.module.calendar.model.enums.ShowAs import ShowAs
from app.module.calendar.rrule.RecurrenceScopeProcessor import EventAction, RecurrenceScopeProcessor
from app.module.calendar.rrule.RruleEngine import RruleEngine
from app.module.calendar.source.CalendarSource import CalendarSource
from app.utils import errors as err
from app.utils.exceptions import RequestException

_UTC = timezone.utc


def _dt(year, month, day, hour=0):
    return datetime(year, month, day, hour, tzinfo=_UTC)


def _make_event(**kwargs):
    defaults = dict(
        uid="master@example.com",
        title="Daily Standup",
        date_start=_dt(2026, 6, 1, 9),
        date_end=_dt(2026, 6, 1, 10),
    )
    defaults.update(kwargs)
    return CalEvent(**defaults)


def _merge_update(master, **kwargs):
    """Simulate deserialize_with_update: copy master and apply kwargs on top."""
    import dataclasses
    return dataclasses.replace(master, **kwargs)


def _daily_rule(count=5):
    return CalRecurrenceRule(frequency=RecurrenceFrequency.DAILY, interval=1, count=count)


def _monthly_rule(count=6):
    return CalRecurrenceRule(frequency=RecurrenceFrequency.MONTHLY, interval=1, by_month_day=[1], count=count)


class FakeSource(CalendarSource):
    """Minimal CalendarSource that tracks insert/split calls without a database."""

    def __init__(self):
        cal = CalCalendar(key="cal-key", user_uid="user@example.com", name="Test", ctag=0)
        super().__init__(cal)
        self.inserted = []
        self.updated = []
        self.split_calls = []
        self.deleted_uids = []
        self.deleted_occurrences = []
        self._events_by_uid = {}

    def _fetch_events(self, start, end, search=None, object_names=None):
        return []

    def is_writable(self):
        return True

    def insert_event(self, event):
        event.key = event.key or "new-key"
        event.db_id = 1
        self.inserted.append(event)
        self._events_by_uid[event.uid] = event
        return event

    def split_event(self, uid, until, from_dt):
        self.split_calls.append((uid, until, from_dt))
        master = self._events_by_uid.get(uid)
        if master is not None:
            return [(master, EventAction.UPDATE)]
        return []

    def update_event(self, event):
        self.updated.append(event)
        if event.uid:
            self._events_by_uid[event.uid] = event

    def get_master_event_by_uid(self, uid):
        return self._events_by_uid.get(uid)

    def delete_event(self, uid):
        self.deleted_uids.append(uid)

    def delete_occurrence(self, occurrence):
        self.deleted_occurrences.append(occurrence)


# ========== process_attendee_edit (attendee personal edits) ==========

def _reminder():
    return CalReminder(method=ReminderMethod.POPUP, minutes_before=15)


def test_process_attendee_edit_applies_reminder_to_series():
    master = _make_event(recurrence_rule=_daily_rule(), organizer=CalOrganizer(email="boss@example.com"))
    update = _merge_update(master, reminders=[_reminder()])
    result = RecurrenceScopeProcessor.process_attendee_edit(
        FakeSource(), master, update, attendee_email="me@example.com"
    )
    assert result.reminders == update.reminders
    assert result.title == master.title


def test_process_attendee_edit_applies_show_as():
    """TRANSP belongs to the attendee (RFC 6638 section 3.2.2.1): their own change is applied."""
    master = _make_event(recurrence_rule=_daily_rule(), organizer=CalOrganizer(email="boss@example.com"))
    update = _merge_update(master, show_as=ShowAs.FREE)
    result = RecurrenceScopeProcessor.process_attendee_edit(
        FakeSource(), master, update, attendee_email="me@example.com"
    )
    assert result.show_as == ShowAs.FREE


def test_process_attendee_edit_occurrence_scope_applies_to_series_without_403():
    """An attendee scoping a reminder to an unmoved occurrence is accepted; it lands on the master."""
    master = _make_event(date_start=_dt(2026, 6, 1, 9), date_end=_dt(2026, 6, 1, 10),
                         recurrence_rule=_daily_rule(), organizer=CalOrganizer(email="boss@example.com"))
    update = _merge_update(master, recurrence_id=_dt(2026, 6, 3, 9),
                           date_start=_dt(2026, 6, 3, 9), date_end=_dt(2026, 6, 3, 10), reminders=[_reminder()])
    result = RecurrenceScopeProcessor.process_attendee_edit(
        FakeSource(), master, update, attendee_email="me@example.com"
    )
    assert result.reminders == update.reminders


def test_process_attendee_edit_occurrence_without_recurrence():
    """An occurrence has no recurrence of its own: sent without the one of its series, it changes nothing."""
    master = _make_event(date_start=_dt(2026, 6, 1, 9), date_end=_dt(2026, 6, 1, 10), recurrence_rule=_daily_rule(),
                         recurrence_exceptions=[_dt(2026, 6, 2, 9)], organizer=CalOrganizer(email="boss@example.com"))
    update = _merge_update(master, recurrence_id=_dt(2026, 6, 3, 9), date_start=_dt(2026, 6, 3, 9),
                           date_end=_dt(2026, 6, 3, 10), recurrence_rule=None, recurrence_exceptions=[],
                           reminders=[_reminder()])
    result = RecurrenceScopeProcessor.process_attendee_edit(
        FakeSource(), master, update, attendee_email="me@example.com"
    )
    assert result.reminders == update.reminders
    assert (result.recurrence_rule, result.recurrence_exceptions) == (_daily_rule(), [_dt(2026, 6, 2, 9)])


def test_process_attendee_edit_on_existing_detached_occurrence():
    occ = _make_event(recurrence_id=_dt(2026, 6, 3, 9), date_start=_dt(2026, 6, 3, 9),
                      date_end=_dt(2026, 6, 3, 10), organizer=CalOrganizer(email="boss@example.com"))
    update = _merge_update(occ, reminders=[_reminder()])
    result = RecurrenceScopeProcessor.process_attendee_edit(FakeSource(), occ, update, attendee_email="me@example.com")
    assert result.reminders == update.reminders


def test_process_attendee_edit_rejects_content_change():
    master = _make_event(recurrence_rule=_daily_rule(), organizer=CalOrganizer(email="boss@example.com"))
    update = _merge_update(master, title="Hacked", reminders=[_reminder()])
    with pytest.raises(RequestException):
        RecurrenceScopeProcessor.process_attendee_edit(FakeSource(), master, update, attendee_email="me@example.com")


@pytest.mark.parametrize("written", [{"timezone": "UTC"}, {"rsvp": True}])
def test_process_attendee_edit_accepts_the_invitation_read_in_a_mail(written):
    """The invitation of a mail written back by Thunderbird with its answer: the time zone of its dates, UTC for a
    series in iMIP, and the RSVP it asks are no change of the organizer; the copy keeps its own."""
    attendee = CalAttendee(email="me@example.com", status=AttendeeStatus.NEEDS_ACTION)
    master = _make_event(
        recurrence_rule=_daily_rule(),
        timezone="Europe/Paris",
        organizer=CalOrganizer(email="boss@example.com"),
        attendees=[attendee],
    )
    rewritten = dataclasses.replace(attendee, status=AttendeeStatus.ACCEPTED, rsvp=written.get("rsvp", False))
    update = _merge_update(
        master, timezone=written.get("timezone", "Europe/Paris"), attendees=[rewritten], reminders=[_reminder()]
    )
    result = RecurrenceScopeProcessor.process_attendee_edit(
        FakeSource(), master, update, attendee_email="me@example.com"
    )
    assert (result.timezone, result.reminders) == ("Europe/Paris", update.reminders)


def test_process_attendee_edit_ignores_the_revision_of_the_last_answers():
    """The revision and the date of the last answer of an attendee are the server's: an answer to the series applied
    to the occurrence in the same writing, which the client did not read, is no change of the organizer."""
    attendee = CalAttendee(email="me@example.com", status=AttendeeStatus.NEEDS_ACTION)
    master = _make_event(organizer=CalOrganizer(email="boss@example.com"), attendees=[attendee])
    stored = dataclasses.replace(
        master, attendees=[dataclasses.replace(attendee, reply_sequence=0, reply_dtstamp=_dt(2026, 6, 1, 8))]
    )
    update = _merge_update(master, reminders=[_reminder()])
    result = RecurrenceScopeProcessor.process_attendee_edit(
        FakeSource(), stored, update, attendee_email="me@example.com"
    )
    assert result.reminders == update.reminders


def test_process_attendee_edit_lenient_ignores_content_when_flag_off():
    """With REJECT_ATTENDEE_CONTENT_CHANGE off, content drift is ignored (no 403), only personal applied."""
    master = _make_event(recurrence_rule=_daily_rule(), organizer=CalOrganizer(email="boss@example.com"))
    update = _merge_update(master, title="Hacked", reminders=[_reminder()])
    with patch("app.module.calendar.rrule.RecurrenceScopeProcessor.REJECT_ATTENDEE_CONTENT_CHANGE", False):
        result = RecurrenceScopeProcessor.process_attendee_edit(
            FakeSource(), master, update, attendee_email="me@example.com"
        )
    assert result.reminders == update.reminders   # personal field applied
    assert result.title != "Hacked"               # organizer content ignored, not applied


def test_process_attendee_edit_keeps_the_changes():
    """A client that keeps the changes of the attendee in its copy, as Outlook does, writes them there: the attendees,
    the organizer and the SEQUENCE stay the stored ones, the answer is applied by the caller."""
    master = _make_event(organizer=CalOrganizer(email="boss@example.com"),
                         attendees=[CalAttendee(email="me@example.com")])
    update = _merge_update(master, title="Moved", date_start=_dt(2026, 6, 2, 15), date_end=_dt(2026, 6, 2, 16),
                           sequence=1, organizer=CalOrganizer(email="boss@example.com", name="Boss"),
                           attendees=[CalAttendee(email="me@example.com", status=AttendeeStatus.ACCEPTED)])
    source = FakeSource()
    result = RecurrenceScopeProcessor.process_attendee_edit(
        source, master, update, attendee_email="me@example.com", keep_changes=True
    )
    assert (result.title, result.date_start, result.date_end) == ("Moved", _dt(2026, 6, 2, 15), _dt(2026, 6, 2, 16))
    assert (result.sequence, result.organizer.name, result.attendees[0].status) == (
        0, None, AttendeeStatus.NEEDS_ACTION
    )
    assert source.updated == [result]


def test_process_attendee_edit_keeps_no_change_of_an_occurrence_not_detached():
    """The change of one occurrence of a series not detached yet is still refused: the copy would need its own
    occurrence."""
    master = _make_event(recurrence_rule=_daily_rule(), organizer=CalOrganizer(email="boss@example.com"))
    update = _merge_update(master, recurrence_id=_dt(2026, 6, 3, 9),
                           date_start=_dt(2026, 6, 3, 15), date_end=_dt(2026, 6, 3, 16))
    with pytest.raises(RequestException) as exc_info:
        RecurrenceScopeProcessor.process_attendee_edit(
            FakeSource(), master, update, attendee_email="me@example.com", keep_changes=True
        )
    assert exc_info.value.error == err.ERROR_CALENDAR_NOT_ORGANIZER


def test_process_attendee_edit_ignores_what_a_client_rewrites():
    """A client raises the SEQUENCE and keeps its own X- properties, as the state of its alarms, in the copy it sends
    back: they are the ones of the copy of the attendee."""
    master = _make_event(sequence=2, organizer=CalOrganizer(email="boss@example.com"))
    update = _merge_update(master, sequence=3, extra_properties={"X-MOZ-GENERATION": "1"}, reminders=[_reminder()])
    result = RecurrenceScopeProcessor.process_attendee_edit(
        FakeSource(), master, update, attendee_email="me@example.com"
    )
    assert (result.reminders, result.sequence, result.extra_properties) == (
        [_reminder()],
        2,
        {"X-MOZ-GENERATION": "1"},
    )


def test_process_attendee_edit_ignores_the_answer_of_the_attendee():
    attendees = [CalAttendee(email="me@example.com")]
    master = _make_event(organizer=CalOrganizer(email="boss@example.com"), attendees=attendees)
    update = _merge_update(master, attendees=[CalAttendee(email="me@example.com", status=AttendeeStatus.ACCEPTED)])
    result = RecurrenceScopeProcessor.process_attendee_edit(
        FakeSource(), master, update, attendee_email="me@example.com"
    )
    # The answer is applied by the caller, through AttendanceProcessor
    assert result.attendees[0].status == AttendeeStatus.NEEDS_ACTION


def test_process_attendee_edit_ignores_the_answer_of_the_attendee_whose_account_writes_another_case():
    attendees = [CalAttendee(email="me@example.com")]
    master = _make_event(organizer=CalOrganizer(email="boss@example.com"), attendees=attendees)
    update = _merge_update(
        master, attendees=[CalAttendee(email="me@example.com", status=AttendeeStatus.ACCEPTED)]
    )
    result = RecurrenceScopeProcessor.process_attendee_edit(
        FakeSource(), master, update, attendee_email="Me@Example.com"
    )
    assert result.attendees[0].status == AttendeeStatus.NEEDS_ACTION


def test_process_attendee_edit_ignores_the_case_a_client_rewrites():
    attendees = [CalAttendee(email="Me@Example.com"), CalAttendee(email="Other@Example.com")]
    master = _make_event(organizer=CalOrganizer(email="Boss@Example.com"), attendees=attendees)
    update = _merge_update(
        master,
        organizer=CalOrganizer(email="boss@example.com"),
        attendees=[
            CalAttendee(email="me@example.com", status=AttendeeStatus.ACCEPTED),
            CalAttendee(email="other@example.com"),
        ],
    )
    result = RecurrenceScopeProcessor.process_attendee_edit(
        FakeSource(), master, update, attendee_email="me@example.com"
    )
    assert (result.organizer, result.attendees) == (
        CalOrganizer(email="boss@example.com"),
        [CalAttendee(email="me@example.com"), CalAttendee(email="other@example.com")],
    )


def test_process_attendee_edit_ignores_the_email_parameters_a_client_drops():
    """Outlook and Thunderbird answer without the EMAIL parameters and the CUTYPE Apple Calendar wrote on the copy."""
    organizer = CalOrganizer(email="boss@example.com", email_param="boss@example.com")
    attendees = [CalAttendee(email="me@example.com", email_param="me@example.com", cutype_explicit=True)]
    master = _make_event(organizer=organizer, attendees=attendees)
    update = _merge_update(
        master,
        organizer=CalOrganizer(email="boss@example.com"),
        attendees=[CalAttendee(email="me@example.com", status=AttendeeStatus.ACCEPTED)],
    )
    result = RecurrenceScopeProcessor.process_attendee_edit(
        FakeSource(), master, update, attendee_email="me@example.com"
    )
    assert (result.organizer, result.attendees) == (organizer, attendees)


def test_process_attendee_edit_rejects_the_answer_of_another_attendee():
    attendees = [CalAttendee(email="me@example.com"), CalAttendee(email="other@example.com")]
    master = _make_event(organizer=CalOrganizer(email="boss@example.com"), attendees=attendees)
    declined = CalAttendee(email="other@example.com", status=AttendeeStatus.DECLINED)
    update = _merge_update(master, attendees=[attendees[0], declined])
    with pytest.raises(RequestException):
        RecurrenceScopeProcessor.process_attendee_edit(FakeSource(), master, update, attendee_email="me@example.com")


# ========== declined_occurrences (occurrences an attendee excludes) ==========

def _invited_series(**kwargs):
    return _make_event(recurrence_rule=_daily_rule(), organizer=CalOrganizer(email="boss@example.com"), **kwargs)


def test_declined_occurrences_added_to_exdate():
    master = _invited_series(recurrence_exceptions=[_dt(2026, 6, 2, 9)])
    update = _merge_update(master, recurrence_exceptions=[_dt(2026, 6, 2, 9), _dt(2026, 6, 4, 9), _dt(2026, 6, 4, 10)])
    # The slot of no occurrence is not declined
    assert RecurrenceScopeProcessor.declined_occurrences(master, update) == [_dt(2026, 6, 4, 9)]


def test_declined_occurrences_bounded(monkeypatch):
    monkeypatch.setattr("app.module.calendar.rrule.RecurrenceScopeProcessor.MAX_EVENT_ICS_OCCURRENCES", 1)
    master = _invited_series()
    update = _merge_update(master, recurrence_exceptions=[_dt(2026, 6, 2, 9), _dt(2026, 6, 3, 9)])
    with pytest.raises(RequestException) as ex:
        RecurrenceScopeProcessor.declined_occurrences(master, update)
    assert ex.value.error is err.ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED


def test_process_attendee_edit_accepts_occurrences_excluded():
    """An occurrence the attendee excludes is declined by the caller (RFC 6638 section 3.2.2.3): the copy keeps the
    exceptions of the organizer, in whatever order the client gives them."""
    master = _invited_series(recurrence_exceptions=[_dt(2026, 6, 2, 9), _dt(2026, 6, 3, 9)])
    update = _merge_update(master, recurrence_exceptions=[_dt(2026, 6, 3, 9), _dt(2026, 6, 4, 9), _dt(2026, 6, 2, 9)])
    result = RecurrenceScopeProcessor.process_attendee_edit(
        FakeSource(), master, update, attendee_email="me@example.com"
    )
    assert result.recurrence_exceptions == [_dt(2026, 6, 2, 9), _dt(2026, 6, 3, 9)]


def test_process_attendee_edit_rejects_exdate_of_no_occurrence():
    master = _invited_series()
    update = _merge_update(master, recurrence_exceptions=[_dt(2026, 6, 4, 10)])
    with pytest.raises(RequestException):
        RecurrenceScopeProcessor.process_attendee_edit(FakeSource(), master, update, attendee_email="me@example.com")


# ========== process - dispatch ==========

def test_process_standard_update():
    master = _make_event(key="evt-key", sequence=2)
    update = _merge_update(master, title="Updated Title")
    source = FakeSource()
    scope_result = RecurrenceScopeProcessor.process(source, master, update)
    assert scope_result.result.title == "Updated Title"
    assert scope_result.result.sequence == 3
    assert len(scope_result.touched) == 1
    assert scope_result.touched[0][1] == EventAction.UPDATE
    assert len(source.inserted) == 0
    assert len(source.updated) == 1


def test_process_unchanged_writes_nothing():
    """An update changing nothing but the SEQUENCE a client raises is no new revision: the answers to it stay valid."""
    master = _make_event(key="evt-key", sequence=2)
    source = FakeSource()
    scope_result = RecurrenceScopeProcessor.process(source, master, _merge_update(master, sequence=5))
    assert (scope_result.result.sequence, scope_result.touched, source.updated) == (2, [], [])


def test_process_personal_changes_without_revision():
    """The reminders of the organizer and the X- properties of its client, as an alarm it dismissed, are written for
    it alone: no new revision, nothing for the attendees."""
    master = _make_event(key="evt-key", sequence=2, organizer=CalOrganizer(email="boss@example.com"))
    update = _merge_update(master, reminders=[_reminder()], extra_properties={"X-MOZ-LASTACK": "20260601T080000Z"})
    source = FakeSource()
    scope_result = RecurrenceScopeProcessor.process(source, master, update)
    assert (scope_result.result.sequence, scope_result.touched) == (2, [])
    assert source.updated[-1].extra_properties == {"X-MOZ-LASTACK": "20260601T080000Z"}


def test_process_client_parameters_without_revision():
    """Thunderbird sends back without the EMAIL parameters and the CUTYPE Apple Calendar wrote: no new revision, no
    invitation sent again."""
    attendees = [CalAttendee(email="bob@example.com", email_param="bob@example.com", cutype_explicit=True)]
    organizer = CalOrganizer(email="boss@example.com", email_param="boss@example.com")
    master = _make_event(key="evt-key", sequence=2, organizer=organizer, attendees=attendees)
    update = _merge_update(
        master, organizer=CalOrganizer(email="boss@example.com"), attendees=[CalAttendee(email="bob@example.com")]
    )
    scope_result = RecurrenceScopeProcessor.process(FakeSource(), master, update)
    assert (scope_result.result.sequence, scope_result.touched) == (2, [])


def test_process_show_as_without_revision():
    """The TRANSP of the organizer is its own: no new revision, nothing for the attendees."""
    master = _make_event(key="evt-key", sequence=2, organizer=CalOrganizer(email="boss@example.com"))
    source = FakeSource()
    scope_result = RecurrenceScopeProcessor.process(source, master, _merge_update(master, show_as=ShowAs.FREE))
    assert (scope_result.result.sequence, scope_result.touched) == (2, [])
    assert source.updated[-1].show_as == ShowAs.FREE


def test_process_attendee_edit_occurrence_keeps_the_x_properties_of_the_series():
    """An occurrence of a series not detached lands on the series: its X- properties do not replace the ones of the
    series, as the state of the alarms of the series."""
    master = _make_event(date_start=_dt(2026, 6, 1, 9), date_end=_dt(2026, 6, 1, 10), recurrence_rule=_daily_rule(),
                         organizer=CalOrganizer(email="boss@example.com"),
                         extra_properties={"X-MOZ-LASTACK": "20260601T080000Z"})
    update = _merge_update(master, recurrence_id=_dt(2026, 6, 3, 9), date_start=_dt(2026, 6, 3, 9),
                           date_end=_dt(2026, 6, 3, 10), extra_properties={})
    result = RecurrenceScopeProcessor.process_attendee_edit(
        FakeSource(), master, update, attendee_email="me@example.com"
    )
    assert result.extra_properties == {"X-MOZ-LASTACK": "20260601T080000Z"}


def test_process_dispatches_to_split_occurrence():
    master = _make_event(key="evt-key", recurrence_rule=_daily_rule())
    update = _merge_update(master, recurrence_id=_dt(2026, 6, 3, 9), title="Override")
    source = FakeSource()
    scope_result = RecurrenceScopeProcessor.process(source, master, update)
    assert scope_result.result.recurrence_id == _dt(2026, 6, 3, 9)
    assert len(scope_result.touched) == 1
    assert scope_result.touched[0][1] == EventAction.INSERT
    assert len(source.inserted) == 1


def test_process_dispatches_to_split_series():
    master = _make_event(key="evt-key", recurrence_rule=_daily_rule())
    source = FakeSource()
    source._events_by_uid[master.uid] = master
    update = _merge_update(master,
        recurrence_id=_dt(2026, 6, 3, 9),
        recurrence_range="THISANDFUTURE",
        title="New Series",
    )
    scope_result = RecurrenceScopeProcessor.process(source, master, update)
    assert len(source.split_calls) == 1
    assert len(source.inserted) == 1
    assert scope_result.result.title == "New Series"
    actions = [action for _, action in scope_result.touched]
    assert EventAction.UPDATE in actions
    assert EventAction.INSERT in actions


# ========== process_delete - dispatch ==========

def test_process_delete_whole_series():
    master = _make_event(uid="master@example.com")
    source = FakeSource()
    scope_result = RecurrenceScopeProcessor.process_delete(source, master)
    assert source.deleted_uids == ["master@example.com"]
    assert source.deleted_occurrences == []
    assert scope_result.touched == [(master, EventAction.DELETE)]


def test_process_delete_detached_occurrence_spares_master():
    occ = _make_event(uid="master@example.com", recurrence_id=_dt(2026, 6, 3, 9))
    source = FakeSource()
    scope_result = RecurrenceScopeProcessor.process_delete(source, occ)
    assert source.deleted_occurrences == [occ]
    assert source.deleted_uids == []  # master untouched
    assert scope_result.touched[0][1] == EventAction.DELETE


# ========== split_occurrence ==========

def test_split_occurrence_creates_detached_row():
    master = _make_event(key="evt-key", recurrence_rule=_daily_rule())
    update = _merge_update(master, recurrence_id=_dt(2026, 6, 3, 9), title="Override June 3")
    source = FakeSource()
    result = RecurrenceScopeProcessor.split_occurrence(source, master, update)
    assert result.recurrence_id == _dt(2026, 6, 3, 9)
    assert result.title == "Override June 3"
    assert result.recurrence_rule is None
    assert result.key is not None
    assert result.db_id is not None
    assert result.sequence == 1  # carries on from the series, never restarts at 0


def test_split_occurrence_carries_on_from_the_series_revision():
    """An override below the series revision would let any stale reply through."""
    master = _make_event(key="evt-key", sequence=4, recurrence_rule=_daily_rule())
    update = _merge_update(master, recurrence_id=_dt(2026, 6, 3, 9), title="Override")
    result = RecurrenceScopeProcessor.split_occurrence(FakeSource(), master, update)
    assert result.sequence == 5


def test_split_occurrence_preserves_master_duration():
    master = _make_event(date_start=_dt(2026, 6, 1, 9), date_end=_dt(2026, 6, 1, 11), recurrence_rule=_daily_rule())
    update = _merge_update(master, recurrence_id=_dt(2026, 6, 3, 9))
    source = FakeSource()
    result = RecurrenceScopeProcessor.split_occurrence(source, master, update)
    assert result.date_end - result.date_start == timedelta(hours=2)


def test_split_occurrence_resets_attendees_when_moved():
    """Moving a single occurrence off its slot resets non-organizer attendee replies."""
    organizer = CalOrganizer(email="boss@example.com")
    master = _make_event(recurrence_rule=_daily_rule(), organizer=organizer,
                         attendees=[CalAttendee(email="bob@example.com", status=AttendeeStatus.ACCEPTED)])
    update = _merge_update(master, recurrence_id=_dt(2026, 6, 3, 9),
                           date_start=_dt(2026, 6, 3, 14), date_end=_dt(2026, 6, 3, 15))
    result = RecurrenceScopeProcessor.split_occurrence(FakeSource(), master, update)
    assert result.attendees[0].status == AttendeeStatus.NEEDS_ACTION


def test_split_occurrence_keeps_attendees_when_not_moved():
    """Editing an occurrence at its slot (no time move) keeps attendee replies."""
    organizer = CalOrganizer(email="boss@example.com")
    master = _make_event(recurrence_rule=_daily_rule(), organizer=organizer,
                         attendees=[CalAttendee(email="bob@example.com", status=AttendeeStatus.ACCEPTED)])
    update = _merge_update(master, recurrence_id=_dt(2026, 6, 3, 9),
                           date_start=_dt(2026, 6, 3, 9), date_end=_dt(2026, 6, 3, 10), title="Override")
    result = RecurrenceScopeProcessor.split_occurrence(FakeSource(), master, update)
    assert result.attendees[0].status == AttendeeStatus.ACCEPTED


def test_split_occurrence_does_not_modify_master():
    master = _make_event(key="evt-key", title="Original", recurrence_rule=_daily_rule())
    update = _merge_update(master, recurrence_id=_dt(2026, 6, 3, 9), title="Override")
    source = FakeSource()
    RecurrenceScopeProcessor.split_occurrence(source, master, update)
    assert master.title == "Original"
    assert master.recurrence_rule is not None


def test_split_occurrence_inherits_uid():
    master = _make_event(uid="master-uid@example.com", recurrence_rule=_daily_rule())
    update = _merge_update(master, recurrence_id=_dt(2026, 6, 3, 9))
    source = FakeSource()
    result = RecurrenceScopeProcessor.split_occurrence(source, master, update)
    assert result.uid == "master-uid@example.com"


def test_split_occurrence_keeps_the_object_name():
    master = _make_event(recurrence_rule=_daily_rule(), object_name="Daily.ics")
    update = _merge_update(master, recurrence_id=_dt(2026, 6, 3, 9))
    assert RecurrenceScopeProcessor.split_occurrence(FakeSource(), master, update).object_name == "Daily.ics"


# ========== split_series ==========

def test_split_series_truncates_original():
    """process() dispatches split_event on the source before creating the new master."""
    master = _make_event(key="evt-key", uid="m@e.com", recurrence_rule=_daily_rule())
    source = FakeSource()
    source._events_by_uid[master.uid] = master
    update = _merge_update(master,
        recurrence_id=_dt(2026, 6, 3, 9),
        recurrence_range="THISANDFUTURE",
        title="New",
    )
    scope_result = RecurrenceScopeProcessor.process(source, master, update)
    assert len(source.split_calls) == 1
    uid, until, from_dt = source.split_calls[0]
    assert uid == "m@e.com"
    assert until == _dt(2026, 6, 3, 9) - timedelta(seconds=1)
    assert from_dt == _dt(2026, 6, 3, 9)
    assert scope_result.result.title == "New"


def test_split_series_creates_new_master():
    master = _make_event(recurrence_rule=_daily_rule())
    source = FakeSource()
    source._events_by_uid[master.uid] = master
    update = _merge_update(master,
        recurrence_id=_dt(2026, 6, 3, 9),
        recurrence_range="THISANDFUTURE",
        date_start=_dt(2026, 6, 3, 9),
        date_end=_dt(2026, 6, 3, 10),
        title="New Series",
    )
    result = RecurrenceScopeProcessor.split_series(source, master, update)
    assert result.title == "New Series"
    assert result.uid != master.uid
    assert result.uid_parent_split == master.uid
    assert result.date_start == _dt(2026, 6, 3, 9)
    assert result.sequence == 0
    assert result.key is not None


def _split_starts(update):
    """The starts of the occurrences of the series split from a daily series of five, at its third occurrence."""
    master = _make_event(recurrence_rule=_daily_rule(5))
    result = RecurrenceScopeProcessor.split_series(FakeSource(), master, update(master))
    assert master.recurrence_rule.count == 5
    return [occurrence.date_start for occurrence in RruleEngine().expand(result, _dt(2026, 6, 1), _dt(2026, 7, 1))]


def test_split_series_keeps_the_occurrences_left():
    starts = _split_starts(lambda master: _merge_update(
        master, recurrence_id=_dt(2026, 6, 3, 9), recurrence_range="THISANDFUTURE", title="New",
    ))
    assert starts == [_dt(2026, 6, 3, 9), _dt(2026, 6, 4, 9), _dt(2026, 6, 5, 9)]


def test_split_series_moved_keeps_the_occurrences_left():
    starts = _split_starts(lambda master: _merge_update(
        master, recurrence_id=_dt(2026, 6, 3, 9), recurrence_range="THISANDFUTURE",
        date_start=_dt(2026, 6, 3, 11), date_end=_dt(2026, 6, 3, 12),
    ))
    assert starts == [_dt(2026, 6, 3, 11), _dt(2026, 6, 4, 11), _dt(2026, 6, 5, 11)]


def test_split_series_new_rule_counts_from_the_split():
    starts = _split_starts(lambda master: _merge_update(
        master, recurrence_id=_dt(2026, 6, 3, 9), recurrence_range="THISANDFUTURE", recurrence_rule=_daily_rule(2),
    ))
    assert starts == [_dt(2026, 6, 3, 9), _dt(2026, 6, 4, 9)]


def test_split_series_new_master_without_object_name():
    master = _make_event(recurrence_rule=_daily_rule(), object_name="Daily.ics")
    source = FakeSource()
    source._events_by_uid[master.uid] = master
    update = _merge_update(master, recurrence_id=_dt(2026, 6, 3, 9), recurrence_range="THISANDFUTURE", title="New")
    result = RecurrenceScopeProcessor.split_series(source, master, update)
    assert result.uid != master.uid
    assert result.object_name is None


def test_split_series_falls_back_to_slot_when_date_omitted():
    """When the client omits date_start (merged value equals the master's), anchor at the split slot."""
    organizer = CalOrganizer(email="boss@example.com")
    master = _make_event(recurrence_rule=_daily_rule(), organizer=organizer,
                         attendees=[CalAttendee(email="bob@example.com", status=AttendeeStatus.ACCEPTED)])
    source = FakeSource()
    source._events_by_uid[master.uid] = master
    # No date_start/date_end -> stays at the master's values (simulates a minimal client).
    update = _merge_update(master,
        recurrence_id=_dt(2026, 6, 3, 9),
        recurrence_range="THISANDFUTURE",
        title="X",
    )
    result = RecurrenceScopeProcessor.split_series(source, master, update)
    assert result.date_start == _dt(2026, 6, 3, 9)          # anchored at the slot, not the master start
    assert result.attendees[0].status == AttendeeStatus.ACCEPTED  # no move -> no reset


def test_split_series_honors_move():
    """The new series starts at the moved time the client provides, not the original slot."""
    master = _make_event(recurrence_rule=_daily_rule())
    source = FakeSource()
    source._events_by_uid[master.uid] = master
    update = _merge_update(master,
        recurrence_id=_dt(2026, 6, 3, 9),
        recurrence_range="THISANDFUTURE",
        date_start=_dt(2026, 6, 3, 14),
        date_end=_dt(2026, 6, 3, 15),
        title="Moved Series",
    )
    result = RecurrenceScopeProcessor.split_series(source, master, update)
    assert result.date_start == _dt(2026, 6, 3, 14)


def test_split_series_resets_attendees_on_move():
    """Moving this-and-following resets non-organizer attendees on the new series."""
    organizer = CalOrganizer(email="boss@example.com")
    master = _make_event(recurrence_rule=_daily_rule(), organizer=organizer,
                         attendees=[CalAttendee(email="bob@example.com", status=AttendeeStatus.ACCEPTED)])
    source = FakeSource()
    source._events_by_uid[master.uid] = master
    update = _merge_update(master,
        recurrence_id=_dt(2026, 6, 3, 9),
        recurrence_range="THISANDFUTURE",
        date_start=_dt(2026, 6, 3, 14),
        date_end=_dt(2026, 6, 3, 15),
    )
    result = RecurrenceScopeProcessor.split_series(source, master, update)
    assert result.attendees[0].status == AttendeeStatus.NEEDS_ACTION


def test_split_series_keeps_attendees_on_pure_content_change():
    """A title-only this-and-following split (no reschedule) keeps attendee replies."""
    organizer = CalOrganizer(email="boss@example.com")
    master = _make_event(recurrence_rule=_daily_rule(), organizer=organizer,
                         attendees=[CalAttendee(email="bob@example.com", status=AttendeeStatus.ACCEPTED)])
    source = FakeSource()
    source._events_by_uid[master.uid] = master
    update = _merge_update(master,
        recurrence_id=_dt(2026, 6, 3, 9),
        recurrence_range="THISANDFUTURE",
        date_start=_dt(2026, 6, 3, 9),
        date_end=_dt(2026, 6, 3, 10),
        title="Renamed Series",
    )
    result = RecurrenceScopeProcessor.split_series(source, master, update)
    assert result.attendees[0].status == AttendeeStatus.ACCEPTED


def test_split_series_truncate_only():
    """No content changes via process() -> no new master, returns truncated original."""
    master = _make_event(key="evt-key", uid="m@e.com", recurrence_rule=_daily_rule())
    source = FakeSource()
    source._events_by_uid[master.uid] = master
    update = _merge_update(master,
        recurrence_id=_dt(2026, 6, 3, 9),
        recurrence_range="THISANDFUTURE",
    )
    scope_result = RecurrenceScopeProcessor.process(source, master, update)
    assert scope_result.result.uid == master.uid
    assert len(source.inserted) == 0
    assert len(source.split_calls) == 1
    actions = [action for _, action in scope_result.touched]
    assert EventAction.INSERT not in actions


def test_split_series_converts_count_to_until():
    """New series inherits COUNT from master but must convert it to UNTIL."""
    master = _make_event(
        recurrence_rule=_monthly_rule(count=6),
        date_start=_dt(2026, 6, 1, 10),
        date_end=_dt(2026, 6, 1, 11),
    )
    source = FakeSource()
    source._events_by_uid[master.uid] = master
    update = _merge_update(master,
        recurrence_id=_dt(2026, 9, 1, 10),
        recurrence_range="THISANDFUTURE",
        title="New Monthly",
    )
    result = RecurrenceScopeProcessor.split_series(source, master, update)
    assert result.recurrence_rule is not None
    assert result.recurrence_rule.count is None
    assert result.recurrence_rule.until is not None


def test_split_series_keeps_reminders_on_new_master():
    """The organizer's reminders carry over to the new sub-series (they are not cleared)."""
    reminder = CalReminder(method=ReminderMethod.POPUP, minutes_before=15)
    master = _make_event(recurrence_rule=_daily_rule(), reminders=[reminder])
    source = FakeSource()
    source._events_by_uid[master.uid] = master
    update = _merge_update(master,
        recurrence_id=_dt(2026, 6, 3, 9),
        recurrence_range="THISANDFUTURE",
        title="X",
    )
    result = RecurrenceScopeProcessor.split_series(source, master, update)
    assert result.reminders == [reminder]


# ========== _normalize_all_day ==========

def test_allday_normalizes_zero_duration():
    master = _make_event(key="k", all_day=True, date_start=_dt(2026, 4, 28), date_end=_dt(2026, 4, 28))
    update = _merge_update(master, title="X")
    source = FakeSource()
    scope_result = RecurrenceScopeProcessor.process(source, master, update)
    assert scope_result.result.date_end == _dt(2026, 4, 29)


def test_process_attendee_edit_keeps_schedule_agent():
    """The client of an attendee chooses who sends its replies (RFC 6638 section 3.2.2.2)."""
    master = _make_event(organizer=CalOrganizer(email="boss@example.com"))
    client = CalOrganizer(email="boss@example.com", schedule_agent=ScheduleAgent.CLIENT)
    update = _merge_update(master, organizer=client)
    result = RecurrenceScopeProcessor.process_attendee_edit(
        FakeSource(), master, update, attendee_email="me@example.com"
    )
    assert result.organizer.schedule_agent == ScheduleAgent.CLIENT


def test_process_attendee_edit_ignores_proposals():
    """The copy of an attendee holds the proposal of another attendee as the server applied it, which its client may
    write back or not: never a change of the content of the organizer."""
    proposed = _dt(2026, 6, 1, 11)
    attendees = [
        CalAttendee(email="me@example.com"), CalAttendee(email="other@example.com", proposed_date_start=proposed)
    ]
    master = _make_event(organizer=CalOrganizer(email="boss@example.com"), attendees=attendees)
    update = _merge_update(
        master,
        attendees=[
            CalAttendee(email="me@example.com", proposed_date_start=proposed), CalAttendee(email="other@example.com")
        ],
    )
    result = RecurrenceScopeProcessor.process_attendee_edit(
        FakeSource(), master, update, attendee_email="me@example.com"
    )
    # The proposal of the attendee is applied by the caller, with its answer
    assert [a.proposed_date_start for a in result.attendees] == [None, proposed]


def test_process_keeps_the_proposals_of_the_attendees():
    """The client of the organizer writes the event back without the start an attendee proposes, which it never read
    (Outlook) or has not read yet: the proposal stays, and nothing is written for it alone."""
    proposed = _dt(2026, 6, 1, 11)
    master = _make_event(
        organizer=CalOrganizer(email="boss@example.com"),
        attendees=[CalAttendee(email="me@example.com", status=AttendeeStatus.TENTATIVE, proposed_date_start=proposed)],
    )
    source = FakeSource()
    written = _merge_update(master, attendees=[CalAttendee(email="me@example.com", status=AttendeeStatus.TENTATIVE)])
    assert (RecurrenceScopeProcessor.process(source, master, written).touched, source.updated) == ([], [])
    renamed = _merge_update(
        written, title="Renamed", attendees=[CalAttendee(email="me@example.com", status=AttendeeStatus.TENTATIVE)]
    )
    result = RecurrenceScopeProcessor.process(source, master, renamed).result
    assert (result.title, result.proposed_start_for("me@example.com")) == ("Renamed", proposed)


def test_split_occurrence_without_proposals():
    master = _make_event(
        recurrence_rule=_daily_rule(),
        organizer=CalOrganizer(email="boss@example.com"),
        attendees=[CalAttendee(email="me@example.com", proposed_date_start=_dt(2026, 6, 1, 11))],
    )
    update = _merge_update(master, recurrence_id=_dt(2026, 6, 2, 9), title="Moved")
    occurrence = RecurrenceScopeProcessor.split_occurrence(FakeSource(), master, update)
    assert occurrence.proposed_start_for("me@example.com") is None


def test_split_series_without_proposals():
    """The start an attendee proposed for the series cut is not one for the new series."""
    master = _make_event(
        recurrence_rule=_daily_rule(),
        organizer=CalOrganizer(email="boss@example.com"),
        attendees=[CalAttendee(email="me@example.com", proposed_date_start=_dt(2026, 6, 1, 11))],
    )
    source = FakeSource()
    source._events_by_uid[master.uid] = master
    update = _merge_update(master, recurrence_id=_dt(2026, 6, 3, 9), recurrence_range="THISANDFUTURE", title="Renamed")
    result = RecurrenceScopeProcessor.split_series(source, master, update)
    assert result.proposed_start_for("me@example.com") is None


def test_split_series_answers_start_again():
    """The new series starts again at revision 0: the answers keep their status, not the revision they answered, which
    would have an answer to the new series refused as older."""
    answered = CalAttendee(email="bob@example.com", status=AttendeeStatus.ACCEPTED, reply_sequence=1,
                           reply_dtstamp=_dt(2026, 6, 1, 8))
    master = _make_event(recurrence_rule=_daily_rule(), organizer=CalOrganizer(email="boss@example.com"),
                         attendees=[answered], sequence=1)
    source = FakeSource()
    source._events_by_uid[master.uid] = master
    update = _merge_update(master,
        recurrence_id=_dt(2026, 6, 3, 9),
        recurrence_range="THISANDFUTURE",
        date_start=_dt(2026, 6, 3, 9),
        date_end=_dt(2026, 6, 3, 10),
        title="Renamed Series",
    )
    result = RecurrenceScopeProcessor.split_series(source, master, update)
    attendee = result.attendees[0]
    assert (result.sequence, attendee.status, attendee.reply_sequence, attendee.reply_dtstamp) == (
        0, AttendeeStatus.ACCEPTED, None, None
    )
    assert master.attendees[0].reply_sequence == 1


class FakeSlotSource(FakeSource):
    """Source recording how the detached occurrences of a series moved follow it."""

    def __init__(self):
        super().__init__()
        self.moves = []

    def realign_detached_occurrences(self, uid, old_start, new_start):
        self.moves.append(("realign", uid, old_start, new_start))
        return []

    def move_detached_slots(self, uid, old_start, new_start):
        self.moves.append(("slots", uid, old_start, new_start))


def test_process_series_moved_keeping_the_times_of_its_occurrences():
    """A writer giving the times of the occurrences it keeps, as a DAV client: their slots alone move."""
    source = FakeSlotSource()
    master = _make_event(recurrence_rule=_daily_rule())
    update = _merge_update(master, date_start=_dt(2026, 6, 1, 10), date_end=_dt(2026, 6, 1, 11))
    result = RecurrenceScopeProcessor.process(source, master, update, keep_occurrence_times=True)
    assert source.moves == [("slots", "master@example.com", _dt(2026, 6, 1, 9), _dt(2026, 6, 1, 10))]
    assert result.keep_occurrence_times
