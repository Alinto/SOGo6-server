"""Unit tests for CalEventsSerializerDavProps - the properties of a calendar object."""

from datetime import datetime, timezone

from app.dav.serializer.CalEventsSerializerDavProps import CalEventsSerializerDavProps
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavText import DavText
from app.module.calendar.model.CalEvent import CalEvent

GETETAG = DavName(namespace="DAV:", name="getetag")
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
