"""Unit tests for DavMkcolHandler and DavMkcalendarHandler - the resolver is patched."""

from http import HTTPStatus
from unittest.mock import patch

import pytest

from app.dav.handler.DavMkcalendarHandler import DavMkcalendarHandler
from app.dav.handler.DavMkcolHandler import DavMkcolHandler
from app.dav.model.DavRequest import DavRequest
from app.manager.dav.protocol.DavPropertyException import DavPropertyException
from app.manager.dav.protocol.DavProtocolConst import CALDAV_CALENDAR, CARDDAV_ADDRESSBOOK, DAV_COLLECTION
from app.manager.dav.protocol.model.DavName import DavName
from app.utils import errors as err
from app.utils.exceptions import RequestException

DISPLAYNAME = DavName(namespace="DAV:", name="displayname")
COLOR = DavName(namespace="http://apple.com/ns/ical/", name="calendar-color")
MKCALENDAR = (
    b'<C:mkcalendar xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:A="http://apple.com/ns/ical/">'
    b"<D:set><D:prop><D:displayname>Work</D:displayname><A:calendar-color>#FF0000</A:calendar-color></D:prop>"
    b"</D:set></C:mkcalendar>"
)
MKCOL = (
    b'<D:mkcol xmlns:D="DAV:" xmlns:CR="urn:ietf:params:xml:ns:carddav"><D:set><D:prop><D:resourcetype>'
    b"<D:collection/><CR:addressbook/></D:resourcetype><D:displayname>Friends</D:displayname></D:prop></D:set>"
    b"</D:mkcol>"
)


class FakeHome:
    path = "/dav/alice@example.org/Calendar/"

    def __init__(self, refused=None):
        self.refused = refused
        self.created = []

    def create_collection(self, name, mkcol):
        if self.refused:
            raise DavPropertyException(refused=self.refused)
        self.created.append((name, mkcol))


class FakeExisting:
    def methods(self):
        return frozenset({"OPTIONS", "PROPFIND"})


def _process(handler_class, body, resources, media_type="application/xml"):
    """Process a request on alice@example.org/Calendar/new/, the resolver finding the resources of the paths given."""
    with patch("app.dav.handler.DavMkcolHandler.DavResourceResolver.find") as find:
        find.side_effect = lambda path, context: resources.get(path)
        request = DavRequest(
            method=handler_class._METHOD, path="alice@example.org/Calendar/new/", body=body, media_type=media_type
        )
        return handler_class(authenticator=None).process(request, context=None)


# ========== Tests for process ==========


def test_mkcalendar_created():
    home = FakeHome()
    response = _process(DavMkcalendarHandler, MKCALENDAR, {"alice@example.org/Calendar": home})
    assert (response.status, response.headers) == (HTTPStatus.CREATED, {"Cache-Control": "no-cache"})
    name, mkcol = home.created[0]
    assert name == "new"
    assert mkcol.resource_types == frozenset({DAV_COLLECTION, CALDAV_CALENDAR})
    assert set(mkcol.props.values) == {DISPLAYNAME, COLOR}


def test_mkcol_created():
    home = FakeHome()
    assert _process(DavMkcolHandler, MKCOL, {"alice@example.org/Calendar": home}).status == HTTPStatus.CREATED
    assert home.created[0][1].resource_types == frozenset({DAV_COLLECTION, CARDDAV_ADDRESSBOOK})


@pytest.mark.parametrize("handler_class", [DavMkcalendarHandler, DavMkcolHandler])
def test_existing_resource_not_allowed(handler_class):
    home = FakeHome()
    response = _process(
        handler_class, b"", {"alice@example.org/Calendar/new/": FakeExisting(), "alice@example.org/Calendar": home}
    )
    assert (response.status, response.headers) == (HTTPStatus.METHOD_NOT_ALLOWED, {"Allow": "OPTIONS, PROPFIND"})
    assert not home.created


def test_unknown_parent():
    with pytest.raises(RequestException) as ex:
        _process(DavMkcalendarHandler, b"", {})
    assert ex.value.error is err.ERROR_DAV_PARENT_NOT_FOUND


def test_mkcalendar_refused():
    home = FakeHome(refused={COLOR: err.ERROR_DAV_PROPERTY_VALUE_INVALID})
    response = _process(DavMkcalendarHandler, MKCALENDAR, {"alice@example.org/Calendar": home})
    body = response.body.decode()
    assert response.status == HTTPStatus.MULTI_STATUS
    assert "<D:href>/dav/alice@example.org/Calendar/new/</D:href>" in body
    assert "<D:prop><D:displayname /></D:prop><D:status>HTTP/1.1 424 Failed Dependency</D:status>" in body
    assert "<D:prop><IC:calendar-color /></D:prop><D:status>HTTP/1.1 409 Conflict</D:status>" in body


def test_mkcol_refused():
    home = FakeHome(refused={DISPLAYNAME: err.ERROR_DAV_PROPERTY_NOT_WRITABLE})
    response = _process(DavMkcolHandler, MKCOL, {"alice@example.org/Calendar": home})
    body = response.body.decode()
    assert response.status == HTTPStatus.FORBIDDEN
    assert "<D:mkcol-response" in body
    assert "<D:prop><D:displayname /></D:prop><D:status>HTTP/1.1 403 Forbidden</D:status>" in body


def test_body_not_xml():
    home = FakeHome()
    with pytest.raises(RequestException) as ex:
        _process(DavMkcalendarHandler, b"BEGIN:VCALENDAR", {"alice@example.org/Calendar": home}, "text/calendar")
    assert ex.value.error is err.ERROR_DAV_BODY_NOT_XML
    assert not home.created


def test_empty_body_of_any_type():
    home = FakeHome()
    response = _process(
        DavMkcalendarHandler, b"", {"alice@example.org/Calendar": home}, "application/x-www-form-urlencoded"
    )
    assert response.status == HTTPStatus.CREATED
