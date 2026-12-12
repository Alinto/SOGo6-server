"""Unit tests for DavPostHandler - the resolver is patched."""

from http import HTTPStatus
from unittest.mock import patch

import pytest

from app.auth.User import User
from app.dav.handler.DavPostHandler import DavPostHandler
from app.dav.model.DavAccount import DavAccount
from app.dav.model.DavRequest import DavRequest
from app.dav.resource.DavCalendarObjectResource import DavCalendarObjectResource
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavText import DavText
from app.utils import errors as err
from app.utils.exceptions import RequestException

OUTBOX = "alice@example.org/Calendar/outbox/"


class FakeResource:
    def __init__(self, methods=frozenset({"OPTIONS", "PROPFIND", "POST"})):
        self._methods = methods
        self.posted = []

    def methods(self):
        return self._methods

    def post(self, body, media_type, charset):
        self.posted.append((body, media_type, charset))
        return b"<schedule-response/>"


def _process(resource=None, error=None, path=OUTBOX):
    def _resolve(path, context):
        if error is not None:
            raise RequestException(error=error)
        return resource

    with patch("app.dav.handler.DavPostHandler.DavResourceResolver.resolve", side_effect=_resolve):
        request = DavRequest(
            method="POST", path=path, headers={}, body=b"VCALENDAR", media_type="text/calendar", charset="utf-8"
        )
        return DavPostHandler(authenticator=None).process(request, context=None)


# ========== Tests for process ==========


def test_post_outbox_answers_schedule_response():
    outbox = FakeResource()
    response = _process(outbox)
    assert response.status == HTTPStatus.OK
    assert response.headers == {"Content-Type": "application/xml; charset=utf-8"}
    assert response.body == b"<schedule-response/>"
    assert outbox.posted == [(b"VCALENDAR", "text/calendar", "utf-8")]


def test_post_not_allowed_lists_methods():
    calendar = FakeResource(methods=frozenset({"OPTIONS", "PROPFIND"}))
    response = _process(calendar, path="alice@example.org/Calendar/personal/")
    assert response.status == HTTPStatus.METHOD_NOT_ALLOWED
    assert response.headers == {"Allow": "OPTIONS, PROPFIND"}
    assert not calendar.posted


def test_post_unknown_path_not_found():
    with pytest.raises(RequestException) as ex:
        _process(error=err.ERROR_DAV_RESOURCE_NOT_FOUND, path="bob@example.org/Calendar/outbox/")
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND


# ========== Tests for the files of a calendar object (RFC 8607) ==========

OBJECT = "alice@example.org/Calendar/personal/k-event.ics"


class FakeFileObject(DavCalendarObjectResource):
    """Calendar object recording the files it manages, at the entity tag "v1"."""

    def __init__(self, error=None):
        super().__init__(
            account=DavAccount(user=User("alice@example.org", "secret"), alias=None, root="/dav/"),
            calendar_name="personal",
            object_name="k-event.ics",
            properties=DavProps(values={DavName(namespace="DAV:", name="getetag"): DavText(value='"v1"')}),
            calendar_interface=None,
        )
        self.error = error
        self.managed = []

    def manage_file(self, action, managed_id, body, media_type, filename):
        if self.error is not None:
            raise RequestException(error=self.error)
        self.managed.append((action, managed_id, body, media_type, filename))
        return None if action == "attachment-remove" else "k-new"


def _post_file(query, resource=None, headers=None, body=b"pdf"):
    resource = resource or FakeFileObject()
    with patch("app.dav.handler.DavPostHandler.DavResourceResolver.resolve", return_value=resource):
        request = DavRequest(
            method="POST", path=OBJECT, headers=headers or {}, body=body, media_type="application/pdf", query=query
        )
        return DavPostHandler(authenticator=None).process(request, context=None), resource


