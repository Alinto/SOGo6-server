"""Unit tests for ImipProcessor (REQUEST, REPLY, CANCEL flows)."""
import dataclasses
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

from app.module.calendar.model.CalendarUser import CalendarUser

import pytest

from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.module.calendar.imip.ImipMethod import ImipMethod
from app.module.calendar.imip.ImipProcessor import ImipProcessor
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
from app.module.calendar.model.CalReminder import CalReminder
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.module.calendar.model.enums.ReminderMethod import ReminderMethod
from app.module.calendar.model.enums.ShowAs import ShowAs
from app.module.calendar.serializer.CalEventSerializerIcal import CalEventSerializerIcal
from app.module.calendar.serializer.CalEventsSerializerIcal import CalEventsSerializerIcal
from app.module.calendar.source.CalendarSource import CalendarSource
from app.utils import errors as err
from app.utils.exceptions import RequestException

_UTC = timezone.utc
_serializer = CalEventsSerializerIcal(CalEventSerializerIcal())


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _dt(y, m, d, h=0):
    return datetime(y, m, d, h, tzinfo=_UTC)


def _organizer(email="organizer@example.com"):
    return CalOrganizer(email=email, name="Alice")


def _attendee(email="attendee@example.com", status=AttendeeStatus.NEEDS_ACTION):
    return CalAttendee(email=email, name="Bob", status=status)


def _make_event(**kwargs):
    defaults = dict(
        uid="evt@example.com",
        title="Meeting",
        date_start=_dt(2026, 6, 1, 9),
        date_end=_dt(2026, 6, 1, 10),
        sequence=1,
    )
    defaults.update(kwargs)
    return CalEvent(**defaults)


def _build_imip_bytes(event: CalEvent, method: str) -> bytes:
    return _serializer.build_imip([event], method).encode("utf-8")


def _fake_user(uid="organizer@example.com"):
    user = MagicMock()
    user.uid = uid
    user.mail = uid
    return CalendarUser(user=user, owner=user)


class FakeImipSource(CalendarSource):
    """Minimal fake source for iMIP tests. Looks up events by UID."""

    def __init__(self, calendar, events=None, writable=True):
        super().__init__(calendar)
        self._by_uid = {e.uid: e for e in (events or [])}
        self._by_key = {e.key: e for e in (events or []) if e.key}
        self._writable = writable
        self.updated = []
        self.deleted_uids = []
        self.inserted = []
        self.occurrences = {}
        self.partstat_propagated = []

    def _fetch_events(self, start, end, search=None, object_names=None):
        return list(self._by_uid.values())

    def is_writable(self):
        return self._writable

    def get_event(self, event_key):
        return self._by_key.get(event_key)

    def get_master_event_by_uid(self, uid):
        return self._by_uid.get(uid)

    def insert_event(self, event):
        event.key = event.key or "new-key"
        self._by_uid[event.uid] = event
        self.inserted.append(event)
        return event

    def update_event(self, event):
        self._by_uid[event.uid] = event
        self.updated.append(event)
        self._calendar.ctag = (self._calendar.ctag or 0) + 1

    def delete_event(self, uid):
        self.deleted_uids.append(uid)

    def get_event_by_recurrence_id(self, uid, recurrence_id):
        return self.occurrences.get((uid, recurrence_id))

    def get_or_create_occurrence(self, master, recurrence_id):
        key = (master.uid, recurrence_id)
        if key not in self.occurrences:
            # Detaching persists a separate row, so the occurrence owns its attendee list.
            self.occurrences[key] = dataclasses.replace(
                master, key="occ-key", recurrence_id=recurrence_id, recurrence_rule=None,
                attendees=[dataclasses.replace(a) for a in master.attendees],
            )
        return self.occurrences[key]

    def propagate_partstat_to_copies(self, event, attendee_email, status):
        self.partstat_propagated.append((event.uid, attendee_email, status))

    def update_calendar(self, calendar):
        self._calendar = calendar


def _build_module(sources: dict, default_key: str = "cal-key"):
    module = object.__new__(ModuleCalendar)
    mock_sources = MagicMock()
    mock_sources.get_all.return_value = list(sources.values())
    mock_sources.get_by_key.side_effect = lambda uid, key: sources.get(key)
    mock_sources.get_default.return_value = sources.get(default_key)

    def _find_by_uid(user_uid, uid):
        for source in sources.values():
            event = source.get_master_event_by_uid(uid)
            if event is not None:
                return source, event
        return None

    mock_sources.find_by_uid.side_effect = _find_by_uid
    module._sources = mock_sources
    module._imip = ImipProcessor(mock_sources)
    module._db = MagicMock()
    return module


def _make_source(key="cal-key", events=None, writable=True, is_default=True, user_uid="organizer@example.com"):
    cal = CalCalendar(key=key, user_uid=user_uid, name="Cal", ctag=0, is_default=is_default)
    return FakeImipSource(cal, events=events, writable=writable)


# ========== Tests for process_imip_reply ==========

def test_reply_updates_partstat():
    org_event = _make_event(
        organizer=_organizer(),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.NEEDS_ACTION)],
    )
    source = _make_source(events=[org_event])
    module = _build_module({"cal-key": source})

    # Build a REPLY where attendee accepts
    reply_event = _make_event(
        organizer=_organizer(),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.ACCEPTED)],
    )
    raw = _build_imip_bytes(reply_event, "REPLY")

    result = module.process_imip_reply(_fake_user(), raw, "attendee@example.com")

    assert result.attendees[0].status == AttendeeStatus.ACCEPTED
    assert len(source.updated) == 1


def test_reply_from_a_sender_writing_its_address_in_another_case():
    org_event = _make_event(
        organizer=_organizer(),
        attendees=[_attendee("John.Doe@Example.com", AttendeeStatus.NEEDS_ACTION)],
    )
    source = _make_source(events=[org_event])
    module = _build_module({"cal-key": source})
    reply_event = _make_event(
        organizer=_organizer(),
        attendees=[_attendee("John.Doe@Example.com", AttendeeStatus.ACCEPTED)],
    )

    result = module.process_imip_reply(_fake_user(), _build_imip_bytes(reply_event, "REPLY"), "JOHN.DOE@example.com")

    assert result.attendees[0].status == AttendeeStatus.ACCEPTED


