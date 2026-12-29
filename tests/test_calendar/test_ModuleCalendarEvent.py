"""Unit tests for ModuleCalendar event CRUD methods."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

from app.module.calendar.model.CalendarUser import CalendarUser

import pytest

from app.module.calendar.CalendarConst import MAX_EVENT_DESCRIPTION_LENGTH, MAX_EVENT_FETCH_DAYS
from app.factory.share.shareCalendar import ShareCalendar
from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.module.calendar.acl.CalendarAclEngine import CalendarAclEngine
from app.module.calendar.imip.ImipProcessor import ImipProcessor
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalEventFile import CalEventFile
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalReminder import CalReminder
from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.CalendarPermissionAction import CalendarPermissionAction
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.model.enums.EventVisibility import EventVisibility
from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.module.calendar.model.enums.ReminderMethod import ReminderMethod
from app.module.calendar.rrule.RecurrenceScopeEngine import EventAction
from app.module.calendar.serializer.CalEventDeserializerIcal import CalEventDeserializerIcal
from app.module.calendar.serializer.CalEventSerializerIcal import CalEventSerializerIcal
from app.module.calendar.serializer.CalEventsDeserializerIcal import CalEventsDeserializerIcal
from app.module.calendar.serializer.CalEventsSerializerIcal import CalEventsSerializerIcal
from app.module.calendar.serializer.CalObjectDeserializerIcal import CalObjectDeserializerIcal
from app.module.calendar.serializer.CalObjectSerializerIcal import CalObjectSerializerIcal
from app.module.calendar.source.CalendarSource import CalendarSource
from app.utils import errors as err
from app.utils.exceptions import RequestException

_UTC = timezone.utc


def _dt(year, month, day, hour=0):
    return datetime(year, month, day, hour, tzinfo=_UTC)


def _make_event(**kwargs):
    defaults = dict(
        uid="evt@example.com",
        title="Test",
        date_start=_dt(2026, 3, 1, 9),
        date_end=_dt(2026, 3, 1, 10),
    )
    defaults.update(kwargs)
    return CalEvent(**defaults)


class FakeCalendarSource(CalendarSource):
    def __init__(self, calendar, events=None, writable=True):
        super().__init__(calendar)
        self._events = {e.key: e for e in (events or [])}
        self._writable = writable
        self.inserted = []
        self.updated = []
        self.deleted_uids = []
        self.deleted_occurrence_keys = []
        self.calendar_updated = False

    def _fetch_events(self, start, end, search=None, object_names=None):
        return list(self._events.values())

    def is_writable(self):
        return self._writable

    def get_event(self, event_key):
        return self._events.get(event_key)

    def insert_event(self, event):
        event.db_id = "generated-id"
        event.key = event.key or "new-key"
        self._events[event.key] = event
        self.inserted.append(event)
        self._calendar.ctag = (self._calendar.ctag or 0) + 1
        return event

    def realign_detached_occurrences(self, uid, old_start, new_start):
        self.realigned = {"uid": uid, "old_start": old_start, "new_start": new_start}
        return []

    def update_event(self, event):
        self._events[event.key] = event
        self.updated.append(event)
        self._calendar.ctag = (self._calendar.ctag or 0) + 1

    def delete_event(self, uid):
        self.deleted_uids.append(uid)
        self._calendar.ctag = (self._calendar.ctag or 0) + 1

    def delete_occurrence(self, occurrence):
        self.deleted_occurrence_keys.append(occurrence.key)
        self._calendar.ctag = (self._calendar.ctag or 0) + 1

    def update_calendar(self, calendar):
        self.calendar_updated = True
        self._calendar = calendar


def _fake_user(uid="user@example.com"):
    user = MagicMock()
    user.uid = uid
    user.mail = uid
    return CalendarUser(user=user, owner=user)


def _build_module(sources: dict):
    """Return a ModuleCalendar with injected sources and mocked infrastructure."""
    module = object.__new__(ModuleCalendar)
    # The processors of the module are built with all its attributes
    module._agent = None
    module._files = MagicMock()
    module._db = MagicMock()
    module._cache = MagicMock()
    module._acl = MagicMock()
    module._acl.sanitize_listing.side_effect = lambda calendar_user, items, calendars, **_kwargs: items
    module._acl.sanitize_events.side_effect = lambda events, permissions: events
    sources_mock = MagicMock()
    sources_mock.get_all.return_value = list(sources.values())
    sources_mock.get_by_key.side_effect = lambda uid, key: sources.get(key)
    sources_mock.get.side_effect = lambda cal: sources.get(cal.key)
    sources_mock.get_default.return_value = None
    sources_mock.find_by_uid.return_value = None

    def _require_event(uid, event_key):
        for s in sources.values():
            ev = s.get_event(event_key)
            if ev is not None:
                return s, ev
        raise RequestException(error=err.ERROR_CALENDAR_EVENT_NOT_FOUND)

    sources_mock.require_event.side_effect = _require_event

    def _get_events(
        uid, start, end, search, calendar_key=None, subscribed_keys=None, listed_shared_keys=None, expand=True,
        object_names=None,
    ):
        if calendar_key is not None:
            source = sources.get(calendar_key)
            if source is None:
                raise RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
            if subscribed_keys is not None and calendar_key not in subscribed_keys:
                return []
            return source.get_all_events(start, end, search, expand=expand, object_names=object_names)
        return [
            e for key, s in sources.items()
            if subscribed_keys is None or key in subscribed_keys
            for e in s.get_all_events(start, end, search)
        ]

    sources_mock.get_all_events.side_effect = _get_events
    module._sources = sources_mock
    module._imip = ImipProcessor(sources_mock)
    module._db = MagicMock()
    return module


def _make_source(key="cal-key", events=None, writable=True):
    cal = CalCalendar(key=key, user_uid="user@example.com", name="My Cal", ctag=0)
    return FakeCalendarSource(cal, events=events, writable=writable)


# ========== get_event ==========

def test_get_event_found():
    event = _make_event(key="evt-key")
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    result = module.get_event(_fake_user(), "evt-key")
    assert result.uid == "evt@example.com"


def test_get_event_not_found_raises():
    source = _make_source()
    module = _build_module({"cal-key": source})
    with pytest.raises(RequestException) as exc_info:
        module.get_event(_fake_user(), "missing-key")
    assert exc_info.value.error == err.ERROR_CALENDAR_EVENT_NOT_FOUND


def test_get_event_searches_all_sources():
    event = _make_event(key="evt-key")
    source1 = _make_source("cal-1")
    source2 = _make_source("cal-2", events=[event])
    module = _build_module({"cal-1": source1, "cal-2": source2})
    result = module.get_event(_fake_user(), "evt-key")
    assert result.uid == "evt@example.com"


def test_get_event_calendar_returns_parent_calendar():
    event = _make_event(key="evt-key")
    source = _make_source("cal-key", events=[event])
    module = _build_module({"cal-key": source})
    calendar = module.get_event_calendar(_fake_user().user, "evt-key")
    assert calendar.key == "cal-key"
    assert calendar.user_uid == "user@example.com"


# ========== create_event ==========

def test_create_event_sets_calendar_key():
    source = _make_source("cal-key")
    module = _build_module({"cal-key": source})
    event = _make_event()
    result = module.create_event(_fake_user(), "cal-key", event, CalOrganizer(email="user@example.com"))
    assert result.calendar_key == source.calendar.key


def test_create_event_generates_uid_when_absent():
    source = _make_source("cal-key")
    module = _build_module({"cal-key": source})
    event = _make_event(uid="")
    module.create_event(_fake_user(), "cal-key", event, CalOrganizer(email="user@example.com"))
    assert event.uid != ""


def test_create_event_preserves_uid_when_present():
    source = _make_source("cal-key")
    module = _build_module({"cal-key": source})
    event = _make_event(uid="existing-uid@example.com")
    module.create_event(_fake_user(), "cal-key", event, CalOrganizer(email="user@example.com"))
    assert event.uid == "existing-uid@example.com"


def test_create_event_bumps_ctag():
    source = _make_source("cal-key")
    module = _build_module({"cal-key": source})
    event = _make_event()
    module.create_event(_fake_user(), "cal-key", event, CalOrganizer(email="user@example.com"))
    assert source.calendar.ctag == 1


def test_create_event_raises_on_acl_denied():
    source = _make_source("cal-key")
    module = _build_module({"cal-key": source})
    module._acl.check_permission.side_effect = RequestException(error=err.ERROR_CALENDAR_ACCESS_DENIED)
    with pytest.raises(RequestException) as exc_info:
        module.create_event(_fake_user(), "cal-key", _make_event(), CalOrganizer(email="user@example.com"))
    assert exc_info.value.error == err.ERROR_CALENDAR_ACCESS_DENIED


def test_create_event_uid_too_long():
    source = _make_source("cal-key")
    module = _build_module({"cal-key": source})
    with pytest.raises(RequestException) as exc_info:
        module.create_event(_fake_user(), "cal-key", _make_event(uid="u" * 513), CalOrganizer(email="user@example.com"))
    assert exc_info.value.error == err.ERROR_CALENDAR_JSON_PARSE_FAILED
    assert source.inserted == []


def test_create_event_raises_on_uid_of_another_event():
    existing = _make_event(key="evt-key", uid="taken@example.com")
    source = _make_source("cal-key", events=[existing])
    source.get_master_event_by_uid = {existing.uid: existing}.get
    module = _build_module({"cal-key": source})
    with pytest.raises(RequestException) as exc_info:
        module.create_event(
            _fake_user(), "cal-key", _make_event(uid="taken@example.com"), CalOrganizer(email="user@example.com")
        )
    assert exc_info.value.error == err.ERROR_CALENDAR_EVENT_DUPLICATE
    assert source.inserted == []


def test_create_event_accepts_occurrence_of_its_series():
    series = _make_event(key="evt-key", uid="series@example.com")
    source = _make_source("cal-key", events=[series])
    source.get_master_event_by_uid = {series.uid: series}.get
    module = _build_module({"cal-key": source})
    occurrence = _make_event(uid="series@example.com", recurrence_id=_dt(2026, 3, 8, 9))
    module.create_event(_fake_user(), "cal-key", occurrence, CalOrganizer(email="user@example.com"))
    assert source.inserted == [occurrence]


def test_create_event_raises_on_occurrence_already_detached():
    series = _make_event(key="evt-key", uid="series@example.com")
    detached = _make_event(key="occ-key", uid="series@example.com", recurrence_id=_dt(2026, 3, 8, 9))
    source = _make_source("cal-key", events=[series, detached])
    source.get_master_event_by_uid = {series.uid: series}.get
    source.get_event_by_recurrence_id = lambda uid, recurrence_id: (
        detached if (uid, recurrence_id) == (detached.uid, detached.recurrence_id) else None
    )
    module = _build_module({"cal-key": source})
    occurrence = _make_event(uid="series@example.com", recurrence_id=_dt(2026, 3, 8, 9))
    with pytest.raises(RequestException) as exc_info:
        module.create_event(_fake_user(), "cal-key", occurrence, CalOrganizer(email="user@example.com"))
    assert exc_info.value.error == err.ERROR_CALENDAR_EVENT_DUPLICATE
    assert source.inserted == []


def test_create_event_raises_on_unknown_calendar():
    module = _build_module({})
    with pytest.raises(RequestException) as exc_info:
        module.create_event(_fake_user(), "nonexistent", _make_event(), CalOrganizer(email="user@example.com"))
    assert exc_info.value.error == err.ERROR_CALENDAR_NOT_FOUND


@pytest.mark.parametrize(
    "organizer, propagated",
    [
        ("owner@example.com", True),
        ("delegate@example.com", True),
        # An invitation an attendee stores: the organizer has sent it, the copies are not the attendee's to make
        ("boss@external.org", False),
    ],
)
def test_create_event_propagated_by_organizer(organizer, propagated):
    owner = _fake_user("owner@example.com").owner
    delegate = _fake_user("delegate@example.com").user
    module = _build_module({"cal-key": _make_source("cal-key")})
    event = _make_event(
        organizer=CalOrganizer(email=organizer),
        attendees=[CalAttendee(email="owner@example.com"), CalAttendee(email="colleague@example.com")],
    )
    module.create_event(
        CalendarUser(user=delegate, owner=owner), "cal-key", event, CalOrganizer(email="owner@example.com")
    )
    assert module._sources.propagate.called is propagated


# ========== update_event ==========

def _merge(event, **kwargs):
    """Simulate deserialize_with_update: copy event and apply kwargs."""
    import dataclasses as _dc
    return _dc.replace(event, **kwargs)


def test_update_event_applies_patch():
    event = _make_event(key="evt-key", title="Old title")
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    result = module.update_event(_fake_user(), "evt-key", _merge(event, title="New title"), CalOrganizer(email="user@example.com"))
    assert result.title == "New title"


def test_update_event_ignores_unknown_fields():
    event = _make_event(key="evt-key")
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    result = module.update_event(_fake_user(), "evt-key", _merge(event), CalOrganizer(email="user@example.com"))
    assert result.uid == "evt@example.com"


def test_update_event_bumps_ctag():
    event = _make_event(key="evt-key")
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    module.update_event(_fake_user(), "evt-key", _merge(event, title="Updated"), CalOrganizer(email="user@example.com"))
    assert source.calendar.ctag == 1


def test_update_event_not_found_raises():
    source = _make_source()
    module = _build_module({"cal-key": source})
    with pytest.raises(RequestException) as exc_info:
        module.update_event(_fake_user(), "missing-key", _make_event(), CalOrganizer(email="user@example.com"))
    assert exc_info.value.error == err.ERROR_CALENDAR_EVENT_NOT_FOUND


def test_update_event_acl_denied():
    event = _make_event(key="evt-key")
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    module._acl.check_permission.side_effect = RequestException(error=err.ERROR_CALENDAR_ACCESS_DENIED)
    with pytest.raises(RequestException) as exc_info:
        module.update_event(_fake_user(), "evt-key", _merge(event), CalOrganizer(email="user@example.com"))
    assert exc_info.value.error == err.ERROR_CALENDAR_ACCESS_DENIED


def test_update_event_attendee_personal_fields_only():
    """A non-organizer attendee may set their own reminders without touching organizer content."""
    organizer = CalOrganizer(email="organizer@example.com")
    event = _make_event(key="evt-key", title="Original", organizer=organizer)
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    reminder = CalReminder(method=ReminderMethod.EMAIL, minutes_before=10)
    result = module.update_event(
        _fake_user("attendee@example.com"), "evt-key",
        _merge(event, reminders=[reminder]),
        CalOrganizer(email="attendee@example.com"),
    )
    assert result.title == "Original"      # organizer content untouched
    assert result.reminders == [reminder]  # personal reminder applied


def test_update_event_attendee_content_change_rejected():
    """A non-organizer attendee changing organizer content is rejected, not silently dropped."""
    organizer = CalOrganizer(email="organizer@example.com")
    event = _make_event(key="evt-key", title="Original", organizer=organizer)
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    with pytest.raises(RequestException) as exc_info:
        module.update_event(
            _fake_user("attendee@example.com"), "evt-key",
            _merge(event, title="Hacked"),
            CalOrganizer(email="attendee@example.com"),
        )
    assert exc_info.value.error == err.ERROR_CALENDAR_NOT_ORGANIZER


def _invitation(sequence):
    return _make_event(
        key="evt-key",
        sequence=sequence,
        organizer=CalOrganizer(email="organizer@example.com"),
        attendees=[CalAttendee(email="attendee@example.com")],
    )


def _answered(event, sequence):
    return _merge(
        event, sequence=sequence, attendees=[CalAttendee(email="attendee@example.com", status=AttendeeStatus.ACCEPTED)]
    )


def test_update_event_attendee_answer():
    """An attendee sending back their copy with their answer changed answers the invitation."""
    event = _invitation(sequence=2)
    module = _build_module({"cal-key": _make_source(events=[event])})
    result = module.update_event(
        _fake_user("attendee@example.com"), "evt-key", _answered(event, sequence=3), CalOrganizer(email="a@example.com")
    )
    assert result.attendance_status_for("attendee@example.com") == AttendeeStatus.ACCEPTED
    # A client may raise the SEQUENCE when it answers: the answer is the one of the revision stored
    assert result.attendee_for("attendee@example.com").reply_sequence == 2


def test_update_event_attendee_answer_to_an_older_revision():
    event = _invitation(sequence=3)
    module = _build_module({"cal-key": _make_source(events=[event])})
    with pytest.raises(RequestException) as exc_info:
        module.update_event(
            _fake_user("attendee@example.com"), "evt-key", _answered(event, sequence=2), CalOrganizer(email="a@b.c")
        )
    assert exc_info.value.error == err.ERROR_CALENDAR_EVENT_REVISION_OBSOLETE


def test_update_event_attendee_changes_kept():
    """An attendee whose client keeps its changes in its copy moves the copy and answers with the same write."""
    event = _invitation(sequence=0)
    module = _build_module({"cal-key": _make_source(events=[event])})
    moved = _merge(_answered(event, sequence=1), date_start=_dt(2026, 6, 2, 15), date_end=_dt(2026, 6, 2, 16))
    result = module.update_event(
        _fake_user("attendee@example.com"), "evt-key", moved, CalOrganizer(email="a@example.com"),
        keep_attendee_changes=True,
    )
    assert (result.date_start, result.date_end, result.sequence) == (_dt(2026, 6, 2, 15), _dt(2026, 6, 2, 16), 0)
    assert result.attendance_status_for("attendee@example.com") == AttendeeStatus.ACCEPTED


def test_update_event_attendee_answers_an_invitation_beyond_the_limits():
    """The content of an invitation is the organizer's, never checked by this server when it came by mail: the
    attendee, who does not change it, still answers."""
    event = replace(_invitation(sequence=0), description="x" * (MAX_EVENT_DESCRIPTION_LENGTH + 1),
                    date_end=_dt(2026, 6, 20, 10))
    module = _build_module({"cal-key": _make_source(events=[event])})
    result = module.update_event(
        _fake_user("attendee@example.com"), "evt-key", _answered(event, sequence=0), CalOrganizer(email="a@example.com")
    )
    assert result.attendance_status_for("attendee@example.com") == AttendeeStatus.ACCEPTED


def test_update_event_attendee_changes_kept_are_checked():
    event = _invitation(sequence=0)
    module = _build_module({"cal-key": _make_source(events=[event])})
    inverted = _merge(_answered(event, sequence=0), date_start=_dt(2026, 6, 2, 15), date_end=_dt(2026, 6, 2, 14))
    with pytest.raises(RequestException) as exc_info:
        module.update_event(
            _fake_user("attendee@example.com"), "evt-key", inverted, CalOrganizer(email="a@example.com"),
            keep_attendee_changes=True,
        )
    assert exc_info.value.error == err.ERROR_CALENDAR_END_BEFORE_START


def test_update_event_reschedule_resets_attendee_responses():
    """Moving an event resets attendee PARTSTAT to needs-action (RFC 5546)."""
    organizer = CalOrganizer(email="user@example.com")
    event = _make_event(key="evt-key", organizer=organizer,
                        attendees=[CalAttendee(email="bob@example.com", status=AttendeeStatus.ACCEPTED)])
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    moved = _merge(event, date_start=_dt(2026, 5, 1, 14), date_end=_dt(2026, 5, 1, 15),
                   attendees=[CalAttendee(email="bob@example.com", status=AttendeeStatus.ACCEPTED)])
    result = module.update_event(_fake_user(), "evt-key", moved, organizer)
    assert result.attendees[0].status == AttendeeStatus.NEEDS_ACTION


def test_update_event_cosmetic_change_keeps_attendee_responses():
    """A title-only edit must not reset attendee replies."""
    organizer = CalOrganizer(email="user@example.com")
    event = _make_event(key="evt-key", organizer=organizer,
                        attendees=[CalAttendee(email="bob@example.com", status=AttendeeStatus.ACCEPTED)])
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    renamed = _merge(event, title="Renamed",
                     attendees=[CalAttendee(email="bob@example.com", status=AttendeeStatus.ACCEPTED)])
    result = module.update_event(_fake_user(), "evt-key", renamed, organizer)
    assert result.attendees[0].status == AttendeeStatus.ACCEPTED


def test_update_event_acting_user_organizer_in_shared_calendar():
    """A user organizing an event hosted in someone else's calendar can edit its content."""
    organizer = CalOrganizer(email="bob@example.com")
    event = _make_event(key="evt-key", organizer=organizer)
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    bob = MagicMock(uid="bob@example.com", mail="bob@example.com")
    alice = MagicMock(uid="alice@example.com", mail="alice@example.com")
    updated = module.update_event(CalendarUser(user=bob, owner=alice), "evt-key", _merge(event, title="Mine"), organizer)
    assert updated.title == "Mine"


