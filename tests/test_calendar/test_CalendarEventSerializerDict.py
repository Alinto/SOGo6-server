"""
Unit tests for CalEventSerializerDict.
Verifies that CalEvent objects are correctly serialized to the SOGo6 REST API schema.
"""
from datetime import datetime, timezone

import pytest

from app.module.calendar.model.CalAttachment import CalAttachment
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalConferenceData import CalConferenceData
from app.module.calendar.model.CalConferenceEntryPoint import CalConferenceEntryPoint
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalEventRelation import CalEventRelation
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalReminder import CalReminder
from app.module.calendar.model.enums.AttendeeRole import AttendeeRole
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.CalUserType import CalUserType
from app.module.calendar.model.enums.EventStatus import EventStatus
from app.module.calendar.model.enums.EventVisibility import EventVisibility
from app.module.calendar.model.enums.RelationType import RelationType
from app.module.calendar.model.enums.ReminderMethod import ReminderMethod
from app.module.calendar.model.enums.ScheduleAgent import ScheduleAgent
from app.module.calendar.model.enums.ShowAs import ShowAs
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.module.calendar.serializer.CalEventDeserializerDict import CalEventDeserializerDict
from app.module.calendar.serializer.CalAttendeeDeserializerDict import CalAttendeeDeserializerDict
from app.module.calendar.serializer.CalEventSerializerDict import CalEventSerializerDict

_UTC = timezone.utc


@pytest.fixture
def serializer():
    return CalEventSerializerDict()


@pytest.fixture
def minimal_event():
    return CalEvent(
        uid="evt@example.com",
        title="Standup",
        date_start=datetime(2026, 3, 19, 9, 30, tzinfo=_UTC),
        date_end=datetime(2026, 3, 19, 10, 0, tzinfo=_UTC),
    )


def test_dates_are_iso_utc_with_milliseconds(serializer, minimal_event):
    d = serializer.serialize(minimal_event)
    assert d["date_start"] == "2026-03-19T09:30:00.000Z"
    assert d["date_end"] == "2026-03-19T10:00:00.000Z"


def test_microseconds_truncated_to_milliseconds(serializer):
    event = CalEvent(
        uid="u@e.com", title="T",
        date_start=datetime(2026, 1, 1, 12, 0, 0, 500123, tzinfo=_UTC),
        date_end=datetime(2026, 1, 1, 13, tzinfo=_UTC),
    )
    assert serializer.serialize(event)["date_start"] == "2026-01-01T12:00:00.500Z"


def test_enums_serialized_as_lowercase_strings(serializer):
    event = CalEvent(
        uid="u@e.com", title="T",
        date_start=datetime(2026, 1, 1, tzinfo=_UTC),
        date_end=datetime(2026, 1, 1, 1, tzinfo=_UTC),
        status=EventStatus.CANCELLED,
        visibility=EventVisibility.PRIVATE,
        show_as=ShowAs.OUT_OF_OFFICE,
    )
    d = serializer.serialize(event)
    assert d["status"] == "cancelled"
    assert d["visibility"] == "private"
    assert d["show_as"] == "out-of-office"


def test_optional_fields_null_or_empty_when_absent(serializer, minimal_event):
    d = serializer.serialize(minimal_event)
    assert d["description"] is None
    assert d["url"] is None
    assert d["color"] is None
    assert d["organizer"] is None
    assert d["conference_data"] is None
    assert d["created_at"] is None
    assert d["attendees"] == []
    assert d["reminders"] == []
    assert d["attachments"] == []
    assert d["categories"] == []
    assert d["related_to"] == []
    assert d["extra_properties"] == {}


def test_organizer_all_fields(serializer):
    event = CalEvent(
        uid="u@e.com", title="T",
        date_start=datetime(2026, 1, 1, tzinfo=_UTC),
        date_end=datetime(2026, 1, 1, 1, tzinfo=_UTC),
        organizer=CalOrganizer(
            email="manager@example.com", name="Sarah",
            role=AttendeeRole.CHAIR, status=AttendeeStatus.ACCEPTED,
            sent_by="proxy@example.com", dir_ref="ldap://example.com/cn=Sarah",
        ),
    )
    org = serializer.serialize(event)["organizer"]
    assert org["email"] == "manager@example.com"
    assert org["role"] == "chair"
    assert org["status"] == "accepted"
    assert org["sent_by"] == "proxy@example.com"
    assert org["dir_ref"] == "ldap://example.com/cn=Sarah"