def test_reply_sender_not_the_replying_attendee_is_rejected():
    """A sender answering for someone else is refused - the From: is all we have to bind them."""
    org_event = _make_event(
        organizer=_organizer(),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.NEEDS_ACTION)],
    )
    source = _make_source(events=[org_event])
    module = _build_module({"cal-key": source})

    reply_event = _make_event(
        organizer=_organizer(),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.ACCEPTED)],
    )
    raw = _build_imip_bytes(reply_event, "REPLY")

    with pytest.raises(RequestException) as exc_info:
        module.process_imip_reply(_fake_user(), raw, "nobody@example.com")

    assert exc_info.value.error == err.ERROR_CALENDAR_IMIP_REPLY_SENDER_MISMATCH
    assert org_event.attendees[0].status == AttendeeStatus.NEEDS_ACTION
    assert len(source.updated) == 0


def test_reply_accepts_delegate_recorded_on_the_stored_copy():
    """A delegate is accepted when the stored guest list already records the delegation."""
    known = _attendee("attendee@example.com", AttendeeStatus.NEEDS_ACTION)
    known.sent_by = "assistant@example.com"
    org_event = _make_event(organizer=_organizer(), attendees=[known])
    source = _make_source(events=[org_event])
    module = _build_module({"cal-key": source})

    replier = _attendee("attendee@example.com", AttendeeStatus.ACCEPTED)
    raw = _build_imip_bytes(_make_event(organizer=_organizer(), attendees=[replier]), "REPLY")

    result = module.process_imip_reply(_fake_user(), raw, "assistant@example.com")

    assert result.attendees[0].status == AttendeeStatus.ACCEPTED


def test_reply_delegate_declared_only_in_the_payload_is_rejected():
    """A forged reply cannot name its own delegate: SENT-BY is read from our copy, not the message."""
    org_event = _make_event(
        organizer=_organizer(),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.NEEDS_ACTION)],
    )
    source = _make_source(events=[org_event])
    module = _build_module({"cal-key": source})

    replier = _attendee("attendee@example.com", AttendeeStatus.ACCEPTED)
    replier.sent_by = "attacker@example.com"
    raw = _build_imip_bytes(_make_event(organizer=_organizer(), attendees=[replier]), "REPLY")

    with pytest.raises(RequestException) as exc_info:
        module.process_imip_reply(_fake_user(), raw, "attacker@example.com")

    assert exc_info.value.error == err.ERROR_CALENDAR_IMIP_REPLY_SENDER_MISMATCH
    assert org_event.attendees[0].status == AttendeeStatus.NEEDS_ACTION


def test_reply_sender_matching_no_sent_by_is_rejected():
    """A third party cannot answer for an attendee by riding on someone else's SENT-BY."""
    org_event = _make_event(
        organizer=_organizer(),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.NEEDS_ACTION)],
    )
    source = _make_source(events=[org_event])
    module = _build_module({"cal-key": source})

    replier = _attendee("attendee@example.com", AttendeeStatus.ACCEPTED)
    replier.sent_by = "assistant@example.com"
    raw = _build_imip_bytes(_make_event(organizer=_organizer(), attendees=[replier]), "REPLY")

    with pytest.raises(RequestException) as exc_info:
        module.process_imip_reply(_fake_user(), raw, "stranger@example.com")

    assert exc_info.value.error == err.ERROR_CALENDAR_IMIP_REPLY_SENDER_MISMATCH
    assert org_event.attendees[0].status == AttendeeStatus.NEEDS_ACTION


def test_reply_delegate_answering_for_two_attendees_is_rejected():
    """One delegate answering for two attendees at once leaves who is answering undecided."""
    org_event = _make_event(
        organizer=_organizer(),
        attendees=[_attendee("boss1@example.com"), _attendee("boss2@example.com")],
    )
    source = _make_source(events=[org_event])
    module = _build_module({"cal-key": source})

    first = _attendee("boss1@example.com", AttendeeStatus.ACCEPTED)
    first.sent_by = "assistant@example.com"
    second = _attendee("boss2@example.com", AttendeeStatus.DECLINED)
    second.sent_by = "assistant@example.com"
    raw = _build_imip_bytes(_make_event(organizer=_organizer(), attendees=[first, second]), "REPLY")

    with pytest.raises(RequestException) as exc_info:
        module.process_imip_reply(_fake_user(), raw, "assistant@example.com")

    assert exc_info.value.error == err.ERROR_CALENDAR_IMIP_REPLY_SENDER_MISMATCH


def test_reply_echoing_the_guest_list_applies_only_the_sender():
    """Clients commonly echo the whole guest list - only the sender's own answer counts."""
    org_event = _make_event(
        organizer=_organizer(),
        attendees=[
            _attendee("attendee@example.com", AttendeeStatus.NEEDS_ACTION),
            _attendee("other@example.com", AttendeeStatus.NEEDS_ACTION),
        ],
    )
    source = _make_source(events=[org_event])
    module = _build_module({"cal-key": source})

    reply_event = _make_event(
        organizer=_organizer(),
        attendees=[
            _attendee("attendee@example.com", AttendeeStatus.ACCEPTED),
            _attendee("other@example.com", AttendeeStatus.DECLINED),
        ],
    )
    raw = _build_imip_bytes(reply_event, "REPLY")

    result = module.process_imip_reply(_fake_user(), raw, "attendee@example.com")

    assert result.attendance_status_for("attendee@example.com") == AttendeeStatus.ACCEPTED
    assert result.attendance_status_for("other@example.com") == AttendeeStatus.NEEDS_ACTION


def test_reply_without_sequence_is_ignored_on_a_revised_event():
    """An omitted SEQUENCE means revision 0 (RFC 5545 §3.8.7.4), so it is stale like any other."""
    org_event = _make_event(
        sequence=4,
        organizer=_organizer(),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.NEEDS_ACTION)],
    )
    source = _make_source(events=[org_event])
    module = _build_module({"cal-key": source})

    reply_event = _make_event(
        sequence=0,
        organizer=_organizer(),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.ACCEPTED)],
    )
    raw = _build_imip_bytes(reply_event, "REPLY")

    assert module.process_imip_reply(_fake_user(), raw, "attendee@example.com") is None
    assert org_event.attendees[0].status == AttendeeStatus.NEEDS_ACTION
    assert len(source.updated) == 0