# ========== update_event - detached occurrence shift ==========

def test_update_event_realigns_detached_when_start_changes():
    """When 'All events' moves date_start, detached occurrences must be realigned."""
    event = _make_event(key="evt-key", date_start=_dt(2026, 4, 27, 10), date_end=_dt(2026, 4, 27, 11))
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    update = _merge(event, date_start=_dt(2026, 4, 27, 12), date_end=_dt(2026, 4, 27, 13))
    module.update_event(_fake_user(), "evt-key", update, CalOrganizer(email="user@example.com"))
    assert hasattr(source, "realigned")
    assert source.realigned["uid"] == "evt@example.com"
    assert source.realigned["old_start"] == _dt(2026, 4, 27, 10)
    assert source.realigned["new_start"] == _dt(2026, 4, 27, 12)


def test_update_event_no_realign_when_start_unchanged():
    """When date_start stays the same, no realign should occur."""
    event = _make_event(key="evt-key", date_start=_dt(2026, 4, 27, 10), date_end=_dt(2026, 4, 27, 11))
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    update = _merge(event, title="Updated")
    module.update_event(_fake_user(), "evt-key", update, CalOrganizer(email="user@example.com"))
    assert not hasattr(source, "realigned")


class FakeSlotCalendarSource(FakeCalendarSource):
    def move_detached_slots(self, uid, old_start, new_start):
        self.slots_moved = {"uid": uid, "old_start": old_start, "new_start": new_start}


