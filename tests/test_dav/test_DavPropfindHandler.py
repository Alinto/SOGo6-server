"""Unit tests for DavPropfindHandler - the body is given parsed and the multistatus is captured before XML."""

from http import HTTPStatus
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.auth.User import User
from app.dav.handler.DavPropfindHandler import DavPropfindHandler
from app.dav.model.DavAccount import DavAccount
from app.dav.model.DavContext import DavContext
from app.dav.model.DavRequest import DavRequest
from app.dav.resource import DavResourceResolver as resolver_module
from app.dav.resource.DavCalendarFileResource import DavCalendarFileResource
from app.dav.resource.DavFreeBusyResource import DavFreeBusyResource
from app.dav.resource.DavPrincipalResource import DavPrincipalResource
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavHrefs import DavHrefs
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavPropResponse import DavPropResponse
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavResourceType import DavResourceType
from app.manager.dav.protocol.model.DavText import DavText
from app.manager.dav.protocol.model.enums.PropfindKind import PropfindKind
from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest
from app.utils import errors as err
from app.utils.exceptions import RequestException

PRINCIPAL = "/dav/alice@example.org/"
DISPLAYNAME = DavName(namespace="DAV:", name="displayname")
GETETAG = DavName(namespace="DAV:", name="getetag")
CALENDAR_HOME_SET = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="calendar-home-set")


class FakePropfindDeserializer:
    def __init__(self, result):
        self.result = result
        self.bodies = []

    def deserialize(self, data):
        self.bodies.append(data)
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

    def get_all_calendars(self):
        return {}

    def get_calendar(self, name):
        return DavProps(values={DISPLAYNAME: DavText(value="Personal")}) if name == "personal" else None

    def get_all_events(self, calendar_name, object_names=None):
        return {"k-event.ics": DavProps(values={GETETAG: DavText(value='"v1"')})}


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


def _context(root="/dav/"):
    user = User("alice@example.org", "secret", cn="Alice Martin")
    user.mail = "alice@example.org"
    return DavContext(
        process_settings=SimpleNamespace(),
        system_settings={},
        user_domain_settings={},
        account=DavAccount(user=user, alias=None, root=root),
        cache=SimpleNamespace(),
    )


CONTEXT = _context()


def _request(depth="0", root="/dav/"):
    headers = {} if depth is None else {"depth": depth}
    return DavRequest(method="PROPFIND", path="alice@example.org/", root=root, headers=headers, body=b"<propfind/>")


def _handler(propfind):
    handler = DavPropfindHandler(authenticator=None)
    handler._deserializer = FakePropfindDeserializer(propfind)
    handler._serializer = FakeMultistatusSerializer()
    return handler


def _process(propfind, depth="0"):
    """Run a PROPFIND on the principal, return the response and the multistatus given to the serializer."""
    handler = _handler(propfind)
    response = handler.process(_request(depth), CONTEXT)
    return response, handler._serializer.multistatuses[0]


# ========== Tests for Depth ==========


def test_depth_0_resource_only():
    response, multistatus = _process(PropfindRequest(kind=PropfindKind.PROP, props=(DISPLAYNAME,)))
    assert response.status == HTTPStatus.MULTI_STATUS
    assert response.headers == {"Content-Type": "application/xml; charset=utf-8"}
    assert response.body == b"<multistatus/>"
    assert [prop_response.href.path for prop_response in multistatus.responses] == [PRINCIPAL]


def test_depth_1_with_members():
    _, multistatus = _process(PropfindRequest(kind=PropfindKind.PROP, props=(DISPLAYNAME,)), depth="1")
    assert [prop_response.href.path for prop_response in multistatus.responses] == [
        PRINCIPAL,
        PRINCIPAL + "Calendar/",
        PRINCIPAL + "Contacts/",
    ]


def test_depth_1_on_calendar_lists_objects():
    handler = _handler(PropfindRequest(kind=PropfindKind.PROP, props=(GETETAG,)))
    request = DavRequest(
        method="PROPFIND", path="alice@example.org/Calendar/personal/", headers={"depth": "1"}, body=b"<propfind/>"
    )
    handler.process(request, CONTEXT)
    responses = handler._serializer.multistatuses[0].responses
    assert [prop_response.href.path for prop_response in responses] == [
        PRINCIPAL + "Calendar/personal/",
        PRINCIPAL + "Calendar/personal/k-event.ics",
    ]
    assert responses[1].found == {GETETAG: DavText(value='"v1"')}