def test_reply_to_a_non_organizer_copy_is_ignored():
    """Responses are recorded on the organizer's copy only."""
    org_event = _make_event(
        organizer=_organizer("someone.else@example.com"),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.NEEDS_ACTION)],
    )
    source = _make_source(events=[org_event])
    module = _build_module({"cal-key": source})

    reply_event = _make_event(
        organizer=_organizer("someone.else@example.com"),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.ACCEPTED)],
    )
    raw = _build_imip_bytes(reply_event, "REPLY")

    assert module.process_imip_reply(_fake_user(), raw, "attendee@example.com") is None
    assert org_event.attendees[0].status == AttendeeStatus.NEEDS_ACTION


def test_reply_on_obsolete_revision_is_ignored():
    """A reply to a slot the organizer has since moved carries the old SEQUENCE."""
    org_event = _make_event(
        sequence=2,
        organizer=_organizer(),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.NEEDS_ACTION)],
    )
    source = _make_source(events=[org_event])
    module = _build_module({"cal-key": source})

    reply_event = _make_event(
        sequence=1,
        organizer=_organizer(),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.ACCEPTED)],
    )
    raw = _build_imip_bytes(reply_event, "REPLY")

    assert module.process_imip_reply(_fake_user(), raw, "attendee@example.com") is None
    assert org_event.attendees[0].status == AttendeeStatus.NEEDS_ACTION
    assert len(source.updated) == 0


def test_reply_from_someone_dropped_from_the_occurrence_is_rejected():
    """On the guest list of the series but not of the targeted instance: the targeted row arbitrates."""
    master = _make_event(
        organizer=_organizer(),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.NEEDS_ACTION)],
    )
    source = _make_source(events=[master])
    # The organizer already detached that date and dropped the attendee from it.
    source.occurrences[(master.uid, _dt(2037, 6, 8, 9))] = _make_event(
        key="occ-key", recurrence_id=_dt(2037, 6, 8, 9),
        organizer=_organizer(), attendees=[_attendee("someone.else@example.com")],
    )
    module = _build_module({"cal-key": source})

    reply_event = _make_event(
        recurrence_id=_dt(2037, 6, 8, 9),
        organizer=_organizer(),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.ACCEPTED)],
    )
    raw = _build_imip_bytes(reply_event, "REPLY")

    with pytest.raises(RequestException) as exc_info:
        module.process_imip_reply(_fake_user(), raw, "attendee@example.com")

    assert exc_info.value.error == err.ERROR_CALENDAR_IMIP_REPLY_SENDER_MISMATCH
    assert len(source.updated) == 0


def test_reply_to_a_cancelled_slot_is_swallowed():
    """The refusal raised by the core is converted to a silent drop on the mail path."""
    master = _make_event(
        organizer=_organizer(),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.NEEDS_ACTION)],
        recurrence_exceptions=[_dt(2026, 6, 8, 9)],
    )
    source = _make_source(events=[master])
    module = _build_module({"cal-key": source})

    reply_event = _make_event(
        recurrence_id=_dt(2026, 6, 8, 9),
        organizer=_organizer(),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.ACCEPTED)],
    )
    raw = _build_imip_bytes(reply_event, "REPLY")

    assert module.process_imip_reply(_fake_user(), raw, "attendee@example.com") is None
    assert source.occurrences == {}
    assert len(source.updated) == 0


def test_reply_refused_does_not_detach_the_occurrence():
    """Detaching punches an EXDATE hole in the master - a refused reply must not fragment the series."""
    master = _make_event(
        sequence=4,
        organizer=_organizer(),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.NEEDS_ACTION)],
    )
    source = _make_source(events=[master])
    module = _build_module({"cal-key": source})

    reply_event = _make_event(
        sequence=1,
        recurrence_id=_dt(2026, 6, 8, 9),
        organizer=_organizer(),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.DECLINED)],
    )
    raw = _build_imip_bytes(reply_event, "REPLY")

    assert module.process_imip_reply(_fake_user(), raw, "attendee@example.com") is None
    assert source.occurrences == {}
    assert len(source.updated) == 0


def test_reply_with_recurrence_id_targets_the_occurrence():
    """Declining one occurrence must not touch the whole series."""
    master = _make_event(
        organizer=_organizer(),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.NEEDS_ACTION)],
    )
    source = _make_source(events=[master])
    module = _build_module({"cal-key": source})

    reply_event = _make_event(
        recurrence_id=_dt(2026, 6, 8, 9),
        organizer=_organizer(),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.DECLINED)],
    )
    raw = _build_imip_bytes(reply_event, "REPLY")

    result = module.process_imip_reply(_fake_user(), raw, "attendee@example.com")

    assert result.recurrence_id == _dt(2026, 6, 8, 9)
    assert result.attendees[0].status == AttendeeStatus.DECLINED
    assert master.attendees[0].status == AttendeeStatus.NEEDS_ACTION


def test_reply_wrong_method_raises():
    event = _make_event()
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    raw = _build_imip_bytes(event, "REQUEST")
    with pytest.raises(RequestException) as exc_info:
        module.process_imip_reply(_fake_user(), raw, "x@example.com")
    assert exc_info.value.error == err.ERROR_CALENDAR_IMIP_INVALID_REQUEST


def test_reply_for_unknown_event_is_ignored():
    """Aligned on CANCEL: an orphan reply is dropped, not raised - the worker sweeps whole mailboxes."""
    source = _make_source(events=[])
    module = _build_module({"cal-key": source})
    event = _make_event(organizer=_organizer(), attendees=[_attendee()])
    raw = _build_imip_bytes(event, "REPLY")

    assert module.process_imip_reply(_fake_user(), raw, "attendee@example.com") is None


def test_reply_does_not_increment_sequence():
    """PARTSTAT update must not change SEQUENCE (RFC 5545 §3.8.7.4)."""
    org_event = _make_event(
        sequence=5,
        organizer=_organizer(),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.NEEDS_ACTION)],
    )
    source = _make_source(events=[org_event])
    module = _build_module({"cal-key": source})

    reply_event = _make_event(
        sequence=5,
        organizer=_organizer(),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.ACCEPTED)],
    )
    raw = _build_imip_bytes(reply_event, "REPLY")
    result = module.process_imip_reply(_fake_user(), raw, "attendee@example.com")
    assert result.sequence == 5