def test_update_event_keeping_occurrence_times_moves_their_slots():
    """A writer giving the times of the detached occurrences of a series it moves: their slots alone follow it."""
    event = _make_event(key="evt-key", date_start=_dt(2026, 4, 27, 10), date_end=_dt(2026, 4, 27, 11))
    source = FakeSlotCalendarSource(CalCalendar(key="cal-key", user_uid="user@example.com", name="My Cal", ctag=0),
                                    events=[event])
    module = _build_module({"cal-key": source})
    update = _merge(event, date_start=_dt(2026, 4, 27, 12), date_end=_dt(2026, 4, 27, 13))
    module.update_event(_fake_user(), "evt-key", update, CalOrganizer(email="user@example.com"),
                        keep_occurrence_times=True)
    assert source.slots_moved == {
        "uid": "evt@example.com", "old_start": _dt(2026, 4, 27, 10), "new_start": _dt(2026, 4, 27, 12)
    }
    assert not hasattr(source, "realigned")


def test_update_detached_occurrence_propagates_to_attendee_copies():
    """Editing a detached occurrence must propagate to attendee copies (not to their masters)."""
    organizer = CalOrganizer(email="user@example.com")
    detached = _make_event(
        key="occ-key", uid="series@example.com",
        recurrence_id=_dt(2026, 4, 30, 10),
        recurrence_rule=None,
        organizer=organizer,
    )
    source = _make_source(events=[detached])
    module = _build_module({"cal-key": source})
    update = _merge(detached, title="Modified Occurrence")
    module.update_event(_fake_user("user@example.com"), "occ-key", update, CalOrganizer(email="user@example.com"))
    assert source.updated[-1].title == "Modified Occurrence"


# ========== delete_event ==========

def test_delete_event_calls_source_delete():
    event = _make_event(key="evt-key", uid="to-delete@example.com")
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    module.delete_event(_fake_user(), "evt-key")
    assert "to-delete@example.com" in source.deleted_uids


def test_delete_event_organized_through_an_alias():
    """An event its owner organizes under an alias is cancelled for its attendees, as under its main address."""
    event = _make_event(key="evt-key", organizer=CalOrganizer(email="alias@example.com"))
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    calendar_user = _fake_user()
    calendar_user.owner.extra_mail = ["alias@example.com"]
    assert module.delete_event(calendar_user, "evt-key") is not None


