"""Unit tests for CalEventsSerializerDavProps - the properties of a calendar object."""

from dataclasses import replace
from datetime import datetime, timezone

from app.dav.serializer.CalEventsSerializerDavProps import CalEventsSerializerDavProps
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavText import DavText
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus

GETETAG = DavName(namespace="DAV:", name="getetag")
SCHEDULE_TAG = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="schedule-tag")
UPDATED_AT = datetime(2026, 11, 27, 9, tzinfo=timezone.utc)


def _row(key, title="Weekly", calendar_timezone=None):
    return CalEvent(
        key=key,
        uid="weekly@example.org",
        title=title,
        date_start=datetime(2026, 11, 2, 9, tzinfo=timezone.utc),
        date_end=datetime(2026, 11, 2, 10, tzinfo=timezone.utc),
        updated_at=UPDATED_AT,
        calendar_timezone=calendar_timezone,
    )


def _etag(rows):
    return CalEventsSerializerDavProps().serialize(rows).values[GETETAG]


# ========== Tests for serialize ==========


def test_content_type_and_quoted_etag():
    properties = CalEventsSerializerDavProps().serialize([_row("k-master")]).values
    assert properties[DavName(namespace="DAV:", name="getcontenttype")] == DavText(value="text/calendar; charset=utf-8")
    etag = properties[GETETAG].value
    assert etag.startswith('"') and etag.endswith('"')


def test_etag_changes_with_the_content_within_the_same_second():
    assert _etag([_row("k-master")]) != _etag([_row("k-master", title="Weekly, renamed")])


def test_etag_ignores_the_fields_computed_when_read():
    assert _etag([_row("k-master")]) == _etag([_row("k-master", calendar_timezone="Europe/Paris")])


def test_schedule_tag_of_a_scheduling_object():
    """An object with an organizer and attendees is a scheduling object (RFC 6638 section 3.1): it has a schedule
    tag."""
    organized = replace(
        _row("k-master"),
        organizer=CalOrganizer(email="alice@example.org"),
        attendees=[CalAttendee(email="bob@example.org")],
    )
    assert isinstance(CalEventsSerializerDavProps().serialize([organized]).values[SCHEDULE_TAG], DavText)
    assert SCHEDULE_TAG not in CalEventsSerializerDavProps().serialize([_row("k-master")]).values


def test_etag_of_a_scheduling_object_carries_its_schedule_tag():
    """The entity tag of a scheduling object starts with its schedule tag: an If-Match on a version of the same
    schedule is read as an If-Schedule-Tag-Match (see DavTag.carries_schedule_tag)."""
    organized = replace(
        _row("k-master"),
        organizer=CalOrganizer(email="alice@example.org"),
        attendees=[CalAttendee(email="bob@example.org")],
    )
    values = CalEventsSerializerDavProps().serialize([organized]).values
    assert values[GETETAG].value.startswith(values[SCHEDULE_TAG].value.rstrip('"') + "-")


def test_schedule_tag_changes_with_the_answer_of_the_owner():
    """The answer of the owner of the calendar is written by its client: it changes the schedule tag, the one of
    another attendee, applied by the server, does not."""
    attendees = [CalAttendee(email="bob@example.org"), CalAttendee(email="carol@example.org")]
    invitation = replace(_row("k-master"), organizer=CalOrganizer(email="alice@example.org"), attendees=attendees)
    serializer = CalEventsSerializerDavProps(owner=frozenset({"bob@example.org"}))

    def tag(statuses):
        answered = [replace(attendee, status=status) for attendee, status in zip(attendees, statuses)]
        return serializer.serialize([replace(invitation, attendees=answered)]).values[SCHEDULE_TAG]

    pending = tag([AttendeeStatus.NEEDS_ACTION, AttendeeStatus.NEEDS_ACTION])
    assert tag([AttendeeStatus.ACCEPTED, AttendeeStatus.NEEDS_ACTION]) != pending
    assert tag([AttendeeStatus.NEEDS_ACTION, AttendeeStatus.ACCEPTED]) == pending

