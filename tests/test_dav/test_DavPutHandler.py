"""Unit tests for DavPutHandler - the resolver is patched."""

from http import HTTPStatus
from unittest.mock import patch

import pytest

from app.dav.handler.DavPutHandler import DavPutHandler
from app.dav.model.DavRequest import DavRequest
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavText import DavText
from app.utils import errors as err
from app.utils.exceptions import RequestException

GETETAG = DavName(namespace="DAV:", name="getetag")
CALENDAR = "alice@example.org/Calendar/personal"


class FakeResource:
    def __init__(self, methods=frozenset({"GET", "PUT"})):
        self._methods = methods
        self.written = []

    def methods(self):
        return self._methods

    def properties(self, names=None):
        return {GETETAG: DavText(value='"v1"')}

    def write(self, body, media_type, charset):
        self.written.append((body, media_type, charset))

    def create_member(self, name, body, media_type, charset):
        self.written.append((name, body, media_type, charset))


def _process(resources, path=f"{CALENDAR}/e.ics", headers=None):
    with patch(
        "app.dav.handler.DavPutHandler.DavResourceResolver.find", side_effect=lambda path, context: resources.get(path)
    ):
        request = DavRequest(
            method="PUT",
            path=path,
            headers=headers or {},
            body=b"VCALENDAR",
            media_type="text/calendar",
            charset="utf-8",
        )
        return DavPutHandler(authenticator=None).process(request, context=None)


@pytest.mark.parametrize("headers", [{}, {"if-match": '"v1"'}])
def test_put_replaces(headers):
    resource = FakeResource()
    response = _process({f"{CALENDAR}/e.ics": resource}, headers=headers)
    # Without entity tag: the object stored is not the one received
    assert (response.status, response.headers) == (HTTPStatus.NO_CONTENT, {})
    assert resource.written == [(b"VCALENDAR", "text/calendar", "utf-8")]


@pytest.mark.parametrize("headers", [{"if-match": '"v0"'}, {"if-none-match": "*"}])
def test_put_replace_condition_failed(headers):
    resource = FakeResource()
    with pytest.raises(RequestException) as ex:
        _process({f"{CALENDAR}/e.ics": resource}, headers=headers)
    assert ex.value.error is err.ERROR_DAV_PRECONDITION_FAILED
    assert not resource.written


@pytest.mark.parametrize("path", [f"{CALENDAR}/e.ics", f"{CALENDAR}/e.ics/"])
def test_put_creates(path):
    calendar = FakeResource()
    response = _process({CALENDAR: calendar}, path=path, headers={"if-none-match": "*"})
    assert (response.status, response.headers) == (HTTPStatus.CREATED, {})
    assert calendar.written == [("e.ics", b"VCALENDAR", "text/calendar", "utf-8")]


def test_put_deleted_since_read():
    calendar = FakeResource()
    with pytest.raises(RequestException) as ex:
        _process({CALENDAR: calendar}, headers={"if-match": '"v1"'})
    assert ex.value.error is err.ERROR_DAV_PRECONDITION_FAILED
    assert not calendar.written


def test_put_unknown_calendar():
    with pytest.raises(RequestException) as ex:
        _process({})
    assert ex.value.error is err.ERROR_DAV_PARENT_NOT_FOUND


def test_put_collection_not_allowed():
    calendar = FakeResource(methods=frozenset({"OPTIONS", "PROPFIND"}))
    response = _process({CALENDAR: calendar}, path=CALENDAR)
    assert response.status == HTTPStatus.METHOD_NOT_ALLOWED
    assert response.headers == {"Allow": "OPTIONS, PROPFIND"}
    assert not calendar.written