def test_delete_event_bumps_ctag():
    event = _make_event(key="evt-key")
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    module.delete_event(_fake_user(), "evt-key")
    assert source.calendar.ctag == 1


def test_delete_event_not_found_raises():
    source = _make_source()
    module = _build_module({"cal-key": source})
    with pytest.raises(RequestException) as exc_info:
        module.delete_event(_fake_user(), "missing-key")
    assert exc_info.value.error == err.ERROR_CALENDAR_EVENT_NOT_FOUND


def test_delete_event_acl_denied():
    event = _make_event(key="evt-key")
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    module._acl.check_permission.side_effect = RequestException(error=err.ERROR_CALENDAR_ACCESS_DENIED)
    with pytest.raises(RequestException) as exc_info:
        module.delete_event(_fake_user(), "evt-key")
    assert exc_info.value.error == err.ERROR_CALENDAR_ACCESS_DENIED


# ========== delete_event - recurrence handling ==========

def test_delete_event_occurrence_routes_to_delete_detached():
    """delete_event on a detached occurrence (recurrence_id set) must call
    delete_occurrence, not delete_event(uid), to avoid deleting the master."""
    rid = datetime(2026, 3, 9, 9, 0, tzinfo=_UTC)
    occurrence = _make_event(key="occ-key", uid="master@example.com", recurrence_id=rid)
    source = _make_source(events=[occurrence])
    module = _build_module({"cal-key": source})
    module.delete_event(_fake_user(), "occ-key")
    assert "occ-key" in source.deleted_occurrence_keys
    assert "master@example.com" not in source.deleted_uids


def test_get_events_date_range_too_large_raises():
    source = _make_source("cal-key")
    module = _build_module({"cal-key": source})
    start = datetime(2026, 1, 1, tzinfo=_UTC)
    end = datetime(2026, 3, 1, tzinfo=_UTC)
    assert (end - start).days > MAX_EVENT_FETCH_DAYS
    with pytest.raises(RequestException) as exc_info:
        module.get_all_events(_fake_user(), start, end, None, "cal-key")
    assert exc_info.value.error == err.ERROR_CALENDAR_DATE_RANGE_TOO_LARGE


def test_get_events_object_names_bypass_date_range_limit():
    source = _make_source("cal-key")
    module = _build_module({"cal-key": source})
    start = datetime(2026, 1, 1, tzinfo=_UTC)
    end = datetime(2027, 1, 1, tzinfo=_UTC)
    assert (end - start).days > MAX_EVENT_FETCH_DAYS
    assert module.get_all_events(_fake_user(), start, end, None, "cal-key", object_names=["e.ics"]) is not None


def test_get_events_search_bypasses_date_range_limit():
    source = _make_source("cal-key")
    module = _build_module({"cal-key": source})
    start = datetime(2026, 1, 1, tzinfo=_UTC)
    end = datetime(2027, 1, 1, tzinfo=_UTC)
    assert (end - start).days > MAX_EVENT_FETCH_DAYS
    results = module.get_all_events(_fake_user(), start, end, "meeting", "cal-key")
    assert results is not None


def test_get_events_no_key_merges_all_calendars():
    evt1 = _make_event(key="e1", uid="e1@example.com", calendar_key="cal-a")
    evt2 = _make_event(key="e2", uid="e2@example.com", calendar_key="cal-b")
    source_a = _make_source("cal-a", events=[evt1])
    source_b = _make_source("cal-b", events=[evt2])
    module = _build_module({"cal-a": source_a, "cal-b": source_b})
    results = module.get_all_events(_fake_user(), None, None, None)
    assert len(results) == 2
    keys = {e.key for e in results}
    assert keys == {"e1", "e2"}


def test_get_events_no_key_unknown_calendar_not_raised():
    module = _build_module({})
    results = module.get_all_events(_fake_user(), None, None, None)
    assert results == []


def test_get_events_listing_options_given_to_the_sources():
    module = _build_module({})
    module._sources.get_all_events.side_effect = None
    module._sources.get_all_events.return_value = []
    module.get_all_events(_fake_user(), None, None, None, "cal-key", expand=False, object_names=["e.ics"])
    kwargs = module._sources.get_all_events.call_args.kwargs
    assert (kwargs["expand"], kwargs["object_names"]) == (False, ["e.ics"])


def test_get_events_applies_acl_masking():
    event = _make_event(key="evt-key")
    source = _make_source("cal-key", events=[event])
    module = _build_module({"cal-key": source})
    module._acl.sanitize_listing.side_effect = lambda calendar_user, items, calendars, **_kwargs: []  # ACL hides everything
    results = module.get_all_events(_fake_user(), None, None, None, "cal-key")
    assert results == []


@pytest.mark.parametrize("key, calendar_keys", [("cal-a", ["cal-a"]), (None, ["cal-a", "cal-b"])])
def test_get_events_masked_with_the_calendars_listed(key, calendar_keys):
    """A listing of one calendar resolves this calendar only, not every calendar shared with the user."""
    source_a = _make_source("cal-a", events=[_make_event(key="e1", uid="e1@example.com", calendar_key="cal-a")])
    module = _build_module({"cal-a": source_a, "cal-b": _make_source("cal-b")})
    module.get_all_events(_fake_user(), None, None, None, key)
    assert list(module._acl.sanitize_listing.call_args.args[2]) == calendar_keys
    assert module._sources.get_all.called is (key is None)


@pytest.mark.parametrize("key", ["cal-a", None])
def test_get_events_masked_with_the_calendars_of_the_owner(key):
    """The calendars are resolved for the owner, as the events are: an event of an unresolved calendar is not masked."""
    source = _make_source("cal-a", events=[_make_event(key="e1", calendar_key="cal-a")])
    owner = _fake_user().owner
    module = _build_module({"cal-a": source})
    module._acl = CalendarAclEngine(share=MagicMock(**{"get_user_or_anyone.return_value": None}))
    module._sources.get_by_key.side_effect = lambda uid, key: source if uid == owner.uid else None
    module._sources.get_all.side_effect = lambda uid: [source] if uid == owner.uid else []
    calendar_user = CalendarUser(user=_fake_user("bob@example.com").user, owner=owner)
    assert module.get_all_events(calendar_user, None, None, None, key) == []


# ========== clean ==========

def test_clean_by_calendar_key():
    module = _build_module({})
    module._db.delete_row_in_table.return_value = 3
    count = module.clean(calendar_key="cal-key")
    # 3 events purged + 3 reminders purged
    assert count == 6
    assert module._db.delete_row_in_table.call_count == 2


def test_clean_by_user_uid_aggregates_across_calendars():
    source1 = _make_source("cal-1")
    source2 = _make_source("cal-2")
    module = _build_module({"cal-1": source1, "cal-2": source2})
    module._sources.get_all_owned.return_value = [source1, source2]
    module._db.delete_row_in_table.return_value = 2
    count = module.clean(user_uid="user@example.com")
    # 2 events per calendar (2*2=4) + 2 reminders purged = 6
    assert count == 6
    assert module._db.delete_row_in_table.call_count == 3


def test_clean_by_user_uid_leaves_the_calendars_shared_with_the_user():
    """Only the calendars the user owns are purged: the deleted rows of a calendar another owner shares with them
    stay theirs."""
    own, shared = _make_source("cal-own"), _make_source("cal-shared")
    module = _build_module({"cal-own": own, "cal-shared": shared})
    module._sources.get_all_owned.return_value = [own]
    module._db.delete_row_in_table.return_value = 1
    module.clean(user_uid="user@example.com")
    purged = [repr(call.kwargs.get("condition", call.args[-1] if call.args else None))
              for call in module._db.delete_row_in_table.call_args_list]
    assert any("cal-own" in condition for condition in purged)
    assert not any("cal-shared" in condition for condition in purged)


def test_clean_no_args_returns_zero():
    module = _build_module({})
    assert module.clean() == 0


# ========== delete_event - organizer vs attendee ==========

