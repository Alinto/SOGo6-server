"""Unit tests for the iCalendar form of the files of the events: the ATTACH a CalDAV client reads (RFC 8607)."""

from datetime import datetime, timezone

from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalEventFile import CalEventFile
from app.module.calendar.serializer.CalEventDeserializerIcal import CalEventDeserializerIcal
from app.module.calendar.serializer.CalEventFileDeserializerIcal import CalEventFileDeserializerIcal
from app.module.calendar.serializer.CalEventFileSerializerIcal import CalEventFileSerializerIcal
from app.module.calendar.serializer.CalEventSerializerIcal import CalEventSerializerIcal
from app.module.calendar.serializer.CalEventsSerializerIcal import CalEventsSerializerIcal
from app.module.calendar.serializer.CalObjectSerializerIcal import CalObjectSerializerIcal

_URL = "https://dav.example.org/SOGo/dav/alice/Calendar/personal/abc.ics"
_FILE = CalEventFile(key="k1", filename='a; b,"c".pdf', mime_type="application/pdf", size=3)
_START = datetime(2026, 12, 1, 9, tzinfo=timezone.utc)


def _vcalendar(*lines):
    return "\r\n".join(
        [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//Test//EN",
            "BEGIN:VEVENT",
            "UID:u@example.org",
            "DTSTART:20261201T090000Z",
            "DTEND:20261201T100000Z",
            *lines,
            "END:VEVENT",
            "END:VCALENDAR",
            "",
        ]
    )


# ========== Tests for serialize ==========


def test_serialize():
    prop = CalEventFileSerializerIcal(_URL + "/").serialize(_FILE)
    assert str(prop) == _URL + "/k1"
    assert dict(prop.params) == {
        "MANAGED-ID": "k1",
        "FILENAME": 'a; b,"c".pdf',
        "SIZE": "3",
        "FMTTYPE": "application/pdf",
    }


def test_round_trip():
    prop = CalEventFileSerializerIcal(_URL).serialize(_FILE)
    assert CalEventFileDeserializerIcal().deserialize(prop) == _FILE


def test_object_writes_files_and_event_reads_them_cited():
    event = CalEvent(uid="u@example.org", date_start=_START, date_end=_START, files=[_FILE])
    ics = CalObjectSerializerIcal(
        CalEventsSerializerIcal(CalEventSerializerIcal()), file_serializer=CalEventFileSerializerIcal(_URL)
    ).serialize([event])
    read = CalEventDeserializerIcal().deserialize(ics)
    assert read.files_cited == [_FILE]
    assert [attachment.url for attachment in read.attachments] == [_URL + "/k1"]
    assert read.files == []


def test_object_without_file_serializer_writes_no_file():
    event = CalEvent(uid="u@example.org", date_start=_START, date_end=_START, files=[_FILE])
    ics = CalObjectSerializerIcal(CalEventsSerializerIcal(CalEventSerializerIcal())).serialize([event])
    assert "ATTACH" not in ics


def test_event_serializer_writes_no_file():
    event = CalEvent(uid="u@example.org", date_start=_START, date_end=_START, files=[_FILE])
    assert "ATTACH" not in CalEventSerializerIcal().serialize(event)


# ========== Tests for deserialize ==========


def test_deserialize_cited_file_stays_a_link():
    event = CalEventDeserializerIcal().deserialize(
        _vcalendar(
            "ATTACH;MANAGED-ID=k1;FILENAME=a.pdf;SIZE=3;FMTTYPE=application/pdf:" + _URL + "/k1",
            "ATTACH:https://example.org/agenda.pdf",
        )
    )
    assert event.files_cited == [CalEventFile(key="k1", filename="a.pdf", mime_type="application/pdf", size=3)]
    assert [attachment.url for attachment in event.attachments] == [_URL + "/k1", "https://example.org/agenda.pdf"]


def test_deserialize_cited_file_without_its_details():
    event = CalEventDeserializerIcal().deserialize(_vcalendar("ATTACH;MANAGED-ID=k1;SIZE=big:" + _URL + "/k1"))
    assert event.files_cited == [CalEventFile(key="k1", filename="", mime_type="", size=0)]


def test_deserialize_inline_file_with_managed_id_stays_inline():
    event = CalEventDeserializerIcal().deserialize(
        _vcalendar("ATTACH;MANAGED-ID=k1;ENCODING=BASE64;VALUE=BINARY;FILENAME=a.txt:YWJj")
    )
    assert event.files_cited == []
    assert event.attachments[0].data == b"abc"


def test_deserialize_size_not_in_ascii_digits():
    event = CalEventDeserializerIcal().deserialize(_vcalendar("ATTACH;MANAGED-ID=k1;SIZE=\u00b2:" + _URL + "/k1"))
    assert event.files_cited[0].size == 0


def test_deserialize_parameters_of_several_values():
    event = CalEventDeserializerIcal().deserialize(
        _vcalendar(
            "ATTACH;MANAGED-ID=a,b:" + _URL + "/a",
            "ATTACH;MANAGED-ID=k1;FILENAME=x,y;SIZE=1,2;FMTTYPE=a/b,c/d:" + _URL + "/k1",
            "ATTACH;ENCODING=BASE64;VALUE=BINARY;FILENAME=x,y;FMTTYPE=a/b,c/d:YWJj",
        )
    )
    assert event.files_cited == [CalEventFile(key="k1", filename="", mime_type="", size=0)]
    assert [attachment.url for attachment in event.attachments[:2]] == [_URL + "/a", _URL + "/k1"]
    assert (event.attachments[2].data, event.attachments[2].filename, event.attachments[2].mime_type) == (
        b"abc",
        None,
        None,
    )


def test_deserialize_size_too_long():
    event = CalEventDeserializerIcal().deserialize(_vcalendar("ATTACH;MANAGED-ID=k1;SIZE=" + "9" * 5000 + ":" + _URL))
    assert event.files_cited[0].size == 0
