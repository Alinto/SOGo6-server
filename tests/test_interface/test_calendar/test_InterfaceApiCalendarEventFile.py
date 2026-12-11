"""Unit tests for InterfaceApiCalendarCalendar - the files of the events."""
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from app.interface.calendar.InterfaceApiCalendarCalendar import InterfaceApiCalendarCalendar
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalEventFile import CalEventFile
from app.module.calendar.serializer.CalEventFileSerializerDict import CalEventFileSerializerDict
from app.utils import errors as err
from app.utils.exceptions import RequestException

_FILE = CalEventFile(key="k1", filename="a.pdf", mime_type="application/pdf", size=3)
_START = datetime(2026, 3, 1, 9, tzinfo=timezone.utc)


def _make_event():
    return CalEvent(uid="evt@example.com", title="Test", date_start=_START, date_end=_START, key="evt-key")


def _build_interface(module):
    inter = object.__new__(InterfaceApiCalendarCalendar)
    inter.user = MagicMock()
    inter.user.uid = "user@example.com"
    inter.user.mail = "user@example.com"
    inter.module = module
    inter.module.get_event_calendar.return_value.user_uid = inter.user.uid
    inter._mail_outgoing = MagicMock()
    inter._file_serializer = CalEventFileSerializerDict()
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