def test_request_with_recurrence_id_lands_on_the_occurrence_not_the_master():
    """A single-instance REQUEST has no RRULE: applied to the master it would collapse the series."""
    master = _make_event(
        sequence=1, organizer=_organizer(),
        recurrence_rule=CalRecurrenceRule(frequency=RecurrenceFrequency.DAILY, count=10),
    )
    source = _make_source(events=[master], user_uid="attendee@example.com")
    module = _build_module({"cal-key": source})

    update = _make_event(
        sequence=2, recurrence_id=_dt(2037, 6, 8, 9), organizer=_organizer(),
        title="Moved instance", date_start=_dt(2037, 6, 8, 14), date_end=_dt(2037, 6, 8, 15),
    )
    raw = _build_imip_bytes(update, "REQUEST")

    result = module.process_imip_request(_fake_user("attendee@example.com"), raw, "organizer@example.com")

    assert result.recurrence_id == _dt(2037, 6, 8, 9)
    assert result.title == "Moved instance"
    assert master.recurrence_rule is not None
    assert master.title == "Meeting"


def test_reply_from_an_occurrence_only_attendee_is_accepted():
    """Invited to a single occurrence: absent from the master list, present on the detached row."""
    master = _make_event(organizer=_organizer(), attendees=[])
    source = _make_source(events=[master])
    occ = _make_event(
        key="occ-key", recurrence_id=_dt(2037, 6, 8, 9), organizer=_organizer(),
        attendees=[_attendee("guest@example.com", AttendeeStatus.NEEDS_ACTION)],
    )
    source.occurrences[(master.uid, _dt(2037, 6, 8, 9))] = occ
    module = _build_module({"cal-key": source})

    reply_event = _make_event(
        recurrence_id=_dt(2037, 6, 8, 9), organizer=_organizer(),
        attendees=[_attendee("guest@example.com", AttendeeStatus.ACCEPTED)],
    )
    raw = _build_imip_bytes(reply_event, "REPLY")

    result = module.process_imip_reply(_fake_user(), raw, "guest@example.com")

    assert result.attendees[0].status == AttendeeStatus.ACCEPTED


# ========== Tests for process_imip_request ==========

def test_request_inserts_new_event():
    source = _make_source(events=[], user_uid="attendee@example.com")
    module = _build_module({"cal-key": source})

    event = _make_event(organizer=_organizer(), attendees=[_attendee()])
    raw = _build_imip_bytes(event, "REQUEST")

    result = module.process_imip_request(_fake_user("attendee@example.com"), raw, "organizer@example.com")

    assert len(source.inserted) == 1
    assert result.uid == "evt@example.com"


def test_request_inserts_new_event_in_default_calendar():
    source = _make_source(key="default-key", events=[], user_uid="attendee@example.com")
    module = _build_module({"default-key": source}, default_key="default-key")

    event = _make_event(organizer=_organizer(), attendees=[_attendee()])
    raw = _build_imip_bytes(event, "REQUEST")

    module.process_imip_request(_fake_user("attendee@example.com"), raw, "organizer@example.com")

    assert source.inserted[0].calendar_key == "default-key"


def test_request_updates_existing_event():
    existing = _make_event(title="Old Title", sequence=1, organizer=_organizer())
    source = _make_source(events=[existing], user_uid="attendee@example.com")
    module = _build_module({"cal-key": source})

    updated = _make_event(title="New Title", sequence=2)
    raw = _build_imip_bytes(updated, "REQUEST")

    result = module.process_imip_request(_fake_user("attendee@example.com"), raw, "organizer@example.com")

    assert result.title == "New Title"
    assert len(source.updated) == 1


def test_request_stale_sequence_ignored():
    existing = _make_event(title="Current", sequence=5, organizer=_organizer())
    source = _make_source(events=[existing], user_uid="attendee@example.com")
    module = _build_module({"cal-key": source})

    stale = _make_event(title="Stale", sequence=3)
    raw = _build_imip_bytes(stale, "REQUEST")

    result = module.process_imip_request(_fake_user("attendee@example.com"), raw, "organizer@example.com")

    assert result.title == "Current"
    assert len(source.updated) == 0


def test_request_does_not_overwrite_reminders():
    personal_reminder = CalReminder(method=ReminderMethod.POPUP, minutes_before=15)
    existing = _make_event(sequence=1, reminders=[personal_reminder], organizer=_organizer())
    source = _make_source(events=[existing], user_uid="attendee@example.com")
    module = _build_module({"cal-key": source})

    organizer_event = _make_event(
        title="Updated",
        sequence=2,
        reminders=[CalReminder(method=ReminderMethod.EMAIL, minutes_before=60)],
    )
    raw = _build_imip_bytes(organizer_event, "REQUEST")

    module.process_imip_request(_fake_user("attendee@example.com"), raw, "organizer@example.com")

    saved = source.updated[0]
    assert len(saved.reminders) == 1
    assert saved.reminders[0].minutes_before == 15


def test_request_does_not_overwrite_show_as():
    existing = _make_event(sequence=1, show_as=ShowAs.FREE, organizer=_organizer())
    source = _make_source(events=[existing], user_uid="attendee@example.com")
    module = _build_module({"cal-key": source})
    raw = _build_imip_bytes(_make_event(title="Updated", sequence=2, show_as=ShowAs.BUSY), "REQUEST")

    module.process_imip_request(_fake_user("attendee@example.com"), raw, "organizer@example.com")

    assert source.updated[0].show_as == ShowAs.FREE


def test_request_no_default_calendar_raises():
    """If the event is not in any calendar and the user has no default calendar, raise NOT_FOUND."""
    module = _build_module({}, default_key="nonexistent")
    event = _make_event(organizer=_organizer(), attendees=[_attendee()])
    raw = _build_imip_bytes(event, "REQUEST")
    with pytest.raises(RequestException) as exc_info:
        module.process_imip_request(_fake_user("attendee@example.com"), raw, "organizer@example.com")
    assert exc_info.value.error == err.ERROR_CALENDAR_NOT_FOUND


def test_request_wrong_method_raises():
    source = _make_source(events=[])
    module = _build_module({"cal-key": source})
    event = _make_event()
    raw = _build_imip_bytes(event, "CANCEL")
    with pytest.raises(RequestException) as exc_info:
        module.process_imip_request(_fake_user(), raw, "x@example.com")
    assert exc_info.value.error == err.ERROR_CALENDAR_IMIP_INVALID_REQUEST


# ========== Tests for process_imip_cancel ==========