def test_attendee_all_fields(serializer):
    event = CalEvent(
        uid="u@e.com", title="T",
        date_start=datetime(2026, 1, 1, tzinfo=_UTC),
        date_end=datetime(2026, 1, 1, 1, tzinfo=_UTC),
        attendees=[CalAttendee(
            email="room@example.com", name="Room A",
            role=AttendeeRole.NON_PARTICIPANT, status=AttendeeStatus.ACCEPTED,
            rsvp=False, cutype=CalUserType.ROOM,
            delegated_from="alice@example.com", delegated_to="bob@example.com",
            sent_by="proxy@example.com", dir_ref="ldap://example.com/cn=Room",
        )],
    )
    att = serializer.serialize(event)["attendees"][0]
    assert att["role"] == "non-participant"
    assert att["cutype"] == "room"
    assert att["delegated_from"] == "alice@example.com"
    assert att["delegated_to"] == "bob@example.com"
    assert att["sent_by"] == "proxy@example.com"
    assert att["dir_ref"] == "ldap://example.com/cn=Room"


def test_attendee_reply_couple_roundtrips(serializer):
    """The reply-ordering bookkeeping survives the blob roundtrip (RFC 5546 2.1.5 persistence)."""
    stamped = CalAttendee(
        email="bob@example.com", status=AttendeeStatus.ACCEPTED,
        reply_sequence=2, reply_dtstamp=datetime(2026, 6, 1, 10, tzinfo=_UTC),
    )
    event = CalEvent(
        uid="u@e.com", title="T",
        date_start=datetime(2026, 1, 1, tzinfo=_UTC), date_end=datetime(2026, 1, 1, 1, tzinfo=_UTC),
        attendees=[stamped],
    )
    blob = serializer.serialize(event)["attendees"][0]
    back = CalAttendeeDeserializerDict().deserialize(blob)
    assert back.reply_sequence == 2
    assert back.reply_dtstamp == datetime(2026, 6, 1, 10, tzinfo=_UTC)


def test_related_to(serializer):
    event = CalEvent(
        uid="u@e.com", title="T",
        date_start=datetime(2026, 1, 1, tzinfo=_UTC),
        date_end=datetime(2026, 1, 1, 1, tzinfo=_UTC),
        related_to=[CalEventRelation(uid="parent@example.com", relation_type=RelationType.PARENT)],
    )
    rels = serializer.serialize(event)["related_to"]
    assert rels[0] == {"uid": "parent@example.com", "relation_type": "parent"}


def test_extra_properties(serializer):
    event = CalEvent(
        uid="u@e.com", title="T",
        date_start=datetime(2026, 1, 1, tzinfo=_UTC),
        date_end=datetime(2026, 1, 1, 1, tzinfo=_UTC),
        extra_properties={"X-CUSTOM-FIELD": "value"},
    )
    assert serializer.serialize(event)["extra_properties"] == {"X-CUSTOM-FIELD": "value"}


def test_reminders(serializer):
    event = CalEvent(
        uid="u@e.com", title="T",
        date_start=datetime(2026, 1, 1, tzinfo=_UTC),
        date_end=datetime(2026, 1, 1, 1, tzinfo=_UTC),
        reminders=[
            CalReminder(method=ReminderMethod.POPUP, minutes_before=15),
            CalReminder(method=ReminderMethod.EMAIL, minutes_before=60),
        ],
    )
    rems = serializer.serialize(event)["reminders"]
    assert rems[0] == {"method": "popup", "minutes_before": 15}
    assert rems[1] == {"method": "email", "minutes_before": 60}


# ==========================================================================
# VTODO fields
# ==========================================================================

def test_component_type_task(serializer):
    event = CalEvent(
        uid="t@e.com", title="T",
        date_start=datetime(2026, 1, 1, tzinfo=_UTC),
        date_end=datetime(2026, 1, 31, tzinfo=_UTC),
        component_type=ComponentType.TASK,
    )
    assert serializer.serialize(event)["component_type"] == "task"


def test_percent_complete_value(serializer):
    event = CalEvent(
        uid="t@e.com", title="T",
        date_start=datetime(2026, 1, 1, tzinfo=_UTC),
        date_end=datetime(2026, 1, 31, tzinfo=_UTC),
        component_type=ComponentType.TASK,
        percent_complete=60,
    )
    assert serializer.serialize(event)["percent_complete"] == 60


def test_completed_at_serialized(serializer):
    event = CalEvent(
        uid="t@e.com", title="T",
        date_start=datetime(2026, 1, 1, tzinfo=_UTC),
        date_end=datetime(2026, 1, 31, tzinfo=_UTC),
        component_type=ComponentType.TASK,
        completed_at=datetime(2026, 1, 15, 12, 0, 0, tzinfo=_UTC),
    )
    assert serializer.serialize(event)["completed_at"] == "2026-01-15T12:00:00.000Z"


# ========== Recurrence fields ==========