def test_delete_event_organizer_deletes_own_copy():
    """When the organizer deletes, their own copy is deleted via delete_event(uid)."""
    organizer = CalOrganizer(email="user@example.com")
    attendee = CalAttendee(email="other@example.com")
    event = _make_event(key="evt-key", uid="org-event@example.com", organizer=organizer, attendees=[attendee])
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    module.delete_event(_fake_user("user@example.com"), "evt-key")
    assert "org-event@example.com" in source.deleted_uids


def test_delete_event_attendee_deletes_own_copy():
    """When an attendee deletes, only their own copy is deleted."""
    organizer = CalOrganizer(email="organizer@example.com")
    event = _make_event(key="evt-key", uid="evt@example.com", organizer=organizer)
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    module.delete_event(_fake_user("user@example.com"), "evt-key")
    assert "evt@example.com" in source.deleted_uids
    assert "organizer:evt@example.com" not in source.deleted_uids


def test_delete_series_cancelled_for_the_attendees_of_its_occurrences():
    """The CANCEL of a whole series goes to all its attendees (RFC 5546 section 3.2.5), the ones invited to one of its
    occurrences only included."""
    organizer = CalOrganizer(email="user@example.com")
    series = _make_event(
        key="evt-key",
        organizer=organizer,
        attendees=[CalAttendee(email="bob@example.com")],
        recurrence_rule=CalRecurrenceRule(frequency=RecurrenceFrequency.DAILY, count=5),
    )
    occurrence = replace(
        series,
        key="occ-key",
        recurrence_id=_dt(2026, 3, 2, 9),
        recurrence_rule=None,
        attendees=[CalAttendee(email="bob@example.com"), CalAttendee(email="carol@example.com")],
    )
    source = _make_source(events=[series])
    source.get_all_occurrences_by_uid = lambda uid: [occurrence] if uid == series.uid else []
    module = _build_module({"cal-key": source})

    cancelled = module.delete_event(_fake_user("user@example.com"), "evt-key")

    assert [attendee.email for attendee in cancelled.attendees] == ["bob@example.com", "carol@example.com"]


# ========== update_event - sequence ==========

def test_update_event_increments_sequence():
    """update_event must always increment SEQUENCE (RFC 5545 §3.8.7.4)."""
    event = _make_event(key="evt-key", sequence=2)
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    result = module.update_event(_fake_user(), "evt-key", _merge(event, title="Updated"), CalOrganizer(email="user@example.com"))
    assert result.sequence == 3


# ========== create_event - auto organizer ==========

def test_create_event_auto_sets_organizer_when_attendees_present():
    """When creating an event with attendees but no organizer, the organizer must be set
    to the creating user (RFC 5545 §3.8.4.3 - ORGANIZER is required when ATTENDEE is present)."""
    source = _make_source("cal-key")
    module = _build_module({"cal-key": source})
    attendee = CalAttendee(email="guest@example.com")
    event = _make_event(attendees=[attendee])
    result = module.create_event(_fake_user("user@example.com"), "cal-key", event, CalOrganizer(email="user@example.com"))
    assert result.organizer is not None
    assert result.organizer.email == "user@example.com"


def test_create_event_preserves_explicit_organizer():
    """When an organizer is already set, create_event must not overwrite it."""
    source = _make_source("cal-key")
    module = _build_module({"cal-key": source})
    organizer = CalOrganizer(email="explicit@example.com")
    attendee = CalAttendee(email="guest@example.com")
    event = _make_event(organizer=organizer, attendees=[attendee])
    result = module.create_event(_fake_user("user@example.com"), "cal-key", event, CalOrganizer(email="user@example.com"))
    assert result.organizer.email == "explicit@example.com"


# ========== all-day normalization (RFC 5545 §3.6.1) ==========
# Create-path normalization now lives at the persistence boundary (CalendarSourceDb) and on the
# model (CalEvent.normalize_all_day); see test_CalendarSourceDb and test_CalEvent. The update path
# is still exercised here because it runs through RecurrenceScopeEngine before the source.

def test_update_allday_normalizes_zero_duration():
    """update_event must normalize date_end when the patch produces date_end <= date_start."""
    start = _dt(2026, 4, 28)
    event = _make_event(key="evt-key", all_day=True, date_start=start, date_end=_dt(2026, 4, 29))
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    result = module.update_event(_fake_user(), "evt-key", _merge(event, all_day=True, date_start=start, date_end=start), CalOrganizer(email="user@example.com"))
    assert result.date_end == _dt(2026, 4, 29)


def test_create_allday_already_correct_not_changed():
    """create_event must not alter date_end when it is already strictly after date_start."""
    source = _make_source("cal-key")
    module = _build_module({"cal-key": source})
    start = _dt(2026, 4, 28)
    end = _dt(2026, 4, 30)
    event = _make_event(all_day=True, date_start=start, date_end=end)
    result = module.create_event(_fake_user(), "cal-key", event, CalOrganizer(email="user@example.com"))
    assert result.date_end == end


def test_non_allday_event_date_end_unchanged():
    """_normalize_all_day must not touch regular (non-all-day) events."""
    source = _make_source("cal-key")
    module = _build_module({"cal-key": source})
    start = _dt(2026, 4, 28, 9)
    end = _dt(2026, 4, 28, 9)
    event = _make_event(all_day=False, date_start=start, date_end=end)
    result = module.create_event(_fake_user(), "cal-key", event, CalOrganizer(email="user@example.com"))
    assert result.date_end == end


# ========== get_all_events_overlapping ==========


def test_get_all_events_overlapping():
    event = _make_event(key="evt-key", object_name="evt.ics")
    module = _build_module({"cal-key": _make_source(events=[event])})
    found = module.get_all_events_overlapping(_fake_user(), "cal-key", _dt(2026, 3, 1), _dt(2026, 3, 2), False)
    assert found == [event]
    # The end of the event excluded
    assert module.get_all_events_overlapping(_fake_user(), "cal-key", _dt(2026, 3, 1, 10), None, False) == []


@pytest.mark.parametrize(
    "start, end",
    [(None, _dt(2026, 3, 2)), (_dt(2026, 3, 1), None), (_dt(2026, 3, 1), _dt(2026, 3, 1) + timedelta(days=46))],
)
def test_get_all_events_overlapping_instances_over_a_range_too_large(start, end):
    module = _build_module({"cal-key": _make_source()})
    with pytest.raises(RequestException) as exc_info:
        module.get_all_events_overlapping(_fake_user(), "cal-key", start, end, True)
    assert exc_info.value.error == err.ERROR_CALENDAR_DATE_RANGE_TOO_LARGE


def test_get_all_events_overlapping_unknown_calendar():
    module = _build_module({"cal-key": _make_source()})
    with pytest.raises(RequestException) as exc_info:
        module.get_all_events_overlapping(_fake_user(), "unknown", None, None, False)
    assert exc_info.value.error == err.ERROR_CALENDAR_NOT_FOUND


# ========== update_event - an event sent back whole by a calendar client ==========


def _served(rows):
    """The iCalendar of the rows as a calendar client reads it, its long lines unfolded."""
    ics = CalObjectSerializerIcal(CalEventsSerializerIcal(CalEventSerializerIcal())).serialize(rows)
    return ics.replace("\r\n ", "")


def _sent_back(rows, ics):
    """The rows taking the iCalendar a client sends back, one per component."""
    deserializer = CalObjectDeserializerIcal(CalEventsDeserializerIcal(CalEventDeserializerIcal(rows[0].timezone)))
    return deserializer.deserialize_with_update(rows, ics)


def _stored(**kwargs):
    stored = dict(
        key="evt-key", object_name="evt.ics", component_type=ComponentType.EVENT, sequence=2, timezone="Europe/Paris"
    )
    stored.update(kwargs)
    event = _make_event(**stored)
    event.apply_defaults(default_visibility=None, default_duration_min=60)
    return event


def _invitation_stored():
    # The answer of carol has been recorded with its revision, which the iCalendar does not hold
    return _stored(
        organizer=CalOrganizer(email="bob@example.org"),
        attendees=[
            CalAttendee(email="carol@example.org", status=AttendeeStatus.ACCEPTED, reply_sequence=2),
            CalAttendee(email="alice@example.org"),
        ],
    )