def test_cancel_full_deletes_event():
    event = _make_event(organizer=_organizer())
    source = _make_source(events=[event], user_uid="attendee@example.com")
    module = _build_module({"cal-key": source})

    cancel_event = _make_event()
    raw = _build_imip_bytes(cancel_event, "CANCEL")

    module.process_imip_cancel(_fake_user("attendee@example.com"), raw, "organizer@example.com")

    assert "evt@example.com" in source.deleted_uids


def test_cancel_partial_adds_exdate():
    recid = _dt(2026, 6, 8, 9)
    master = _make_event(recurrence_exceptions=[], organizer=_organizer())
    source = _make_source(events=[master], user_uid="attendee@example.com")
    module = _build_module({"cal-key": source})

    cancel_event = _make_event(recurrence_id=recid)
    raw = _build_imip_bytes(cancel_event, "CANCEL")

    module.process_imip_cancel(_fake_user("attendee@example.com"), raw, "organizer@example.com")

    saved = source.updated[0]
    assert recid in saved.recurrence_exceptions
    assert len(source.deleted_uids) == 0


def test_cancel_partial_idempotent():
    """Sending the same partial CANCEL twice should not duplicate the EXDATE."""
    recid = _dt(2026, 6, 8, 9)
    master = _make_event(recurrence_exceptions=[recid], organizer=_organizer())
    source = _make_source(events=[master], user_uid="attendee@example.com")
    module = _build_module({"cal-key": source})

    cancel_event = _make_event(recurrence_id=recid)
    raw = _build_imip_bytes(cancel_event, "CANCEL")

    module.process_imip_cancel(_fake_user("attendee@example.com"), raw, "organizer@example.com")

    # Already in EXDATE - should not update
    assert len(source.updated) == 0


def test_cancel_event_not_found_ignored():
    source = _make_source(events=[])
    module = _build_module({"cal-key": source})

    event = _make_event()
    raw = _build_imip_bytes(event, "CANCEL")

    # Should not raise
    module.process_imip_cancel(_fake_user(), raw, "organizer@example.com")
    assert len(source.deleted_uids) == 0


def test_cancel_rejected_when_sender_not_organizer():
    event = _make_event(organizer=_organizer())
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    raw = _build_imip_bytes(event, "CANCEL")
    with pytest.raises(RequestException) as exc_info:
        module.process_imip_cancel(_fake_user(), raw, "attacker@example.com")
    assert exc_info.value.error == err.ERROR_CALENDAR_IMIP_SENDER_MISMATCH
    assert source.deleted_uids == []


def test_request_update_rejected_when_sender_not_organizer():
    existing = _make_event(title="Original", sequence=1, organizer=_organizer())
    source = _make_source(events=[existing])
    module = _build_module({"cal-key": source})
    forged = _make_event(title="Hijacked", sequence=2, organizer=_organizer("attacker@example.com"))
    raw = _build_imip_bytes(forged, "REQUEST")
    with pytest.raises(RequestException) as exc_info:
        module.process_imip_request(_fake_user(), raw, "attacker@example.com")
    assert exc_info.value.error == err.ERROR_CALENDAR_IMIP_SENDER_MISMATCH
    assert source.updated == []


def test_cancel_wrong_method_raises():
    event = _make_event()
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    raw = _build_imip_bytes(event, "REPLY")
    with pytest.raises(RequestException) as exc_info:
        module.process_imip_cancel(_fake_user(), raw, "x@example.com")
    assert exc_info.value.error == err.ERROR_CALENDAR_IMIP_INVALID_REQUEST


# ========== Tests for process_imip (method dispatch facade) ==========

def test_process_imip_dispatches_reply():
    org_event = _make_event(
        organizer=_organizer(),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.NEEDS_ACTION)],
    )
    source = _make_source(events=[org_event])
    module = _build_module({"cal-key": source})
    reply_event = _make_event(
        organizer=_organizer(),
        attendees=[_attendee("attendee@example.com", AttendeeStatus.ACCEPTED)],
    )
    raw = _build_imip_bytes(reply_event, "REPLY")

    result = module.process_imip(_fake_user(), raw, "attendee@example.com")

    assert result is not None
    assert result.attendees[0].status == AttendeeStatus.ACCEPTED


def test_process_imip_dispatches_cancel():
    event = _make_event(organizer=_organizer(), attendees=[_attendee()])
    source = _make_source(events=[event], user_uid="attendee@example.com")
    module = _build_module({"cal-key": source})
    raw = _build_imip_bytes(event, "CANCEL")

    result = module.process_imip(_fake_user("attendee@example.com"), raw, "organizer@example.com")

    assert result is None
    assert source.deleted_uids == [event.uid]


def test_process_imip_unknown_method_is_noop():
    source = _make_source(events=[])
    module = _build_module({"cal-key": source})
    raw = b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:x\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"

    result = module.process_imip(_fake_user(), raw, "someone@example.com")

    assert result is None
    assert source.updated == []
    assert source.deleted_uids == []
    assert source.inserted == []


# ========== Tests for COUNTER and DECLINECOUNTER received ==========

def test_counter_records_the_answer_and_the_proposal():
    """A COUNTER carries the answer of the attendee, applied as a REPLY, and the start it proposes, its DTSTART."""
    org_event = _make_event(organizer=_organizer(), attendees=[_attendee()])
    source = _make_source(events=[org_event])
    module = _build_module({"cal-key": source})
    counter = _make_event(
        organizer=_organizer(),
        attendees=[_attendee(status=AttendeeStatus.TENTATIVE)],
        date_start=_dt(2026, 6, 1, 11),
        date_end=_dt(2026, 6, 1, 12),
    )

    result = module.process_imip(_fake_user(), _build_imip_bytes(counter, "COUNTER"), "attendee@example.com")

    assert (result.attendees[0].status, result.proposed_start_for("attendee@example.com")) == (
        AttendeeStatus.TENTATIVE,
        _dt(2026, 6, 1, 11),
    )
    assert result.date_start == _dt(2026, 6, 1, 9)


def test_counter_to_a_non_organizer_copy_is_ignored():
    org_event = _make_event(organizer=_organizer("someone.else@example.com"), attendees=[_attendee()])
    module = _build_module({"cal-key": _make_source(events=[org_event])})
    counter = _make_event(organizer=_organizer("someone.else@example.com"), attendees=[_attendee()])

    assert module.process_imip(_fake_user(), _build_imip_bytes(counter, "COUNTER"), "attendee@example.com") is None
    assert org_event.proposed_start_for("attendee@example.com") is None


