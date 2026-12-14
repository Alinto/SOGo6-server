"""Unit tests for DavProppatchHandler - the body is given parsed and the multistatus is captured before XML."""

import logging
from http import HTTPStatus
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.auth.User import User
from app.dav.handler.DavProppatchHandler import DavProppatchHandler
from app.dav.model.DavAccount import DavAccount
from app.dav.model.DavContext import DavContext
from app.dav.model.DavRequest import DavRequest
from app.dav.resource import DavResourceResolver as resolver_module
from app.dav.resource.DavCalendarFileResource import DavCalendarFileResource
from app.dav.resource.DavFreeBusyResource import DavFreeBusyResource
from app.dav.resource.DavResourceResolver import DavResourceResolver
from app.manager.dav.protocol.DavPropertyException import DavPropertyException
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavPropResponse import DavPropResponse
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavText import DavText
from app.manager.dav.protocol.model.ProppatchRequest import ProppatchRequest
from app.utils import errors as err
from app.utils.exceptions import RequestException

PRINCIPAL = "/dav/alice@example.org/"
CALENDAR = PRINCIPAL + "Calendar/personal/"
DISPLAYNAME = DavName(namespace="DAV:", name="displayname")
COLOR = DavName(namespace="http://apple.com/ns/ical/", name="calendar-color")
ORDER = DavName(namespace="http://apple.com/ns/ical/", name="calendar-order")
DESCRIPTION = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="calendar-description")
TRANSP = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="schedule-calendar-transp")
PROPS = DavProps(
    values={DISPLAYNAME: DavText(value="Work"), COLOR: DavText(value="#FF2968FF"), ORDER: DavText(value="2")},
    removed=frozenset({DESCRIPTION}),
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

    def schedules(self):
        return False


class FakeResource:
    def __init__(self, refused=None):
        self.path = CALENDAR
        self.refused = refused
        self.props = []

    def update_properties(self, props):
        self.props.append(props)
        if self.refused:
            raise DavPropertyException(refused=self.refused)


@pytest.fixture(autouse=True)
def calendar_interface(monkeypatch):
    monkeypatch.setattr(resolver_module, "InterfaceDavCalendar", FakeCalendarInterface)


class FakeContactInterface:
    """The contact interface the principal names the directories with: none."""

    def __init__(self, **kwargs):
        self.built_with = kwargs

    def serves(self):
        return True

    def get_all_directories(self):
        return []


@pytest.fixture(autouse=True)
def contact_interface(monkeypatch):
    monkeypatch.setattr(resolver_module, "InterfaceDavContact", FakeContactInterface)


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
    response, multistatus = _process(ProppatchRequest(props=PROPS))
    assert response.status == HTTPStatus.MULTI_STATUS
    assert response.headers == {"Content-Type": "application/xml; charset=utf-8"}
    assert response.body == b"<multistatus/>"
    assert resource.props == [PROPS]
    # The properties set and removed, empty
    assert multistatus.responses == (
        DavPropResponse(
            href=DavHref(path=CALENDAR),
            found={
                DISPLAYNAME: DavText(value=""),
                COLOR: DavText(value=""),
                ORDER: DavText(value=""),
                DESCRIPTION: DavText(value=""),
            },
        ),
    )


def test_property_refused_fails_the_others(monkeypatch):
    _resolving(monkeypatch, FakeResource(refused={ORDER: err.ERROR_DAV_PROPERTY_NOT_WRITABLE}))
    response, multistatus = _process(ProppatchRequest(props=PROPS))
    assert response.status == HTTPStatus.MULTI_STATUS
    assert multistatus.responses == (
        DavPropResponse(
            href=DavHref(path=CALENDAR),
            failed={
                DISPLAYNAME: HTTPStatus.FAILED_DEPENDENCY,
                COLOR: HTTPStatus.FAILED_DEPENDENCY,
                ORDER: HTTPStatus.FORBIDDEN,
                DESCRIPTION: HTTPStatus.FAILED_DEPENDENCY,
            },
        ),
    )


def test_value_refused_by_the_body(monkeypatch):
    resource = FakeResource()
    _resolving(monkeypatch, resource)
    proppatch = ProppatchRequest(
        props=DavProps(values={COLOR: DavText(value="#FF2968")}), refused={TRANSP: err.ERROR_DAV_PROPERTY_VALUE_INVALID}
    )
    _, multistatus = _process(proppatch)
    # Nothing is written
    assert not resource.props
    assert multistatus.responses == (
        DavPropResponse(
            href=DavHref(path=CALENDAR), failed={COLOR: HTTPStatus.FAILED_DEPENDENCY, TRANSP: HTTPStatus.CONFLICT}
        ),
    )


def test_resource_without_writable_property():
    _, multistatus = _process(ProppatchRequest(props=PROPS))
    # The description the principal does not have is not refused: its removal is not an error
    assert multistatus.responses == (
        DavPropResponse(
            href=DavHref(path=PRINCIPAL),
            failed={
                DISPLAYNAME: HTTPStatus.FORBIDDEN,
                COLOR: HTTPStatus.FORBIDDEN,
                ORDER: HTTPStatus.FORBIDDEN,
                DESCRIPTION: HTTPStatus.FAILED_DEPENDENCY,
            },
        ),
    )


@pytest.mark.parametrize(
    "proppatch, path, error",
    [
        (None, "alice@example.org/", err.ERROR_DAV_XML_INVALID),
        (ProppatchRequest(props=PROPS), "alice@example.org/Unknown/", err.ERROR_DAV_RESOURCE_NOT_FOUND),
    ],
)
def test_request_refused(proppatch, path, error):
    with pytest.raises(RequestException) as ex:
        _process(proppatch, path=path)
    assert ex.value.error is error


def test_refusal_logged_bounded(monkeypatch, caplog):
    names = [DavName(namespace=f"urn:x\n{index}", name="p" * 5000) for index in range(1000)]
    refused = {name: err.ERROR_DAV_PROPERTY_NOT_WRITABLE for name in names}
    _resolving(monkeypatch, FakeResource(refused=refused))
    with caplog.at_level(logging.WARNING):
        _process(ProppatchRequest(props=DavProps(values={name: "secret" for name in names})))
    assert "1000 properties" in caplog.text
    assert "'{urn:x\\n0}ppp" in caplog.text
    assert "secret" not in caplog.text
    assert len(caplog.text) < 1000


def test_proppatch_of_freebusy_not_allowed():
    freebusy = DavFreeBusyResource(
        account=DavAccount(user=User("alice@example.org", "secret"), alias=None, root="/dav/"),
        address="bob@example.org",
        calendar_interface=None,
    )
    with patch("app.dav.handler.DavProppatchHandler.DavResourceResolver.resolve", return_value=freebusy):
        response = DavProppatchHandler(authenticator=None).process(
            DavRequest(
                method="PROPPATCH",
                path="bob@example.org/freebusy.ifb",
                headers={},
                body=(
                    b'<D:propertyupdate xmlns:D="DAV:"><D:set><D:prop><D:displayname>x</D:displayname></D:prop>'
                    b"</D:set></D:propertyupdate>"
                ),
            ),
            context=None,
        )
    assert response.status == HTTPStatus.METHOD_NOT_ALLOWED
    assert response.headers == {"Allow": "GET, HEAD, OPTIONS"}


def test_proppatch_of_a_file_not_allowed():
    calendar_file = DavCalendarFileResource(
        account=DavAccount(user=User("alice@example.org", "secret"), alias=None, root="/dav/"),
        calendar_name="personal",
        object_name="k-event.ics",
        file_key="k1",
        calendar_interface=None,
    )
    with patch("app.dav.handler.DavProppatchHandler.DavResourceResolver.resolve", return_value=calendar_file):
        response = DavProppatchHandler(authenticator=None).process(
            DavRequest(
                method="PROPPATCH",
                path="alice@example.org/Calendar/personal/k-event.ics/k1",
                headers={},
                body=(
                    b'<D:propertyupdate xmlns:D="DAV:"><D:set><D:prop><D:displayname>x</D:displayname></D:prop>'
                    b"</D:set></D:propertyupdate>"
                ),
            ),
            context=None,
        )
    assert response.status == HTTPStatus.METHOD_NOT_ALLOWED
    assert response.headers == {"Allow": "GET, HEAD, OPTIONS"}

