"""Unit tests for InterfaceApiCalendarEventFile - the files of the events."""
from dataclasses import replace
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from app.config.settings.DomainSettings import CalendarContactSettingsObj
from app.interface.calendar.InterfaceApiCalendarEvent import InterfaceApiCalendarEvent
from app.interface.calendar.InterfaceApiCalendarEventFile import InterfaceApiCalendarEventFile
from app.module.calendar.imip.ImipBuilder import ImipBuilder
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalEventFile import CalEventFile
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.serializer.CalEventDeserializerDict import CalEventDeserializerDict
from app.module.calendar.serializer.CalEventFileSerializerDict import CalEventFileSerializerDict
from app.module.calendar.serializer.CalEventSerializerDict import CalEventSerializerDict
from app.utils import errors as err
from app.utils.exceptions import RequestException
from tests.test_calendar.fake_sources import FakeSources
from tests.test_calendar.fake_storage import FakeStorage


class _Interfaces(InterfaceApiCalendarEventFile, InterfaceApiCalendarEvent):
    """The calendar interfaces of the REST API these tests exercise, as one."""


_FILE = CalEventFile(key="k1", filename="a.pdf", mime_type="application/pdf", size=3)
_START = datetime(2026, 3, 1, 9, tzinfo=timezone.utc)


def _make_event():
    return CalEvent(
        uid="evt@example.com", title="Test", date_start=_START, date_end=_START, key="evt-key",
        object_name="evt@example.com.ics",
    )


def _build_interface(module):
    inter = object.__new__(_Interfaces)
    inter.user = MagicMock()
    inter.user.uid = "user@example.com"
    inter.user.mail = "user@example.com"
    inter.module = module
    inter.module.get_event_calendar.return_value.user_uid = inter.user.uid
    inter._mail_outgoing = MagicMock()
    # A domain without resources: no user source is queried for them
    inter._user_source_module = MagicMock()
    inter._user_source_module.has_resource_source.return_value = False
    inter._file_serializer = CalEventFileSerializerDict()
    inter.settings = CalendarContactSettingsObj()
    # The REQUEST built as the calendar module builds it, on calendars and a storage of no event and no file
    inter.module.build_imip_requests.side_effect = ImipBuilder(FakeStorage(), FakeSources()).build_request
    return inter


# ========== create / update / delete ==========


def test_create_event_file():
    module = MagicMock()
    module.create_event_file.return_value = (_make_event(), _FILE)
    inter = _build_interface(module)
    response, status = inter.create_event_file("evt-key", data=b"pdf", filename="a.pdf", mime_type="application/pdf")
    assert status == 201
    assert response["data"] == {"key": "k1", "filename": "a.pdf", "mime_type": "application/pdf", "size": 3}
    kwargs = module.create_event_file.call_args.kwargs
    assert (kwargs["event_key"], kwargs["data"], kwargs["filename"], kwargs["mime_type"]) == (
        "evt-key",
        b"pdf",
        "a.pdf",
        "application/pdf",
    )
    assert inter._mail_outgoing.method_calls == []


def test_create_event_file_by_attendee_refused():
    module = MagicMock()
    module.create_event_file.side_effect = RequestException(error=err.ERROR_CALENDAR_NOT_ORGANIZER)
    response, status = _build_interface(module).create_event_file(
        "evt-key", data=b"pdf", filename="a.pdf", mime_type="application/pdf"
    )
    assert (status, response["error_code"]) == (403, "S000618")


def test_update_event_file():
    new = CalEventFile(key="k2", filename="b.txt", mime_type="text/plain", size=3)
    module = MagicMock()
    module.update_event_file.return_value = (_make_event(), new)
    inter = _build_interface(module)
    response, status = inter.update_event_file("evt-key", "k1", data=b"new", filename="b.txt", mime_type="text/plain")
    assert status == 200
    assert response["data"]["key"] == "k2"
    assert module.update_event_file.call_args.kwargs["file_key"] == "k1"
    assert inter._mail_outgoing.method_calls == []


def test_delete_event_file():
    module = MagicMock()
    module.delete_event_file.return_value = _make_event()
    inter = _build_interface(module)
    response, status = inter.delete_event_file("evt-key", "k1")
    assert (status, response["error_code"], response["data"]) == (200, "S000000", None)
    assert module.delete_event_file.call_args.kwargs["file_key"] == "k1"
    assert inter._mail_outgoing.method_calls == []


# ========== get ==========