def test_recurrence_rule_serialized():
    event = CalEvent(
        uid="r@e.com", title="T",
        date_start=datetime(2026, 1, 1, tzinfo=_UTC),
        date_end=datetime(2026, 1, 1, 1, tzinfo=_UTC),
        recurrence_rule=CalRecurrenceRule(
            frequency=RecurrenceFrequency.WEEKLY,
            interval=2,
            by_day=["MO", "FR"],
            count=5,
        ),
    )
    rule = CalEventSerializerDict().serialize(event)["recurrence_rule"]
    assert rule["frequency"] == "weekly"
    assert rule["interval"] == 2
    assert rule["by_day"] == ["MO", "FR"]
    assert rule["count"] == 5
    assert rule["until"] is None


def test_recurrence_exceptions_serialized():
    event = CalEvent(
        uid="r@e.com", title="T",
        date_start=datetime(2026, 1, 1, tzinfo=_UTC),
        date_end=datetime(2026, 1, 1, 1, tzinfo=_UTC),
        recurrence_exceptions=[
            datetime(2026, 3, 7, 9, 0, 0, tzinfo=_UTC),
            datetime(2026, 3, 14, 9, 0, 0, tzinfo=_UTC),
        ],
    )
    exceptions = CalEventSerializerDict().serialize(event)["recurrence_exceptions"]
    assert exceptions == ["2026-03-07T09:00:00.000Z", "2026-03-14T09:00:00.000Z"]


def test_recurrence_id_serialized():
    event = CalEvent(
        uid="r@e.com", title="T",
        date_start=datetime(2026, 3, 7, 9, 0, 0, tzinfo=_UTC),
        date_end=datetime(2026, 3, 7, 10, 0, 0, tzinfo=_UTC),
        recurrence_id=datetime(2026, 3, 7, 9, 0, 0, tzinfo=_UTC),
    )
    assert CalEventSerializerDict().serialize(event)["recurrence_id"] == "2026-03-07T09:00:00.000Z"


# ========== dates_with_tz ==========

def test_dates_with_tz_event_timezone(serializer):
    event = CalEvent(
        uid="u@e.com", title="T",
        date_start=datetime(2026, 6, 10, 9, 0, tzinfo=_UTC),
        date_end=datetime(2026, 6, 10, 10, 0, tzinfo=_UTC),
        timezone="Europe/Paris",
    )
    d = serializer.serialize(event)["dates_with_tz"]
    # Europe/Paris in summer = UTC+2
    assert d["date_start_tz_event"] == "2026-06-10T11:00:00+02:00"
    assert d["date_end_tz_event"] == "2026-06-10T12:00:00+02:00"
    assert d["date_start_tz_calendar"] is None
    assert d["date_end_tz_calendar"] is None


def test_dates_with_tz_calendar_timezone(serializer):
    event = CalEvent(
        uid="u@e.com", title="T",
        date_start=datetime(2026, 1, 15, 8, 0, tzinfo=_UTC),
        date_end=datetime(2026, 1, 15, 9, 0, tzinfo=_UTC),
        timezone="UTC",
        calendar_timezone="America/New_York",
    )
    d = serializer.serialize(event)["dates_with_tz"]
    # America/New_York in winter = UTC-5
    assert d["date_start_tz_calendar"] == "2026-01-15T03:00:00-05:00"
    assert d["date_end_tz_calendar"] == "2026-01-15T04:00:00-05:00"


def test_dates_with_tz_both_timezones(serializer):
    event = CalEvent(
        uid="u@e.com", title="T",
        date_start=datetime(2026, 6, 10, 9, 0, tzinfo=_UTC),
        date_end=datetime(2026, 6, 10, 10, 0, tzinfo=_UTC),
        timezone="Europe/Paris",
        calendar_timezone="America/New_York",
    )
    d = serializer.serialize(event)["dates_with_tz"]
    assert d["date_start_tz_event"] == "2026-06-10T11:00:00+02:00"
    assert d["date_start_tz_calendar"] == "2026-06-10T05:00:00-04:00"


@pytest.mark.parametrize("timezone_name", ["Not/ATimezone", "/freeassociation.sourceforge.net/Europe/Paris"])
def test_dates_with_tz_unknown_timezone_returns_none(serializer, timezone_name):
    event = CalEvent(
        uid="u@e.com", title="T",
        date_start=datetime(2026, 1, 1, tzinfo=_UTC),
        date_end=datetime(2026, 1, 1, 1, tzinfo=_UTC),
        timezone=timezone_name,
    )
    d = serializer.serialize(event)["dates_with_tz"]
    assert d["date_start_tz_event"] is None
    assert d["date_end_tz_event"] is None