def _answered_by_client(ics):
    """The invitation sent back by its attendee, alice, with what its client writes in it."""
    invitation = _invitation_stored()
    module = _build_module({"cal-key": _make_source(events=[invitation])})
    (event,) = _sent_back([invitation], ics(_served([invitation])))
    result = module.update_event(_fake_user("alice@example.org"), "evt-key", event, CalOrganizer(email="a@b.c"))
    return result, module


def test_update_event_invitation_answered_by_its_client():
    def answered(ics):
        # A client raises the SEQUENCE when it answers, and keeps its own properties in the event
        ics = ics.replace("SEQUENCE:2", "SEQUENCE:3").replace("END:VEVENT", "X-MOZ-GENERATION:1\r\nEND:VEVENT")
        return ics.replace("PARTSTAT=NEEDS-ACTION", "PARTSTAT=ACCEPTED")

    result, _ = _answered_by_client(answered)
    alice = result.attendee_for("alice@example.org")
    assert (alice.status, alice.reply_sequence) == (AttendeeStatus.ACCEPTED, 2)
    assert result.attendee_for("carol@example.org").reply_sequence == 2


def test_update_event_invitation_answered_with_its_attendees_reordered():
    def reordered(ics):
        lines = ics.split("\r\n")
        attendees = [index for index, line in enumerate(lines) if line.startswith("ATTENDEE")]
        for index, line in zip(attendees, reversed([lines[index] for index in attendees])):
            lines[index] = line
        return "\r\n".join(lines).replace("PARTSTAT=NEEDS-ACTION", "PARTSTAT=TENTATIVE")

    result, _ = _answered_by_client(reordered)
    assert result.attendance_status_for("alice@example.org") == AttendeeStatus.TENTATIVE


def test_update_event_invitation_reminders_and_answer():
    def declined(ics):
        alarm = "BEGIN:VALARM\r\nACTION:DISPLAY\r\nTRIGGER:-PT5M\r\nEND:VALARM\r\nEND:VEVENT"
        return ics.replace("PARTSTAT=NEEDS-ACTION", "PARTSTAT=DECLINED").replace("END:VEVENT", alarm)

    result, _ = _answered_by_client(declined)
    assert result.attendance_status_for("alice@example.org") == AttendeeStatus.DECLINED
    assert [reminder.minutes_before for reminder in result.reminders] == [5]


class OccurrenceSource(FakeCalendarSource):
    def get_or_create_occurrence(self, master, recurrence_id):
        occurrence = replace(master, key="occurrence-key", recurrence_id=recurrence_id, recurrence_rule=None)
        occurrence.attendees = [replace(attendee) for attendee in master.attendees]
        return self.insert_event(occurrence)


def _weekly_invitation(**kwargs):
    """The weekly series alice is invited to, in a source detaching its occurrences as the database does."""
    invitation = _invitation_stored()
    invitation.recurrence_rule = CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY)
    for name, value in kwargs.items():
        setattr(invitation, name, value)
    source = OccurrenceSource(CalCalendar(key="cal-key", user_uid="user@example.com", name="My Cal", ctag=0),
                              events=[invitation])
    return invitation, source, _build_module({"cal-key": source})


def _second_week_answered(ics):
    """The series served, then its second week answered by alice: a component without recurrence of its own."""
    lines = ics.split("BEGIN:VEVENT")[1].split("END:VEVENT")[0].split("\r\n")
    occurrence = "\r\n".join(line for line in lines if not line.startswith(("RRULE", "EXDATE")))
    occurrence = occurrence.replace(":20260301T", ":20260308T").replace("PARTSTAT=NEEDS-ACTION", "PARTSTAT=ACCEPTED")
    occurrence = occurrence.replace("DTSTART", "RECURRENCE-ID;TZID=Europe/Paris:20260308T100000\r\nDTSTART", 1)
    return ics.replace("END:VCALENDAR", f"BEGIN:VEVENT{occurrence}END:VEVENT\r\nEND:VCALENDAR")


def _sent_back_by_alice(module, stored, ics):
    for event in _sent_back(stored, ics):
        module.update_event(_fake_user("alice@example.org"), event.require_key, event, CalOrganizer(email="a@b.c"))


def test_update_event_invitation_occurrence_answered_by_its_client():
    invitation, source, module = _weekly_invitation()
    _sent_back_by_alice(module, [invitation], _second_week_answered(_served([invitation])))
    answered = source.get_event("occurrence-key")
    assert answered.recurrence_id == _dt(2026, 3, 8, 9)
    assert answered.attendance_status_for("alice@example.org") == AttendeeStatus.ACCEPTED
    assert source.get_event("evt-key").attendance_status_for("alice@example.org") == AttendeeStatus.NEEDS_ACTION


def test_update_event_invitation_occurrence_answered_then_sent_back():
    # The third week cancelled: the occurrence detached by the answer keeps this EXDATE, which is not served
    invitation, source, module = _weekly_invitation(recurrence_exceptions=[_dt(2026, 3, 15, 9)])
    _sent_back_by_alice(module, [invitation], _second_week_answered(_served([invitation])))
    stored = [source.get_event("evt-key"), source.get_event("occurrence-key")]
    _sent_back_by_alice(module, stored, _served(stored))
    assert source.get_event("occurrence-key").attendance_status_for("alice@example.org") == AttendeeStatus.ACCEPTED


def test_update_event_invitation_occurrence_excluded_by_its_client():
    """Thunderbird deleting "this occurrence" of an invitation adds it to the EXDATE: alice declines it (RFC 6638
    section 3.2.2.3), and it stays in her copy, declined."""
    invitation, source, module = _weekly_invitation()
    excluded = "RRULE:FREQ=WEEKLY\r\nEXDATE;TZID=Europe/Paris:20260308T100000\r\n"
    _sent_back_by_alice(module, [invitation], _served([invitation]).replace("RRULE:FREQ=WEEKLY\r\n", excluded))
    declined = source.get_event("occurrence-key")
    assert declined.recurrence_id == _dt(2026, 3, 8, 9)
    assert declined.attendance_status_for("alice@example.org") == AttendeeStatus.DECLINED
    assert source.get_event("evt-key").attendance_status_for("alice@example.org") == AttendeeStatus.NEEDS_ACTION


@pytest.mark.parametrize(
    "old, new",
    [
        ("SUMMARY:Test", "SUMMARY:Changed"),
        ("END:VEVENT", "DESCRIPTION:Added\r\nEND:VEVENT"),
        ("PARTSTAT=ACCEPTED", "PARTSTAT=DECLINED"),
        ("mailto:carol@example.org", "mailto:dave@example.org"),
        ("mailto:alice@example.org", "mailto:dave@example.org"),
        ("mailto:bob@example.org", "mailto:alice@example.org"),
    ],
)
def test_update_event_invitation_changed_by_its_client_refused(old, new):
    def changed(ics):
        assert old in ics
        return ics.replace(old, new, 1)

    with pytest.raises(RequestException) as exc_info:
        _answered_by_client(changed)
    assert exc_info.value.error == err.ERROR_CALENDAR_NOT_ORGANIZER


def test_update_event_series_sent_back_unchanged():
    weekly = CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY)
    series = _stored(recurrence_rule=weekly, recurrence_exceptions=[_dt(2026, 3, 8, 9)])
    moved = _stored(
        key="moved-key", date_start=_dt(2026, 3, 8, 11), date_end=_dt(2026, 3, 8, 12), recurrence_id=_dt(2026, 3, 8, 9)
    )
    source = _make_source(events=[series, moved])
    module = _build_module({"cal-key": source})
    # Nothing written: neither a new revision nor the answers to it made obsolete
    for event in _sent_back([series, moved], _served([series, moved]).replace("SEQUENCE:2", "SEQUENCE:3")):
        module.update_event(_fake_user(), event.require_key, event, CalOrganizer(email="user@example.com"))
    assert source.updated == []


# ========== update_event - class of the event ==========


def _deny_private(permissions, action, event=None, calendar_user=None):
    if event is not None and event.visibility == EventVisibility.PRIVATE:
        raise RequestException(error=err.ERROR_CALENDAR_ACCESS_DENIED)


def test_update_event_refused_into_class_not_modified():
    event = _make_event(key="evt-key")
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    module._acl.check_permission.side_effect = _deny_private
    with pytest.raises(RequestException) as exc_info:
        module.update_event(
            _fake_user(),
            "evt-key",
            _merge(event, visibility=EventVisibility.PRIVATE),
            CalOrganizer(email="user@example.com"),
        )
    assert exc_info.value.error == err.ERROR_CALENDAR_ACCESS_DENIED
    assert source.updated == []