def test_get_event_file_headers():
    stored = CalEventFile(key="k1", filename='résumé "a";b.html', mime_type="text/html", size=3)
    module = MagicMock()
    module.get_event_file.return_value = (stored, b"<b>")
    payload, status, headers = _build_interface(module).get_event_file("evt-key", "k1")
    assert (payload, status) == (b"<b>", 200)
    assert headers == {
        "Content-Type": "text/html",
        "Content-Disposition": "attachment; filename*=UTF-8''r%C3%A9sum%C3%A9%20%22a%22%3Bb.html",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox",
        "Cache-Control": "private, no-store",
    }


@pytest.mark.parametrize(
    "error, status", [(err.ERROR_CALENDAR_EVENT_FILE_NOT_FOUND, 404), (err.ERROR_CALENDAR_EVENT_FILE_GONE, 410)]
)
def test_get_event_file_errors(error, status):
    module = MagicMock()
    module.get_event_file.side_effect = RequestException(error=error)
    response, got = _build_interface(module).get_event_file("evt-key", "k1")
    assert (got, response["error_code"], response["data"]) == (status, error.c, None)


# ========== invitation sent again ==========


def _invitation():
    return CalEvent(
        uid="evt@example.com", title="Test", date_start=_START, date_end=_START, key="evt-key",
        object_name="evt@example.com.ics",
        organizer=CalOrganizer(email="user@example.com"), attendees=[CalAttendee(email="bob@example.com")],
    )


@pytest.mark.parametrize(
    "call, returned",
    [
        ("create_event_file", (_make_event(), _FILE)),
        ("update_event_file", (_make_event(), _FILE)),
        ("delete_event_file", _make_event()),
    ],
)
def test_file_change_sends_invitation_again(call, returned):
    """A change of the files sends the invitation again with all of them (RFC 8607 section 3.12.6), the event read
    again by its key."""
    module = MagicMock()
    getattr(module, call).return_value = returned
    inter = _build_interface(module)
    inter.module.build_imip_requests.side_effect = ImipBuilder(FakeStorage(), FakeSources(_invitation())).build_request
    arguments = {"event_key": "evt-key"}
    if call != "delete_event_file":
        arguments |= {"data": b"abc", "filename": "a.pdf", "mime_type": "application/pdf"}
    if call != "create_event_file":
        arguments["file_key"] = "k1"
    getattr(inter, call)(**arguments)
    assert inter._mail_outgoing.send_raw_message.call_args.args[1]["To"] == "bob@example.com"


def test_file_change_without_files_in_the_invitations():
    """The domain does not attach the files: a change of files sends the invitation again all the same, without
    them (RFC 8607 section 3.12.6)."""
    storage = FakeStorage()
    storage.blobs["k1"] = (b"pdf", "application/pdf")
    module = MagicMock()
    module.delete_event_file.return_value = _make_event()
    inter = _build_interface(module)
    sources = FakeSources(replace(_invitation(), files=[_FILE]))
    inter.module.build_imip_requests.side_effect = ImipBuilder(storage, sources).build_request
    inter.settings = CalendarContactSettingsObj({"SOGO_D_CALENDAR_INVITATION_FILES_ENABLED": False})
    inter.delete_event_file(event_key="evt-key", file_key="k1")
    message = inter._mail_outgoing.send_raw_message.call_args.args[1]
    assert message.get_content_type() == "multipart/alternative"


def test_created_invitation_carries_its_files():
    """The invitation of an event created with files carries them after the text and the calendar."""
    storage = FakeStorage()
    storage.blobs["k1"] = (b"pdf", "application/pdf")
    created = replace(_invitation(), files=[_FILE])
    module = MagicMock()
    module.create_event.return_value = created
    inter = _build_interface(module)
    inter.module.build_imip_requests.side_effect = ImipBuilder(storage, FakeSources(created)).build_request
    inter.module.get_calendar.return_value.calendar.user_uid = inter.user.uid
    inter._event_deserializer = CalEventDeserializerDict()
    inter._event_serializer = CalEventSerializerDict()
    inter.create_event(
        "cal-key", {"title": "T", "date_start": "2026-03-01T09:00:00.000Z", "date_end": "2026-03-01T10:00:00.000Z"}
    )
    message = inter._mail_outgoing.send_raw_message.call_args.args[1]
    assert message.get_content_type() == "multipart/mixed"
    calendar = next(part for part in message.walk() if part.get_content_type() == "text/calendar")
    assert "ATTACH;FILENAME=a.pdf" in calendar.get_content()
