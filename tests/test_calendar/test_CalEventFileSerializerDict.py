"""Unit tests for the files of an event in its dict form: stored as the database and the API read them."""

from datetime import datetime, timezone

from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalEventFile import CalEventFile
from app.module.calendar.serializer.CalEventDeserializerDict import CalEventDeserializerDict
from app.module.calendar.serializer.CalEventSerializerDict import CalEventSerializerDict

_FILE = CalEventFile(key="k1", filename="a.pdf", mime_type="application/pdf", size=3)


def test_event_files_round_trip():
    start = datetime(2026, 6, 1, 9, tzinfo=timezone.utc)
    event = CalEvent(uid="u", date_start=start, date_end=start, files=[_FILE])
    data = CalEventSerializerDict().serialize(event)
    assert data["files"] == [{"key": "k1", "filename": "a.pdf", "mime_type": "application/pdf", "size": 3}]
    assert CalEventDeserializerDict().deserialize(data).files == [_FILE]


def test_event_written_before_files_reads_none():
    assert CalEventDeserializerDict().deserialize({"uid": "u"}).files == []


def test_update_never_sets_files():
    origin = CalEvent(uid="u", files=[_FILE])
    forged = {"key": "forged", "filename": "x", "mime_type": "text/plain", "size": 1}
    merged = CalEventDeserializerDict().deserialize_with_update(origin, {"files": [forged]})
    assert merged.files == [_FILE]