def test_delete_event_refused_on_event_shown_masked():
    event = _make_event(key="evt-key", visibility=EventVisibility.PRIVATE)
    source = _make_source(events=[event])
    module = _build_module({"cal-key": source})
    module._acl.check_permission.side_effect = _deny_private
    with pytest.raises(RequestException) as exc_info:
        module.delete_event(_fake_user(), "evt-key")
    assert exc_info.value.error == err.ERROR_CALENDAR_ACCESS_DENIED


def test_create_event_refused_in_default_class_not_seen_whole():
    # The class checked is the one the event gets from the calendar when it has none
    source = _make_source()
    source.calendar.default_type = EventVisibility.PRIVATE
    module = _build_module({"cal-key": source})
    module._acl.check_permission.side_effect = _deny_private
    with pytest.raises(RequestException) as exc_info:
        module.create_event(_fake_user(), "cal-key", _make_event(), CalOrganizer(email="user@example.com"))
    assert exc_info.value.error == err.ERROR_CALENDAR_ACCESS_DENIED
    assert source.inserted == []


# ========== reading an event by its key ==========


def _shared_acl(rights):
    share = MagicMock()
    share.get_user_or_anyone.return_value = MagicMock(rights=rights)
    share.to_calendar_permissions = ShareCalendar.to_calendar_permissions
    return CalendarAclEngine(share=share)


def _sharee():
    owner = MagicMock(uid="user@example.com", mail="user@example.com")
    return CalendarUser(user=MagicMock(uid="bob@example.com", mail="bob@example.com"), owner=owner)


# Public modified, confidential hidden, private shown as busy
_SHARE_RIGHTS = {
    "public": "modify",
    "confidential": "none",
    "private": "view-date-time",
    "can_create_objects": False,
    "can_erase_objects": False,
}


def test_get_event_masked_when_its_class_shows_date_and_time():
    event = _make_event(key="evt-key", location="Room", visibility=EventVisibility.PRIVATE)
    module = _build_module({"cal-key": _make_source(events=[event])})
    module._acl = _shared_acl(_SHARE_RIGHTS)
    read = module.get_event(_sharee(), "evt-key")
    assert (read.title, read.location) == ("Busy", None)


def test_get_event_hidden_when_its_class_shows_nothing():
    event = _make_event(key="evt-key", visibility=EventVisibility.CONFIDENTIAL)
    module = _build_module({"cal-key": _make_source(events=[event])})
    module._acl = _shared_acl(_SHARE_RIGHTS)
    with pytest.raises(RequestException) as exc_info:
        module.get_event(_sharee(), "evt-key")
    assert exc_info.value.error == err.ERROR_CALENDAR_EVENT_NOT_FOUND


def test_get_event_to_modify_refused_without_modify_on_its_class():
    for visibility in (EventVisibility.CONFIDENTIAL, EventVisibility.PRIVATE):
        event = _make_event(key="evt-key", visibility=visibility)
        module = _build_module({"cal-key": _make_source(events=[event])})
        module._acl = _shared_acl(_SHARE_RIGHTS)
        with pytest.raises(RequestException) as exc_info:
            module.get_event(_sharee(), "evt-key", action=CalendarPermissionAction.MODIFY)
        assert exc_info.value.error == err.ERROR_CALENDAR_ACCESS_DENIED


def test_get_event_to_modify_whole_with_modify():
    event = _make_event(key="evt-key", location="Room", visibility=EventVisibility.PUBLIC)
    module = _build_module({"cal-key": _make_source(events=[event])})
    module._acl = _shared_acl(_SHARE_RIGHTS)
    assert module.get_event(_sharee(), "evt-key", action=CalendarPermissionAction.MODIFY).location == "Room"


def test_update_event_attendee_proposes():
    """Apple Calendar proposes a new time by writing the copy of its attendee, its answer unchanged or not."""
    event = _invitation(sequence=0)
    module = _build_module({"cal-key": _make_source(events=[event])})
    proposed = _dt(2037, 6, 1, 11)
    written = _merge(event, attendees=[CalAttendee(email="attendee@example.com", proposed_date_start=proposed)])
    result = module.update_event(_fake_user("attendee@example.com"), "evt-key", written, CalOrganizer(email="a@b.c"))
    assert result.proposed_start_for("attendee@example.com") == proposed
    # Withdrawn, the proposal is removed: the copy written back holds the revision of the last answer
    withdrawn = _merge(result, attendees=[_merge(result.attendees[0], proposed_date_start=None)])
    result = module.update_event(_fake_user("attendee@example.com"), "evt-key", withdrawn, CalOrganizer(email="a@b.c"))
    assert result.proposed_start_for("attendee@example.com") is None


def _organized_with_a_proposal(proposed):
    organizer = CalOrganizer(email="user@example.com")
    proposing = CalAttendee(email="bob@example.com", status=AttendeeStatus.TENTATIVE, proposed_date_start=proposed)
    return _make_event(key="evt-key", organizer=organizer, attendees=[proposing], sequence=1)


def test_accept_new_time_moves_the_event():
    """Accepting moves the event to the start proposed, its duration kept: a new revision, the answers to confirm."""
    event = _organized_with_a_proposal(_dt(2026, 5, 1, 14))
    module = _build_module({"cal-key": _make_source(events=[event])})

    result = module.answer_proposal(_fake_user(), "evt-key", accept=True, attendee_email="bob@example.com")

    assert (result.date_start, result.date_end - result.date_start, result.sequence) == (
        _dt(2026, 5, 1, 14),
        event.date_end - event.date_start,
        2,
    )
    assert (result.attendees[0].status, result.proposed_start_for("bob@example.com")) == (
        AttendeeStatus.NEEDS_ACTION,
        None,
    )


@pytest.mark.parametrize(
    "user, attendee, proposed, error",
    [
        ("bob@example.com", "bob@example.com", _dt(2026, 5, 1, 14), err.ERROR_CALENDAR_NOT_ORGANIZER),
        ("user@example.com", "carol@example.com", _dt(2026, 5, 1, 14), err.ERROR_CALENDAR_NOT_ATTENDEE),
        ("user@example.com", "bob@example.com", None, err.ERROR_CALENDAR_NO_PROPOSAL),
        ("user@example.com", "bob@example.com", datetime(9999, 12, 31, 23, tzinfo=timezone.utc),
         err.ERROR_CALENDAR_JSON_PARSE_FAILED),
    ],
)
def test_accept_new_time_refused(user, attendee, proposed, error):
    """By an attendee, for someone not invited, without proposal, or for a start whose end would pass 9999."""
    event = _organized_with_a_proposal(proposed)
    module = _build_module({"cal-key": _make_source(events=[event])})
    with pytest.raises(RequestException) as exc_info:
        module.answer_proposal(_fake_user(user), "evt-key", accept=True, attendee_email=attendee)
    assert exc_info.value.error == error


def test_accept_new_time_of_a_detached_occurrence():
    """The proposal for one occurrence is on its detached row: that occurrence moves, not the series."""
    organizer = CalOrganizer(email="user@example.com")
    series = _make_event(key="evt-key", organizer=organizer, attendees=[CalAttendee(email="bob@example.com")])
    slot = _dt(2026, 5, 8, 9)
    occurrence = _make_event(
        key="occ-key", organizer=organizer, recurrence_id=slot, date_start=slot, date_end=slot + timedelta(hours=1),
        attendees=[CalAttendee(email="bob@example.com", proposed_date_start=_dt(2026, 5, 8, 15))],
    )
    source = _make_source(events=[series, occurrence])
    source.get_event_by_recurrence_id = lambda uid, recurrence_id: occurrence if recurrence_id == slot else None
    module = _build_module({"cal-key": source})

    result = module.answer_proposal(
        _fake_user(), "evt-key", accept=True, attendee_email="bob@example.com", recurrence_id=slot
    )

    assert (result.key, result.date_start) == ("occ-key", _dt(2026, 5, 8, 15))
    assert series.date_start == _make_event().date_start