def test_sogo5_root_in_hrefs():
    handler = _handler(PropfindRequest(kind=PropfindKind.PROP, props=(CALENDAR_HOME_SET,)))
    handler.process(_request(depth="1", root="/SOGo/dav/"), _context(root="/SOGo/dav/"))
    sogo5_principal = "/SOGo/dav/alice@example.org/"
    assert [prop_response.href.path for prop_response in handler._serializer.multistatuses[0].responses] == [
        sogo5_principal,
        sogo5_principal + "Calendar/",
        sogo5_principal + "Contacts/",
    ]
    assert handler._serializer.multistatuses[0].responses[0].found == {
        CALENDAR_HOME_SET: DavHrefs(hrefs=(DavHref(path=sogo5_principal + "Calendar/"),))
    }


@pytest.mark.parametrize(
    "depth, error",
    [
        (None, err.ERROR_DAV_PROPFIND_INFINITE_DEPTH),
        ("infinity", err.ERROR_DAV_PROPFIND_INFINITE_DEPTH),
        ("Infinity", err.ERROR_DAV_PROPFIND_INFINITE_DEPTH),
        ("2", err.ERROR_DAV_DEPTH_INVALID),
        ("foo", err.ERROR_DAV_DEPTH_INVALID),
    ],
)
def test_depth_refused(depth, error):
    handler = _handler(PropfindRequest(kind=PropfindKind.ALLPROP))
    with pytest.raises(RequestException) as ex:
        handler.process(_request(depth), CONTEXT)
    assert ex.value.error is error
    assert not handler._deserializer.bodies


# ========== Tests for the properties asked ==========


def test_prop_found_and_missing():
    _, multistatus = _process(PropfindRequest(kind=PropfindKind.PROP, props=(DISPLAYNAME, GETETAG, DISPLAYNAME)))
    assert multistatus.responses == (
        DavPropResponse(
            href=DavHref(path=PRINCIPAL), found={DISPLAYNAME: DavText(value="Alice Martin")}, missing=(GETETAG,)
        ),
    )


def test_propname():
    _, multistatus = _process(PropfindRequest(kind=PropfindKind.PROPNAME))
    names = DavPrincipalResource(account=CONTEXT.account, calendar_interface=FakeCalendarInterface()).properties()
    assert multistatus.responses == (
        DavPropResponse(href=DavHref(path=PRINCIPAL), found={name: DavText(value="") for name in names}),
    )


def test_allprop_webdav_and_included_properties():
    _, multistatus = _process(PropfindRequest(kind=PropfindKind.ALLPROP, props=(CALENDAR_HOME_SET, GETETAG)))
    assert multistatus.responses == (
        DavPropResponse(
            href=DavHref(path=PRINCIPAL),
            found={
                DavName(namespace="DAV:", name="resourcetype"): DavResourceType(
                    types=(DavName(namespace="DAV:", name="collection"), DavName(namespace="DAV:", name="principal"))
                ),
                DISPLAYNAME: DavText(value="Alice Martin"),
                CALENDAR_HOME_SET: DavHrefs(hrefs=(DavHref(path=PRINCIPAL + "Calendar/"),)),
            },
            missing=(GETETAG,),
        ),
    )


def test_propfind_of_freebusy_not_allowed():
    """The busy time of an address is only read by GET, as a file: no PROPFIND, its busy time not computed."""
    interface = MagicMock()
    freebusy = DavFreeBusyResource(
        account=DavAccount(user=User("alice@example.org", "secret"), alias=None, root="/dav/"),
        address="bob@example.org",
        calendar_interface=interface,
    )
    with patch("app.dav.handler.DavPropfindHandler.DavResourceResolver.resolve", return_value=freebusy):
        response = DavPropfindHandler(authenticator=None).process(
            DavRequest(
                method="PROPFIND",
                path="bob@example.org/freebusy.ifb",
                headers={"depth": "0"},
                body=b'<D:propfind xmlns:D="DAV:"><D:allprop/></D:propfind>',
            ),
            context=None,
        )
    assert response.status == HTTPStatus.METHOD_NOT_ALLOWED
    assert response.headers == {"Allow": "GET, HEAD, OPTIONS"}
    interface.get_account_freebusy_ics.assert_not_called()


def test_propfind_of_a_file_not_allowed():
    calendar_file = DavCalendarFileResource(
        account=DavAccount(user=User("alice@example.org", "secret"), alias=None, root="/dav/"),
        calendar_name="personal",
        object_name="k-event.ics",
        file_key="k1",
        calendar_interface=None,
    )
    with patch("app.dav.handler.DavPropfindHandler.DavResourceResolver.resolve", return_value=calendar_file):
        response = DavPropfindHandler(authenticator=None).process(
            DavRequest(
                method="PROPFIND",
                path="alice@example.org/Calendar/personal/k-event.ics/k1",
                headers={"depth": "0"},
                body=b'<D:propfind xmlns:D="DAV:"><D:allprop/></D:propfind>',
            ),
            context=None,
        )
    assert response.status == HTTPStatus.METHOD_NOT_ALLOWED
    assert response.headers == {"Allow": "GET, HEAD, OPTIONS"}