@pytest.mark.parametrize("method", ["REPLY", "COUNTER"])
def test_answer_to_an_organizer_under_an_alias(method):
    # Apple Calendar organizes under any address the server announces, an alias of the account included
    org_event = _make_event(organizer=_organizer("alias@example.com"), attendees=[_attendee()])
    module = _build_module({"cal-key": _make_source(events=[org_event])})
    answer = _make_event(
        organizer=_organizer("alias@example.com"), attendees=[_attendee(status=AttendeeStatus.ACCEPTED)]
    )
    calendar_user = _fake_user()
    calendar_user.owner.extra_mail = ["Alias@example.com"]

    result = module.process_imip(calendar_user, _build_imip_bytes(answer, method), "attendee@example.com")

    assert result.attendees[0].status == AttendeeStatus.ACCEPTED


def test_counter_from_a_stranger_is_rejected():
    org_event = _make_event(organizer=_organizer(), attendees=[_attendee()])
    module = _build_module({"cal-key": _make_source(events=[org_event])})
    counter = _make_event(organizer=_organizer(), attendees=[_attendee("stranger@example.com")])

    with pytest.raises(RequestException) as exc_info:
        module.process_imip(_fake_user(), _build_imip_bytes(counter, "COUNTER"), "stranger@example.com")
    assert exc_info.value.error == err.ERROR_CALENDAR_IMIP_REPLY_SENDER_MISMATCH


def _proposing_copy():
    proposing = dataclasses.replace(_attendee(status=AttendeeStatus.TENTATIVE), proposed_date_start=_dt(2026, 6, 1, 11))
    return _make_event(organizer=_organizer(), attendees=[proposing])


def test_declinecounter_drops_the_proposal():
    copy = _proposing_copy()
    source = _make_source(events=[copy], user_uid="attendee@example.com")
    module = _build_module({"cal-key": source})
    declined = _make_event(organizer=_organizer(), attendees=[_attendee()])

    module.process_imip(_fake_user("attendee@example.com"), _build_imip_bytes(declined, "DECLINECOUNTER"),
                        "organizer@example.com")

    assert (copy.proposed_start_for("attendee@example.com"), copy.attendees[0].status) == (
        None,
        AttendeeStatus.TENTATIVE,
    )
    assert len(source.updated) == 1


def test_declinecounter_from_another_sender_is_rejected():
    copy = _proposing_copy()
    module = _build_module({"cal-key": _make_source(events=[copy], user_uid="attendee@example.com")})
    declined = _make_event(organizer=_organizer(), attendees=[_attendee()])

    with pytest.raises(RequestException):
        module.process_imip(_fake_user("attendee@example.com"), _build_imip_bytes(declined, "DECLINECOUNTER"),
                            "stranger@example.com")
    assert copy.proposed_start_for("attendee@example.com") == _dt(2026, 6, 1, 11)


def test_declinecounter_older_than_the_last_answer_is_ignored():
    """The attendee proposed again after the organizer declined: the decline opened late leaves the new proposal."""
    copy = _proposing_copy()
    # The new proposal is later than the decline, stamped with the time it is written
    copy.attendees[0].reply_dtstamp = _dt(2099, 1, 1)
    source = _make_source(events=[copy], user_uid="attendee@example.com")
    module = _build_module({"cal-key": source})
    declined = _make_event(organizer=_organizer(), attendees=[_attendee()])

    module.process_imip(_fake_user("attendee@example.com"), _build_imip_bytes(declined, "DECLINECOUNTER"),
                        "organizer@example.com")

    assert copy.proposed_start_for("attendee@example.com") == _dt(2026, 6, 1, 11)


def test_counter_for_a_task_is_ignored():
    """A task holds no time proposed: a COUNTER for one changes nothing."""
    org_task = _make_event(organizer=_organizer(), attendees=[_attendee()], component_type=ComponentType.TASK)
    source = _make_source(events=[org_task])
    module = _build_module({"cal-key": source})
    counter = _make_event(
        organizer=_organizer(),
        attendees=[_attendee(status=AttendeeStatus.TENTATIVE)],
        date_start=_dt(2026, 6, 1, 11),
        date_end=_dt(2026, 6, 1, 12),
    )

    assert module.process_imip(_fake_user(), _build_imip_bytes(counter, "COUNTER"), "attendee@example.com") is None
    assert source.updated == []


# ========== Tests for the detached occurrences of a REQUEST ==========


def _series(**kwargs):
    return _make_event(
        organizer=_organizer(),
        attendees=[_attendee()],
        recurrence_rule=CalRecurrenceRule(frequency=RecurrenceFrequency.DAILY, count=10),
        **kwargs,
    )


def _moved(**kwargs):
    return _make_event(
        organizer=_organizer(),
        attendees=[_attendee()],
        recurrence_id=_dt(2026, 6, 3, 9),
        title="Moved",
        date_start=_dt(2026, 6, 3, 14),
        date_end=_dt(2026, 6, 3, 15),
        **kwargs,
    )


def test_request_writes_the_occurrences_of_a_new_series():
    """The occurrence a REQUEST carries with its series is written: read alone, the series would show it at its
    former time."""
    source = _make_source(events=[], user_uid="attendee@example.com")
    module = _build_module({"cal-key": source})
    raw = _serializer.build_imip([_series(), _moved()], "REQUEST").encode("utf-8")

    result = module.process_imip_request(_fake_user("attendee@example.com"), raw, "organizer@example.com")

    assert (result.recurrence_id, len(source.inserted)) == (None, 1)
    occurrence = source.occurrences[("evt@example.com", _dt(2026, 6, 3, 9))]
    assert (occurrence.title, occurrence.date_start) == ("Moved", _dt(2026, 6, 3, 14))


def test_request_occurrence_older_than_its_series_written():
    """An occurrence whose SEQUENCE is lower than the one of the series it comes with is as current as that series:
    it is compared with the occurrence already detached only."""
    source = _make_source(events=[_series(sequence=1)], user_uid="attendee@example.com")
    module = _build_module({"cal-key": source})
    raw = _serializer.build_imip([_series(sequence=3), _moved(sequence=2)], "REQUEST").encode("utf-8")

    module.process_imip_request(_fake_user("attendee@example.com"), raw, "organizer@example.com")

    assert source.occurrences[("evt@example.com", _dt(2026, 6, 3, 9))].title == "Moved"