def test_post_attachment_add():
    disposition = {"content-disposition": "attachment; filename*=UTF-8''r%C3%A9sum%C3%A9.pdf"}
    response, resource = _post_file({"action": ["attachment-add"]}, headers=disposition)
    assert response.status == HTTPStatus.CREATED
    assert response.headers == {
        "ETag": '"v1"',
        "Cal-Managed-ID": "k-new",
        "Location": "/dav/alice@example.org/Calendar/personal/k-event.ics/k-new",
    }
    assert resource.managed == [("attachment-add", None, b"pdf", "application/pdf", "résumé.pdf")]


@pytest.mark.parametrize("schedule_tag, status", [('"s1"', HTTPStatus.CREATED), ('"s0"', None)])
def test_post_attachment_with_the_schedule_tag(schedule_tag, status):
    """A file is added on the version of the schedule tag of a scheduling object (RFC 6638 section 8.3)."""
    resource = FakeFileObject()
    resource._properties = DavProps(
        values={
            **resource._properties.values,
            DavName(namespace="urn:ietf:params:xml:ns:caldav", name="schedule-tag"): DavText(value='"s1"'),
        }
    )
    headers = {"if-schedule-tag-match": schedule_tag}
    if status is None:
        with pytest.raises(RequestException) as ex:
            _post_file({"action": ["attachment-add"]}, resource=resource, headers=headers)
        assert ex.value.error is err.ERROR_DAV_PRECONDITION_FAILED
    else:
        response, _ = _post_file({"action": ["attachment-add"]}, resource=resource, headers=headers)
        assert response.status == status


def test_post_attachment_update():
    disposition = {"content-disposition": 'attachment; filename="b.pdf"'}
    response, resource = _post_file({"action": ["attachment-update"], "managed-id": ["k1"]}, headers=disposition)
    assert (response.status, response.headers["Cal-Managed-ID"]) == (HTTPStatus.OK, "k-new")
    # Apple Calendar reads the URL of the file in Location, which CalendarServer gives, and fails without it
    assert response.headers["Location"] == "/dav/alice@example.org/Calendar/personal/k-event.ics/k-new"
    assert resource.managed == [("attachment-update", "k1", b"pdf", "application/pdf", "b.pdf")]


def test_post_attachment_remove():
    response, resource = _post_file({"action": ["attachment-remove"], "managed-id": ["k1"]}, body=b"ignored")
    assert response.status == HTTPStatus.NO_CONTENT
    assert response.headers == {"ETag": '"v1"'}
    assert resource.managed == [("attachment-remove", "k1", b"", "application/pdf", "")]


@pytest.mark.parametrize(
    "query, error",
    [
        ({"action": ["attachment-move"]}, err.ERROR_DAV_ACTION_INVALID),
        ({"action": ["attachment-add", "attachment-add"]}, err.ERROR_DAV_ACTION_INVALID),
        ({"action": ["attachment-add"], "rid": ["M"]}, err.ERROR_DAV_RID_NOT_SUPPORTED),
        ({"action": ["attachment-add"], "managed-id": ["k1"]}, err.ERROR_DAV_MANAGED_ID_INVALID),
        ({"action": ["attachment-update"]}, err.ERROR_DAV_MANAGED_ID_INVALID),
        ({"action": ["attachment-remove"], "managed-id": ["k1", "k2"]}, err.ERROR_DAV_MANAGED_ID_INVALID),
    ],
)
def test_post_attachment_refused(query, error):
    with pytest.raises(RequestException) as ex:
        _post_file(query)
    assert ex.value.error is error


def test_post_attachment_too_large(monkeypatch):
    monkeypatch.setattr("app.dav.handler.DavPostHandler.DAV_MAX_ATTACHMENT_SIZE", 2)
    with pytest.raises(RequestException) as ex:
        _post_file({"action": ["attachment-add"]}, body=b"pdf")
    assert ex.value.error is err.ERROR_FILE_TOO_LARGE


def test_post_attachment_condition_failed():
    with pytest.raises(RequestException) as ex:
        _post_file({"action": ["attachment-add"]}, headers={"if-match": '"v0"'})
    assert ex.value.error is err.ERROR_DAV_PRECONDITION_FAILED