def test_accept_new_time_of_an_occurrence_not_detached():
    """A proposal for the series is no proposal for one of its occurrences: the series does not move."""
    event = _organized_with_a_proposal(_dt(2026, 5, 1, 14))
    module = _build_module({"cal-key": _make_source(events=[event])})
    with pytest.raises(RequestException) as exc_info:
        module.answer_proposal(
            _fake_user(), "evt-key", accept=True, attendee_email="bob@example.com", recurrence_id=_dt(2026, 5, 8, 9)
        )
    assert exc_info.value.error == err.ERROR_CALENDAR_NO_PROPOSAL


def test_accept_new_time_checks_the_rights_first():
    """Someone who cannot change the event learns nothing of its attendees."""
    event = _organized_with_a_proposal(_dt(2026, 5, 1, 14))
    module = _build_module({"cal-key": _make_source(events=[event])})
    module._acl.check_permission.side_effect = RequestException(error=err.ERROR_CALENDAR_ACCESS_DENIED)
    with pytest.raises(RequestException) as exc_info:
        module.answer_proposal(_fake_user(), "evt-key", accept=True, attendee_email="carol@example.com")
    assert exc_info.value.error == err.ERROR_CALENDAR_ACCESS_DENIED


def test_accept_new_time_already_at_that_time():
    """The start proposed is the one of the event: nothing to move, no invitation sent again."""
    event = _organized_with_a_proposal(_make_event().date_start)
    module = _build_module({"cal-key": _make_source(events=[event])})
    with pytest.raises(RequestException) as exc_info:
        module.answer_proposal(_fake_user(), "evt-key", accept=True, attendee_email="bob@example.com")
    assert exc_info.value.error == err.ERROR_CALENDAR_NO_PROPOSAL


def test_accept_new_time_of_a_series_moves_its_exceptions_and_its_end():
    """The occurrences a series excludes and its last one move with it: none comes back, none is lost."""
    event = _organized_with_a_proposal(_make_event().date_start + timedelta(hours=2))
    event.recurrence_rule = CalRecurrenceRule(
        frequency=RecurrenceFrequency.DAILY, until=_make_event().date_start + timedelta(days=9)
    )
    event.recurrence_exceptions = [_make_event().date_start + timedelta(days=2)]
    module = _build_module({"cal-key": _make_source(events=[event])})

    result = module.answer_proposal(_fake_user(), "evt-key", accept=True, attendee_email="bob@example.com")

    start = _make_event().date_start + timedelta(hours=2)
    assert (result.recurrence_exceptions, result.recurrence_rule.until) == (
        [start + timedelta(days=2)],
        start + timedelta(days=9),
    )


def test_answer_proposal_checks_the_rights_on_the_occurrence():
    """A delegate allowed on the series is not on an occurrence of another class: it neither answers nor reads it."""
    organizer = CalOrganizer(email="user@example.com")
    series = _make_event(key="evt-key", organizer=organizer, attendees=[CalAttendee(email="bob@example.com")])
    slot = _dt(2026, 5, 8, 9)
    occurrence = _make_event(
        key="occ-key", organizer=organizer, recurrence_id=slot, date_start=slot, date_end=slot + timedelta(hours=1),
        attendees=[CalAttendee(email="bob@example.com", proposed_date_start=_dt(2026, 5, 8, 15))],
    )
    source = _make_source(events=[series, occurrence])
    source.get_event_by_recurrence_id = lambda uid, recurrence_id: occurrence
    module = _build_module({"cal-key": source})

    def _check(permissions, action, event=None, calendar_user=None):
        if event is occurrence:
            raise RequestException(error=err.ERROR_CALENDAR_ACCESS_DENIED)

    module._acl.check_permission.side_effect = _check
    for accept in (True, False):
        with pytest.raises(RequestException) as exc_info:
            module.answer_proposal(
                _fake_user(), "evt-key", accept=accept, attendee_email="bob@example.com", recurrence_id=slot
            )
        assert exc_info.value.error == err.ERROR_CALENDAR_ACCESS_DENIED


def test_answer_proposal_declines_a_proposal_dated_ahead():
    """A COUNTER dated by a clock ahead of the server is declined all the same."""
    event = _organized_with_a_proposal(_dt(2026, 5, 1, 14))
    event.attendees[0].reply_dtstamp = datetime(2099, 1, 1, tzinfo=timezone.utc)
    module = _build_module({"cal-key": _make_source(events=[event])})

    result = module.answer_proposal(_fake_user(), "evt-key", accept=False, attendee_email="bob@example.com")

    assert result.proposed_start_for("bob@example.com") is None



# ========== An event its client moves between two calendars of its organizer ==========

def _meeting(key=None, **kwargs):
    return _make_event(
        key=key,
        uid="meeting@example.com",
        organizer=CalOrganizer(email="user@example.com"),
        attendees=[CalAttendee(email="bob@example.com")],
        **kwargs,
    )


def _moving(module):
    """The client of the user moves the meeting between two of its calendars (see CalendarSources.reaches_copies)."""
    module._sources.reaches_copies.return_value = False


def test_create_event_moved_from_another_calendar_reaches_no_copy():
    """Thunderbird writes the meeting in its new calendar before deleting it from the old one: its attendees hold it
    already."""
    module = _build_module({"new-k": _make_source("new-k")})
    _moving(module)
    calendar_user = _fake_user()

    created = module.create_event(calendar_user, "new-k", _meeting(), CalOrganizer(email="user@example.com"))

    module._sources.propagate.assert_not_called()
    module._sources.reaches_copies.assert_called_once_with(calendar_user, created)


def test_update_event_moved_from_another_calendar_reaches_no_copy():
    """The occurrences of the meeting moved are written once its series is: they reach no copy either."""
    meeting = _meeting("new-evt", calendar_key="new-k")
    module = _build_module({"new-k": _make_source("new-k", events=[meeting])})
    _moving(module)

    module.update_event(
        _fake_user(), "new-evt", _merge(meeting, title="Moved"), CalOrganizer(email="user@example.com")
    )

    module._sources.propagate.assert_not_called()
    assert module._sources.reaches_copies.call_args.args[1].key == "new-evt"


def test_delete_event_moved_to_another_calendar_is_not_cancelled():
    """Deleted from the calendar the client moves it out of, the meeting is neither cancelled nor deleted from the
    copies of its attendees: its organizer holds it in another calendar."""
    meeting = _meeting("old-evt", calendar_key="old-k")
    source = _make_source("old-k", events=[meeting])
    module = _build_module({"old-k": source})
    _moving(module)
    calendar_user = _fake_user()

    assert module.delete_event(calendar_user, "old-evt") is None

    assert source.deleted_uids == ["meeting@example.com"]
    module._sources.propagate.assert_not_called()
    module._sources.reaches_copies.assert_called_once_with(calendar_user, meeting)


def test_delete_event_moved_keeps_its_files():
    """The copies of the attendees read the files of the meeting moved: they stay in the storage."""
    file = CalEventFile(key="f1", filename="agenda.pdf", mime_type="application/pdf", size=3)
    meeting = _meeting("old-evt", calendar_key="old-k", files=[file])
    module = _build_module({"old-k": _make_source("old-k", events=[meeting])})
    module._files = MagicMock()
    _moving(module)

    module.delete_event(_fake_user(), "old-evt")

    module._files.delete_with_event.assert_called_once_with(meeting, by_organizer=False)


def test_writes_propagated_with_the_owner_of_the_calendar():
    """The owner of the calendar of the meeting gets no copy of it (see CalendarSources.propagate): the owner of the
    calendar, not the user acting on it, as on a calendar shared with the user."""
    meeting = _meeting("evt-key", calendar_key="cal-key")
    shared = CalCalendar(key="cal-key", user_uid="owner@example.com", name="Shared", ctag=0)
    module = _build_module({"cal-key": FakeCalendarSource(shared, events=[meeting])})
    organizer = CalOrganizer(email="user@example.com")

    module.create_event(_fake_user(), "cal-key", replace(_meeting(), uid="new@example.com"), organizer)
    module.update_event(_fake_user(), "evt-key", _merge(meeting, title="Changed"), organizer)
    module.delete_event(_fake_user(), "evt-key")

    assert [call.kwargs["owner_uid"] for call in module._sources.propagate.call_args_list] == ["owner@example.com"] * 3