def test_request_stale_series_ignores_its_occurrences():
    source = _make_source(events=[_series(sequence=5)], user_uid="attendee@example.com")
    module = _build_module({"cal-key": source})
    raw = _serializer.build_imip([_series(sequence=3), _moved(sequence=3)], "REQUEST").encode("utf-8")

    module.process_imip_request(_fake_user("attendee@example.com"), raw, "organizer@example.com")

    assert not source.occurrences
    assert not source.updated


def test_request_occurrence_older_than_the_one_detached_ignored():
    """An occurrence coming with its series is compared with the occurrence already detached."""
    source = _make_source(events=[_series(sequence=5)], user_uid="attendee@example.com")
    detached = dataclasses.replace(_moved(key="occ-key", sequence=6), title="Detached")
    source.occurrences[("evt@example.com", _dt(2026, 6, 3, 9))] = detached
    module = _build_module({"cal-key": source})
    raw = _serializer.build_imip([_series(sequence=5), _moved(sequence=5)], "REQUEST").encode("utf-8")

    module.process_imip_request(_fake_user("attendee@example.com"), raw, "organizer@example.com")

    assert detached.title == "Detached"


# ========== Tests for the lock of the event ==========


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


@pytest.mark.parametrize("method", ["REPLY", "REQUEST"])
def test_message_applied_under_the_lock_of_the_event(method):
    """An answer received is written into the copy of the organizer, an invitation into the one of the attendee, under
    the lock of the event: the answers of the other attendees are written into the same copies."""
    stored = _make_event(organizer=_organizer(), attendees=[_attendee("attendee@example.com")])
    # The organizer receives the answer, the attendee the invitation
    owner = "organizer@example.com" if method == "REPLY" else "attendee@example.com"
    source = _make_source(events=[stored], user_uid=owner)
    module = _build_module({"cal-key": source})
    cache = _FakeCache()
    module._imip = ImipProcessor(module._sources, cache=cache)
    writes = []
    update_event = source.update_event
    source.update_event = lambda written: (writes.append(set(cache.keys)), update_event(written))
    received = _make_event(
        organizer=_organizer(), sequence=2, attendees=[_attendee("attendee@example.com", AttendeeStatus.ACCEPTED)]
    )
    sender = "attendee@example.com" if method == "REPLY" else "organizer@example.com"

    module.process_imip(_fake_user(owner), _build_imip_bytes(received, method), sender)

    assert writes and all(held == {"calendar_event_lock:evt@example.com"} for held in writes)
    assert not cache.keys


# ========== Messages of an attendee: its own calendars, its answers kept ==========

def _calendar_of(user_uid, key, events=None, is_default=False):
    cal = CalCalendar(key=key, user_uid=user_uid, name="Cal", ctag=0, is_default=is_default)
    return FakeImipSource(cal, events=events)


def _copy_answered():
    return _make_event(organizer=_organizer(), attendees=[
        _attendee("attendee@example.com", AttendeeStatus.ACCEPTED),
        _attendee("other@example.com", AttendeeStatus.DECLINED),
        _attendee("third@example.com", AttendeeStatus.NEEDS_ACTION),
    ])


def test_request_of_the_same_revision_keeps_the_answers_given_since():
    """An invitation opened again carries the answers of when it was sent: the one of the owner and the ones it gives
    as NEEDS-ACTION stay as held, an answer it carries for another attendee is applied."""
    source = _calendar_of("attendee@example.com", "cal-key", events=[_copy_answered()], is_default=True)
    module = _build_module({"cal-key": source})
    opened = _make_event(organizer=_organizer(), attendees=[
        _attendee("attendee@example.com"),
        _attendee("other@example.com"),
        _attendee("third@example.com", AttendeeStatus.TENTATIVE),
    ])

    result = module.process_imip_request(_fake_user("attendee@example.com"), _build_imip_bytes(opened, "REQUEST"),
                                         "organizer@example.com")

    assert [(a.email, a.status) for a in result.attendees] == [
        ("attendee@example.com", AttendeeStatus.ACCEPTED),
        ("other@example.com", AttendeeStatus.DECLINED),
        ("third@example.com", AttendeeStatus.TENTATIVE),
    ]


def test_request_of_a_new_revision_takes_its_answers():
    source = _calendar_of("attendee@example.com", "cal-key", events=[_copy_answered()], is_default=True)
    module = _build_module({"cal-key": source})
    revised = _make_event(sequence=2, organizer=_organizer(), attendees=[_attendee("attendee@example.com")])

    result = module.process_imip_request(_fake_user("attendee@example.com"), _build_imip_bytes(revised, "REQUEST"),
                                         "organizer@example.com")

    assert [(a.email, a.status) for a in result.attendees] == [("attendee@example.com", AttendeeStatus.NEEDS_ACTION)]


def test_request_not_applied_to_the_copy_of_a_calendar_shared_with_the_owner():
    """The copy of the person who shares a calendar with the owner is not the owner's: the owner gets its own."""
    shared = _calendar_of("boss@example.com", "boss-cal", events=[_copy_answered()])
    own = _calendar_of("attendee@example.com", "cal-key", is_default=True)
    module = _build_module({"boss-cal": shared, "cal-key": own})
    invitation = _make_event(title="Renamed", organizer=_organizer(), attendees=[_attendee("attendee@example.com")])

    module.process_imip_request(_fake_user("attendee@example.com"), _build_imip_bytes(invitation, "REQUEST"),
                                "organizer@example.com")

    assert shared.updated == []
    assert [event.title for event in own.inserted] == ["Renamed"]


def test_cancel_not_applied_to_the_copy_of_a_calendar_shared_with_the_owner():
    shared = _calendar_of("boss@example.com", "boss-cal", events=[_copy_answered()])
    module = _build_module({"boss-cal": shared, "cal-key": _calendar_of("attendee@example.com", "cal-key")})

    module.process_imip_cancel(_fake_user("attendee@example.com"), _build_imip_bytes(_copy_answered(), "CANCEL"),
                               "organizer@example.com")

    assert shared.deleted_uids == []


