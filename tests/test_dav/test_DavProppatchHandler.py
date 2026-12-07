"""Unit tests for DavProppatchHandler - the body is given parsed and the multistatus is captured before XML."""

import logging
from http import HTTPStatus
from types import SimpleNamespace

import pytest

from app.auth.User import User
from app.dav.handler.DavProppatchHandler import DavProppatchHandler
from app.dav.model.DavAccount import DavAccount
from app.dav.model.DavContext import DavContext
from app.dav.model.DavRequest import DavRequest
from app.dav.resource import DavResourceResolver as resolver_module
from app.dav.resource.DavResourceResolver import DavResourceResolver
from app.manager.dav.protocol.DavPropertyException import DavPropertyException
from app.manager.dav.protocol.model.DavPropertyUpdate import DavPropertyUpdate
from app.manager.dav.protocol.model.DavPropResponse import DavPropResponse
from app.manager.dav.protocol.model.ProppatchRequest import ProppatchRequest
from app.utils import errors as err
from app.utils.exceptions import RequestException

PRINCIPAL = "/dav/alice@example.org/"
CALENDAR = PRINCIPAL + "Calendar/personal/"
DISPLAYNAME = "{DAV:}displayname"
COLOR = "{http://apple.com/ns/ical/}calendar-color"
ORDER = "{http://apple.com/ns/ical/}calendar-order"
UPDATES = (
    DavPropertyUpdate(name=DISPLAYNAME, text="Work"),
    DavPropertyUpdate(name=COLOR, text="#FF2968FF"),
    DavPropertyUpdate(name=DISPLAYNAME, remove=True),
    DavPropertyUpdate(name=ORDER, text="2"),
)


class FakeProppatchDeserializer:
    def __init__(self, result):
        self.result = result

    def deserialize(self, data):
        if self.result is None:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        return self.result


class FakeMultistatusSerializer:
    def __init__(self):
        self.multistatuses = []

    def serialize(self, data):
        self.multistatuses.append(data)
        return b"<multistatus/>"


class FakeCalendarInterface:
    def __init__(self, **_):
        pass


class FakeResource:
    def __init__(self, refused=None):
        self.path = CALENDAR
        self.refused = refused
        self.updates = []

    def update_properties(self, updates):
        self.updates.append(updates)
        if self.refused:
            raise DavPropertyException(refused=self.refused)


@pytest.fixture(autouse=True)
def calendar_interface(monkeypatch):
    monkeypatch.setattr(resolver_module, "InterfaceDavCalendar", FakeCalendarInterface)


def _context():
    user = User("alice@example.org", "secret", cn="Alice Martin")
    user.mail = "alice@example.org"
    return DavContext(
        process_settings=SimpleNamespace(),
        system_settings={},
        user_domain_settings={},
        account=DavAccount(user=user, alias=None, root="/dav/"),
        cache=SimpleNamespace(),
    )


def _process(proppatch, path="alice@example.org/"):
    """Run a PROPPATCH, return the response and the multistatus given to the serializer."""
    handler = DavProppatchHandler(authenticator=None)
    handler._deserializer = FakeProppatchDeserializer(proppatch)
    handler._serializer = FakeMultistatusSerializer()
    response = handler.process(DavRequest(method="PROPPATCH", path=path, body=b"<propertyupdate/>"), _context())
    return response, handler._serializer.multistatuses[0]


def _resolving(monkeypatch, resource):
    monkeypatch.setattr(DavResourceResolver, "resolve", staticmethod(lambda path, context: resource))


# ========== Tests for process ==========


def test_properties_written(monkeypatch):
    resource = FakeResource()
    _resolving(monkeypatch, resource)
    response, multistatus = _process(ProppatchRequest(updates=UPDATES))
    assert response.status == HTTPStatus.MULTI_STATUS
    assert response.headers == {"Content-Type": "application/xml; charset=utf-8"}
    assert response.body == b"<multistatus/>"
    assert resource.updates == [UPDATES]
    # A property set then removed is answered once, empty
    assert multistatus.responses == (DavPropResponse(href=CALENDAR, found={DISPLAYNAME: "", COLOR: "", ORDER: ""}),)


def test_property_refused_fails_the_others(monkeypatch):
    _resolving(monkeypatch, FakeResource(refused={ORDER: err.ERROR_DAV_PROPERTY_NOT_WRITABLE}))
    response, multistatus = _process(ProppatchRequest(updates=UPDATES))
    assert response.status == HTTPStatus.MULTI_STATUS
    assert multistatus.responses == (
        DavPropResponse(
            href=CALENDAR,
            failed={
                DISPLAYNAME: HTTPStatus.FAILED_DEPENDENCY,
                COLOR: HTTPStatus.FAILED_DEPENDENCY,
                ORDER: HTTPStatus.FORBIDDEN,
            },
        ),
    )


def test_resource_without_writable_property():
    _, multistatus = _process(ProppatchRequest(updates=UPDATES))
    assert multistatus.responses == (
        DavPropResponse(
            href=PRINCIPAL,
            failed={DISPLAYNAME: HTTPStatus.FORBIDDEN, COLOR: HTTPStatus.FORBIDDEN, ORDER: HTTPStatus.FORBIDDEN},
        ),
    )


@pytest.mark.parametrize(
    "proppatch, path, error",
    [
        (None, "alice@example.org/", err.ERROR_DAV_XML_INVALID),
        (ProppatchRequest(updates=UPDATES), "alice@example.org/Unknown/", err.ERROR_DAV_RESOURCE_NOT_FOUND),
    ],
)
def test_request_refused(proppatch, path, error):
    with pytest.raises(RequestException) as ex:
        _process(proppatch, path=path)
    assert ex.value.error is error


def test_refusal_logged_bounded(monkeypatch, caplog):
    names = [f"{{urn:x\n{index}}}{'p' * 5000}" for index in range(1000)]
    refused = {name: err.ERROR_DAV_PROPERTY_NOT_WRITABLE for name in names}
    _resolving(monkeypatch, FakeResource(refused=refused))
    with caplog.at_level(logging.WARNING):
        _process(ProppatchRequest(updates=tuple(DavPropertyUpdate(name=name, text="secret") for name in names)))
    assert "1000 properties" in caplog.text
    assert "'{urn:x\\n0}ppp" in caplog.text
    assert "secret" not in caplog.text
    assert len(caplog.text) < 1000