def test_dates_with_tz_no_timezone_all_none(serializer):
    event = CalEvent(
        uid="u@e.com", title="T",
        date_start=datetime(2026, 1, 1, tzinfo=_UTC),
        date_end=datetime(2026, 1, 1, 1, tzinfo=_UTC),
        timezone="",
    )
    d = serializer.serialize(event)["dates_with_tz"]
    assert all(v is None for v in d.values())


def test_conference_data_and_attachment(serializer):
    event = CalEvent(
        uid="u@e.com", title="T",
        date_start=datetime(2026, 1, 1, tzinfo=_UTC),
        date_end=datetime(2026, 1, 1, 1, tzinfo=_UTC),
        conference_data=CalConferenceData(
            type="zoom", url="https://zoom.us/j/123", conference_id="123",
            entry_points=[CalConferenceEntryPoint(type="video", uri="https://zoom.us/j/123", label="Zoom")],
        ),
        attachments=[CalAttachment(filename="report.pdf", mime_type="application/pdf", url="https://s.example.com/r.pdf", size=1024)],
    )
    d = serializer.serialize(event)
    assert d["conference_data"]["type"] == "zoom"
    assert d["conference_data"]["entry_points"][0]["label"] == "Zoom"
    assert d["attachments"][0]["filename"] == "report.pdf"


# ========== Detached occurrences (recurrence_id) ==========

def test_occurrence_deserialize_preserves_recurrence_id():
    rid_str = "2026-03-09T09:00:00.000Z"
    data = {
        "uid": "master@example.com", "title": "Modified",
        "date_start": rid_str, "date_end": "2026-03-09T11:00:00.000Z",
        "recurrence_id": rid_str,
    }
    restored = CalEventDeserializerDict().deserialize(data)
    assert restored.recurrence_id == datetime(2026, 3, 9, 9, 0, tzinfo=_UTC)
    assert restored.recurrence_rule is None


def test_schedule_agent_roundtrips(serializer):
    event = CalEvent(
        uid="u@e.com", title="T",
        date_start=datetime(2026, 1, 1, tzinfo=_UTC), date_end=datetime(2026, 1, 1, 1, tzinfo=_UTC),
        organizer=CalOrganizer(email="alice@example.com", schedule_agent=ScheduleAgent.CLIENT),
        attendees=[CalAttendee(email="bob@example.com", schedule_agent=ScheduleAgent.NONE)],
    )
    blob = serializer.serialize(event)
    back = CalEventDeserializerDict().deserialize(blob)
    assert back.organizer.schedule_agent == ScheduleAgent.CLIENT
    assert back.attendees[0].schedule_agent == ScheduleAgent.NONE
    # The default is not written: the stored form of the other events does not change
    default = serializer.serialize(CalEvent(
        uid="v@e.com", title="T",
        date_start=datetime(2026, 1, 1, tzinfo=_UTC), date_end=datetime(2026, 1, 1, 1, tzinfo=_UTC),
        organizer=CalOrganizer(email="alice@example.com"), attendees=[CalAttendee(email="bob@example.com")],
    ))
    assert "schedule_agent" not in default["organizer"] and "schedule_agent" not in default["attendees"][0]
    assert CalAttendeeDeserializerDict().deserialize(default["attendees"][0]).schedule_agent == ScheduleAgent.SERVER


def test_reminder_properties_roundtrip(serializer):
    kept = CalReminder(
        method=ReminderMethod.POPUP, minutes_before=15, extra_properties={"ACKNOWLEDGED": "20260101T000000Z"}
    )
    event = CalEvent(
        uid="u@e.com", title="T",
        date_start=datetime(2026, 1, 1, tzinfo=_UTC), date_end=datetime(2026, 1, 1, 1, tzinfo=_UTC),
        reminders=[kept, CalReminder(method=ReminderMethod.POPUP, minutes_before=5)],
    )
    blob = serializer.serialize(event)
    # Without properties, the stored form of a reminder does not change
    assert "extra_properties" not in blob["reminders"][1]
    assert CalEventDeserializerDict().deserialize(blob).reminders == event.reminders


def test_attendee_proposed_date_start(serializer):
    proposed = CalAttendee(email="bob@example.com", proposed_date_start=datetime(2026, 12, 13, 17, 30, tzinfo=_UTC))
    event = CalEvent(
        uid="u@e.com", title="T",
        date_start=datetime(2026, 1, 1, tzinfo=_UTC), date_end=datetime(2026, 1, 1, 1, tzinfo=_UTC),
        attendees=[proposed, CalAttendee(email="carol@example.com")],
    )
    blob = serializer.serialize(event)["attendees"]
    back = CalAttendeeDeserializerDict().deserialize(blob[0])
    assert back.proposed_date_start == datetime(2026, 12, 13, 17, 30, tzinfo=_UTC)
    assert "proposed_date_start" not in blob[1]