def test_declinecounter_not_applied_to_the_copy_of_a_calendar_shared_with_the_owner():
    shared = _calendar_of("boss@example.com", "boss-cal", events=[_proposing_copy()])
    module = _build_module({"boss-cal": shared, "cal-key": _calendar_of("attendee@example.com", "cal-key")})
    declined = _make_event(organizer=_organizer(), attendees=[_attendee()])

    result = module.process_imip(_fake_user("attendee@example.com"), _build_imip_bytes(declined, "DECLINECOUNTER"),
                                 "organizer@example.com")

    assert (result, shared.updated) == (None, [])


# ========== Messages opened by the organizer that sent them ==========

def test_request_opened_by_its_organizer_leaves_its_event():
    """The organizer opens the invitation it sent: its event, changed since, is not rewritten."""
    held = _make_event(title="Renamed since", organizer=_organizer(), attendees=[_attendee()])
    source = _make_source(events=[held])
    module = _build_module({"cal-key": source})
    sent = _make_event(organizer=_organizer(), attendees=[_attendee()])

    result = module.process_imip_request(_fake_user(), _build_imip_bytes(sent, "REQUEST"), "organizer@example.com")

    assert (result, source.updated, held.title) == (None, [], "Renamed since")


def test_request_opened_by_its_organizer_after_deleting_its_event():
    source = _make_source(events=[])
    module = _build_module({"cal-key": source})
    sent = _make_event(organizer=_organizer(), attendees=[_attendee()])

    result = module.process_imip_request(_fake_user(), _build_imip_bytes(sent, "REQUEST"), "organizer@example.com")

    assert (result, source.inserted) == (None, [])


def test_cancel_opened_by_its_organizer_leaves_its_event():
    """The cancellation sent to an attendee taken off the event, opened by the organizer, deletes nothing."""
    event = _make_event(organizer=_organizer(), attendees=[_attendee()])
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})

    module.process_imip_cancel(_fake_user(), _build_imip_bytes(event, "CANCEL"), "organizer@example.com")

    assert source.deleted_uids == []


def test_declinecounter_opened_by_its_organizer_is_ignored():
    copy = _proposing_copy()
    module = _build_module({"cal-key": _make_source(events=[copy])})
    declined = _make_event(organizer=_organizer(), attendees=[_attendee()])

    result = module.process_imip(_fake_user(), _build_imip_bytes(declined, "DECLINECOUNTER"), "organizer@example.com")

    assert (result, copy.proposed_start_for("attendee@example.com")) == (None, _dt(2026, 6, 1, 11))


# ========== Tests for an invitation whose copy was removed ==========

class RemovedCopySource(FakeImipSource):
    """A calendar its owner removed copies of events from: the last copy removed, by UID."""

    def __init__(self, calendar, removed):
        super().__init__(calendar)
        self.removed = removed

    def get_removed(self, uid):
        return self.removed.get(uid)


@pytest.mark.parametrize("sequence, removed_since, inserted", [
    (2, timedelta(hours=1), False),
    (3, timedelta(hours=1), True),
    (2, -timedelta(hours=1), True),
])
def test_request_of_a_removed_copy(sequence, removed_since, inserted):
    # The attendee removed its copy of revision 2, declining it or the meeting cancelled: the invitation sent before is
    # not created again, a new revision is, and so is one sent after the removal, as an organizer inviting again
    calendar = CalCalendar(key="cal-key", user_uid="attendee@example.com", name="Cal", ctag=0, is_default=True)
    removed = _make_event(sequence=2, updated_at=datetime.now(timezone.utc) + removed_since)
    source = RemovedCopySource(calendar, {"evt@example.com": removed})
    module = _build_module({"cal-key": source})
    module._sources.get_all_owned.return_value = [source]
    event = _make_event(sequence=sequence, organizer=_organizer(), attendees=[_attendee()])

    result = module.process_imip_request(
        _fake_user("attendee@example.com"), _build_imip_bytes(event, "REQUEST"), "organizer@example.com"
    )

    assert (len(source.inserted), result is not None) == (int(inserted), inserted)


# ========== Tests for the messages refused ==========

@pytest.mark.parametrize("method, sender", [
    ("REQUEST", "organizer@example.com"),
    ("CANCEL", "organizer@example.com"),
    ("REPLY", "attendee@example.com"),
    ("DECLINECOUNTER", "organizer@example.com"),
])
def test_message_on_a_read_only_calendar_refused(method, sender):
    """The copy lies in a calendar that is not written (a subscription): nothing changes there."""
    held = _make_event(organizer=_organizer(), attendees=[_attendee(status=AttendeeStatus.ACCEPTED)])
    source = _make_source(events=[held], writable=False, user_uid="attendee@example.com")
    module = _build_module({"cal-key": source})
    message = _make_event(sequence=1, organizer=_organizer(), attendees=[_attendee(status=AttendeeStatus.DECLINED)])
    with pytest.raises(RequestException) as exc_info:
        module.process_imip(_fake_user("attendee@example.com"), _build_imip_bytes(message, method), sender)
    assert exc_info.value.error == err.ERROR_CALENDAR_NOT_SUPPORTED
    assert (source.updated, source.deleted_uids, source.inserted) == ([], [], [])


def test_new_invitation_from_another_sender_than_its_organizer_refused():
    """A forged invitation, sent by another address than the organizer it names, creates nothing."""
    source = _make_source(events=[], user_uid="attendee@example.com")
    module = _build_module({"cal-key": source})
    forged = _make_event(organizer=_organizer(), attendees=[_attendee()])
    with pytest.raises(RequestException) as exc_info:
        module.process_imip_request(
            _fake_user("attendee@example.com"), _build_imip_bytes(forged, "REQUEST"), "attacker@example.com"
        )
    assert exc_info.value.error == err.ERROR_CALENDAR_IMIP_SENDER_MISMATCH
    assert source.inserted == []


def test_cancel_records_its_sequence_on_the_copy_it_removes():
    """The copy removed keeps the revision of the cancellation: an invitation of an older one, read after, is not
    created again (see test_request_of_a_removed_copy)."""
    held = _make_event(sequence=0, organizer=_organizer())
    source = _make_source(events=[held], user_uid="attendee@example.com")
    module = _build_module({"cal-key": source})
    cancel = _build_imip_bytes(_make_event(sequence=2), "CANCEL")
    module.process_imip_cancel(_fake_user("attendee@example.com"), cancel, "organizer@example.com")
    assert ([event.sequence for event in source.updated], source.deleted_uids) == ([2], ["evt@example.com"])
