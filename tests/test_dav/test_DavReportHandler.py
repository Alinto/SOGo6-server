"""Unit tests for DavReportHandler - the resolver is patched, the body is given parsed."""

from datetime import datetime, timezone
from http import HTTPStatus
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.auth.User import User
from app.dav.DavConst import DAV_ADDRESSBOOK_REPORTS, DAV_CALENDAR_REPORTS
from app.dav.handler.DavReportHandler import DavReportHandler
from app.dav.model.DavAccount import DavAccount
from app.dav.model.DavRequest import DavRequest
from app.dav.resource.DavAddressObjectResource import DavAddressObjectResource
from app.dav.resource.DavCalendarObjectResource import DavCalendarObjectResource
from app.dav.resource.DavCalendarResource import DavCalendarResource
from app.dav.resource.DavResource import DavResource
from app.manager.dav.protocol.model.AddressBookFilter import AddressBookFilter
from app.manager.dav.protocol.model.AddressBookMultigetRequest import AddressBookMultigetRequest
from app.manager.dav.protocol.model.AddressBookQueryRequest import AddressBookQueryRequest
from app.manager.dav.protocol.model.AddressDataRequest import AddressDataRequest
from app.manager.dav.protocol.model.CalendarFilter import CalendarFilter
from app.manager.dav.protocol.model.CalendarMultigetRequest import CalendarMultigetRequest
from app.manager.dav.protocol.model.CalendarQueryRequest import CalendarQueryRequest
from app.manager.dav.protocol.model.DavExpandedHrefs import DavExpandedHrefs
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavHrefs import DavHrefs
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavPropResponse import DavPropResponse
from app.manager.dav.protocol.model.DavText import DavText
from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange
from app.manager.dav.protocol.model.ExpandProperty import ExpandProperty
from app.manager.dav.protocol.model.ExpandPropertyRequest import ExpandPropertyRequest
from app.manager.dav.protocol.model.FreeBusyQueryRequest import FreeBusyQueryRequest
from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest
from app.manager.dav.protocol.model.enums.DavComponent import DavComponent
from app.manager.dav.protocol.model.enums.PropfindKind import PropfindKind
from app.utils import errors as err
from app.utils.exceptions import RequestException

CALENDAR = "/dav/alice@example.org/Calendar/personal/"
GETETAG = DavName(namespace="DAV:", name="getetag")
CALENDAR_DATA = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="calendar-data")


class FakeObject(DavCalendarObjectResource):
    def __init__(self, key):  # pylint: disable=super-init-not-called
        self.path = f"{CALENDAR}{key}.ics"
        self.contents = 0
        self.expands = []

    def calendar_data(self, expand):
        self.contents += 1
        self.expands.append(expand)
        return "BEGIN:VCALENDAR"

    def prop_response(self, propfind, extra=None):
        return DavPropResponse(href=DavHref(path=self.path), found={GETETAG: DavText(value='"v1"'), **(extra or {})})


class FakeCalendar:
    def __init__(self, methods=frozenset({"OPTIONS", "PROPFIND", "REPORT"})):
        self.path = CALENDAR
        self._methods = methods
        self.members = [FakeObject("k-1"), FakeObject("k-2")]
        self.named = []
        self.queries = []

    def methods(self):
        return self._methods

    def reports(self):
        return DAV_CALENDAR_REPORTS

    def has_content(self):
        return False

    def resources_named(self, hrefs):
        # As DavCalendarResource: the objects only, never the calendar itself
        self.named.append(hrefs)
        return {member.path: member for member in self.members if DavHref(path=member.path) in hrefs}

    def resources_matching(self, query):
        self.queries.append(query)
        return self.members[1:]


class FakeFreeBusyCalendar(DavCalendarResource):
    def __init__(self):  # pylint: disable=super-init-not-called
        self.path = CALENDAR
        self.free_busy = []

    def methods(self):
        return frozenset({"OPTIONS", "PROPFIND", "REPORT"})

    def free_busy_ics(self, start, end, objects):
        self.free_busy.append((start, end, objects))
        return "BEGIN:VCALENDAR"


class FakeDeserializer:
    def __init__(self, result):
        self.result = result

    def deserialize(self, data):
        return self.result


class FakeMultistatusSerializer:
    def __init__(self):
        self.multistatuses = []

    def serialize(self, data):
        self.multistatuses.append(data)
        return b"<multistatus/>"


def _process(resource, report, headers=None):
    handler = DavReportHandler(authenticator=None)
    handler._deserializer = FakeDeserializer(report)
    handler._serializer = FakeMultistatusSerializer()
    with patch("app.dav.handler.DavReportHandler.DavResourceResolver.resolve", return_value=resource):
        response = handler.process(
            DavRequest(method="REPORT", path="alice@example.org/Calendar/personal/", headers=headers or {}), None
        )
    return response, handler._serializer.multistatuses


def _multiget(*hrefs, props=(GETETAG, CALENDAR_DATA)):
    return CalendarMultigetRequest(
        propfind=PropfindRequest(kind=PropfindKind.PROP, props=props), hrefs=tuple(DavHref(path=href) for href in hrefs)
    )


# ========== Tests for calendar-multiget ==========


def test_multiget_in_order():
    calendar = FakeCalendar()
    response, [multistatus] = _process(calendar, _multiget(f"{CALENDAR}k-2.ics", f"{CALENDAR}k-1.ics"))
    assert response.status == HTTPStatus.MULTI_STATUS
    assert response.headers == {"Content-Type": "application/xml; charset=utf-8"}
    assert multistatus.responses == (
        DavPropResponse(
            href=DavHref(path=f"{CALENDAR}k-2.ics"),
            found={GETETAG: DavText(value='"v1"'), CALENDAR_DATA: DavText(value="BEGIN:VCALENDAR")},
        ),
        DavPropResponse(
            href=DavHref(path=f"{CALENDAR}k-1.ics"),
            found={GETETAG: DavText(value='"v1"'), CALENDAR_DATA: DavText(value="BEGIN:VCALENDAR")},
        ),
    )
    assert calendar.named == [(DavHref(path=f"{CALENDAR}k-2.ics"), DavHref(path=f"{CALENDAR}k-1.ics"))]


def test_href_of_no_object_not_found():
    hrefs = (f"{CALENDAR}unknown.ics", "/dav/bob@example.org/x.ics", CALENDAR)
    _, [multistatus] = _process(FakeCalendar(), _multiget(*hrefs))
    assert multistatus.responses == tuple(
        DavPropResponse(href=DavHref(path=href), status=HTTPStatus.NOT_FOUND) for href in hrefs
    )


def test_content_read_only_for_calendar_data():
    calendar = FakeCalendar()
    _, [multistatus] = _process(calendar, _multiget(f"{CALENDAR}k-1.ics", props=(GETETAG,)))
    assert multistatus.responses[0].found == {GETETAG: DavText(value='"v1"')}
    assert calendar.members[0].contents == 0


def test_resource_without_report_not_allowed():
    response, multistatuses = _process(FakeCalendar(methods=frozenset({"OPTIONS", "PROPFIND"})), _multiget("/a.ics"))
    assert response.status == HTTPStatus.METHOD_NOT_ALLOWED
    assert response.headers == {"Allow": "OPTIONS, PROPFIND"}
    assert not multistatuses


def test_expand_passed_to_the_objects():
    calendar = FakeCalendar()
    expand = DavTimeRange(
        start=datetime(2026, 11, 1, tzinfo=timezone.utc), end=datetime(2026, 12, 1, tzinfo=timezone.utc)
    )
    multiget = CalendarMultigetRequest(
        propfind=PropfindRequest(kind=PropfindKind.PROP, props=(CALENDAR_DATA,)),
        hrefs=(DavHref(path=f"{CALENDAR}k-1.ics"),),
        expand=expand,
    )
    _process(calendar, multiget)
    assert calendar.members[0].expands == [expand]


# ========== Tests for calendar-query ==========


def test_query_answers_the_matching_objects():
    calendar = FakeCalendar()
    expand = DavTimeRange(
        start=datetime(2026, 11, 1, tzinfo=timezone.utc), end=datetime(2026, 12, 1, tzinfo=timezone.utc)
    )
    query = CalendarQueryRequest(
        propfind=PropfindRequest(kind=PropfindKind.PROP, props=(GETETAG, CALENDAR_DATA)),
        calendar_filter=CalendarFilter(component=DavComponent.VEVENT),
        expand=expand,
        timezone="BEGIN:VCALENDAR",
    )
    response, [multistatus] = _process(calendar, query, headers={"depth": "1"})
    assert response.status == HTTPStatus.MULTI_STATUS
    assert multistatus.responses == (
        DavPropResponse(
            href=DavHref(path=f"{CALENDAR}k-2.ics"),
            found={GETETAG: DavText(value='"v1"'), CALENDAR_DATA: DavText(value="BEGIN:VCALENDAR")},
        ),
    )
    assert calendar.queries == [query]
    assert calendar.members[1].expands == [expand]
    assert not calendar.named


def test_query_on_an_object_without_depth():
    calendar_object = FakeObject("k-1")
    calendar_object.methods = lambda: frozenset({"REPORT"})
    calendar_object.resources_matching = lambda query: [calendar_object]
    query = CalendarQueryRequest(
        propfind=PropfindRequest(kind=PropfindKind.PROP, props=(GETETAG,)), calendar_filter=CalendarFilter()
    )
    _, [multistatus] = _process(calendar_object, query)
    assert [response.href.path for response in multistatus.responses] == [f"{CALENDAR}k-1.ics"]


def test_query_without_depth_targets_the_calendar_alone():
    calendar = FakeCalendar()
    query = CalendarQueryRequest(
        propfind=PropfindRequest(kind=PropfindKind.PROP, props=(GETETAG,)), calendar_filter=CalendarFilter()
    )
    for headers in (None, {"depth": "0"}):
        _, [multistatus] = _process(calendar, query, headers=headers)
        assert multistatus.responses == ()
    assert not calendar.queries


@pytest.mark.parametrize("depth", ["2", "foo"])
def test_query_depth_refused(depth):
    query = CalendarQueryRequest(
        propfind=PropfindRequest(kind=PropfindKind.PROP, props=(GETETAG,)), calendar_filter=CalendarFilter()
    )
    with pytest.raises(RequestException) as ex:
        _process(FakeCalendar(), query, headers={"depth": depth})
    assert ex.value.error is err.ERROR_DAV_DEPTH_INVALID


def test_query_depth_infinity():
    calendar = FakeCalendar()
    query = CalendarQueryRequest(
        propfind=PropfindRequest(kind=PropfindKind.PROP, props=(GETETAG,)), calendar_filter=CalendarFilter()
    )
    _process(calendar, query, headers={"depth": "Infinity"})
    assert calendar.queries == [query]


FREE_BUSY = FreeBusyQueryRequest(
    start=datetime(2026, 11, 1, tzinfo=timezone.utc), end=datetime(2026, 11, 2, tzinfo=timezone.utc)
)


@pytest.mark.parametrize("headers, objects", [(None, False), ({"depth": "0"}, False), ({"depth": "1"}, True)])
def test_free_busy_query(headers, objects):
    calendar = FakeFreeBusyCalendar()
    response, multistatuses = _process(calendar, FREE_BUSY, headers=headers)
    assert response.status == HTTPStatus.OK
    assert response.headers == {"Content-Type": "text/calendar; charset=utf-8"}
    assert response.body == b"BEGIN:VCALENDAR"
    assert calendar.free_busy == [(FREE_BUSY.start, FREE_BUSY.end, objects)]
    assert not multistatuses


def test_free_busy_query_on_an_object():
    calendar_object = FakeObject("k-1")
    calendar_object.methods = lambda: frozenset({"REPORT"})
    with pytest.raises(RequestException) as ex:
        _process(calendar_object, FREE_BUSY, headers={"depth": "1"})
    assert ex.value.error is err.ERROR_DAV_REPORT_NOT_SUPPORTED


def test_free_busy_query_depth_refused():
    with pytest.raises(RequestException) as ex:
        _process(FakeFreeBusyCalendar(), FREE_BUSY, headers={"depth": "2"})
    assert ex.value.error is err.ERROR_DAV_DEPTH_INVALID


# ========== Tests for expand-property ==========

ACCOUNT = DavAccount(user=User("alice@example.org", "secret"), alias=None, root="/dav/")
HOME_SET = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="calendar-home-set")
DISPLAYNAME = DavName(namespace="DAV:", name="displayname")
PRINCIPAL_URL = DavName(namespace="DAV:", name="principal-URL")


class FakeCollection(DavResource):
    def __init__(self, path, properties):
        super().__init__(path=path, account=ACCOUNT)
        self._properties = properties

    def _own_properties(self):
        return dict(self._properties)

    def _resource_types(self):
        return ()


def _expand(report, headers=None, paths=None):
    handler = DavReportHandler(authenticator=None)
    handler._deserializer = FakeDeserializer(report)
    handler._serializer = FakeMultistatusSerializer()
    hrefs = ("/dav/alice@example.org/Calendar/", "/dav/alice@example.org/unknown/", "/elsewhere/")
    resources = {
        "alice@example.org/": FakeCollection(
            "/dav/alice@example.org/",
            {
                DISPLAYNAME: DavText(value="Alice"),
                HOME_SET: DavHrefs(tuple(DavHref(path=href) for href in hrefs)),
                PRINCIPAL_URL: DavHrefs((DavHref(path="/dav/alice@example.org/"),)),
            },
        ),
        "alice@example.org/Calendar/": FakeCollection(
            "/dav/alice@example.org/Calendar/", {DISPLAYNAME: DavText(value="Calendar")}
        ),
    }

    def resolve(path, context):
        if paths is not None:
            paths.append(path)
        if path not in resources:
            raise RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND)
        return resources[path]

    with patch("app.dav.handler.DavReportHandler.DavResourceResolver.resolve", side_effect=resolve):
        response = handler.process(
            DavRequest(method="REPORT", path="alice@example.org/", headers=headers or {}),
            SimpleNamespace(account=ACCOUNT),
        )
    return response, handler._serializer.multistatuses


def test_expand_property():
    report = ExpandPropertyRequest(
        properties=(
            ExpandProperty(name=HOME_SET, properties=(ExpandProperty(name=DISPLAYNAME),)),
            ExpandProperty(name=DISPLAYNAME),
            ExpandProperty(name=DavName(namespace="DAV:", name="owner")),
        )
    )
    response, [multistatus] = _expand(report)
    assert response.status == HTTPStatus.MULTI_STATUS
    home = DavPropResponse(
        href=DavHref(path="/dav/alice@example.org/Calendar/"), found={DISPLAYNAME: DavText(value="Calendar")}
    )
    unknown = DavPropResponse(href=DavHref(path="/dav/alice@example.org/unknown/"), status=HTTPStatus.NOT_FOUND)
    elsewhere = DavPropResponse(href=DavHref(path="/elsewhere/"), status=HTTPStatus.NOT_FOUND)
    assert multistatus.responses == (
        DavPropResponse(
            href=DavHref(path="/dav/alice@example.org/"),
            found={
                HOME_SET: DavExpandedHrefs(responses=(home, unknown, elsewhere)),
                DISPLAYNAME: DavText(value="Alice"),
            },
            missing=(DavName(namespace="DAV:", name="owner"),),
        ),
    )


def test_expand_property_hrefs_kept():
    _, [multistatus] = _expand(ExpandPropertyRequest(properties=(ExpandProperty(name=HOME_SET),)))
    assert isinstance(multistatus.responses[0].found[HOME_SET], DavHrefs)


def test_expand_property_resolves_each_href_once():
    home_set = ExpandProperty(name=HOME_SET, properties=(ExpandProperty(name=DISPLAYNAME),))
    paths = []
    _expand(
        ExpandPropertyRequest(properties=(home_set, ExpandProperty(name=PRINCIPAL_URL, properties=(home_set,)))),
        paths=paths,
    )
    assert paths == ["alice@example.org/", "alice@example.org/Calendar/", "alice@example.org/unknown/"]


def test_expand_property_depth_refused():
    with pytest.raises(RequestException) as ex:
        _expand(ExpandPropertyRequest(properties=()), headers={"depth": "1"})
    assert ex.value.error is err.ERROR_DAV_DEPTH_INVALID


def test_report_not_served_on_the_resource():
    with pytest.raises(RequestException) as ex:
        _expand(_multiget(f"{CALENDAR}k-1.ics"))
    assert ex.value.error is err.ERROR_DAV_REPORT_NOT_SUPPORTED


# ========== Tests for addressbook-multiget ==========

ADDRESSBOOK = "/dav/alice@example.org/Contacts/personal/"
ADDRESS_DATA = DavName(namespace="urn:ietf:params:xml:ns:carddav", name="address-data")


class FakeAddressObject(DavAddressObjectResource):
    def __init__(self, key):  # pylint: disable=super-init-not-called
        self.path = f"{ADDRESSBOOK}{key}.vcf"
        self.asked = []

    def address_data(self, address_data):
        self.asked.append(address_data)
        return f"BEGIN:VCARD\r\nVERSION:{address_data.version}\r\n"

    def prop_response(self, propfind, extra=None):
        return DavPropResponse(href=DavHref(path=self.path), found={GETETAG: DavText(value='"c1"'), **(extra or {})})


class FakeAddressBook(FakeCalendar):
    def __init__(self):
        super().__init__()
        self.path = ADDRESSBOOK
        self.members = [FakeAddressObject("u1")]

    def reports(self):
        return DAV_ADDRESSBOOK_REPORTS


def test_addressbook_multiget_answers_the_vcard_asked():
    book = FakeAddressBook()
    report = AddressBookMultigetRequest(
        propfind=PropfindRequest(kind=PropfindKind.PROP, props=(GETETAG, ADDRESS_DATA)),
        hrefs=(DavHref(path=f"{ADDRESSBOOK}u1.vcf"), DavHref(path=f"{ADDRESSBOOK}u2.vcf")),
        address_data=AddressDataRequest(version="4.0"),
    )
    _, [multistatus] = _process(book, report)
    assert multistatus.responses == (
        DavPropResponse(
            href=DavHref(path=f"{ADDRESSBOOK}u1.vcf"),
            found={GETETAG: DavText(value='"c1"'), ADDRESS_DATA: DavText(value="BEGIN:VCARD\r\nVERSION:4.0\r\n")},
        ),
        DavPropResponse(href=DavHref(path=f"{ADDRESSBOOK}u2.vcf"), status=HTTPStatus.NOT_FOUND),
    )


def test_calendar_report_refused_on_an_address_book():
    with pytest.raises(RequestException) as exc_info:
        _process(FakeAddressBook(), _multiget(f"{ADDRESSBOOK}u1.vcf"))
    assert exc_info.value.error == err.ERROR_DAV_REPORT_NOT_SUPPORTED


def test_addressbook_query_over_its_limit():
    """The objects past the limit are left out, the address book answered 507 (RFC 6352 section 8.6.1)."""
    book = FakeAddressBook()
    book.members = [FakeAddressObject("u1"), FakeAddressObject("u2")]
    book.resources_matching = lambda query: list(book.members)
    report = AddressBookQueryRequest(
        propfind=PropfindRequest(kind=PropfindKind.PROP, props=(GETETAG,)),
        addressbook_filter=AddressBookFilter(),
        limit=1,
    )
    _, [multistatus] = _process(book, report, headers={"depth": "1"})
    assert [(response.href.path, response.status) for response in multistatus.responses] == [
        (f"{ADDRESSBOOK}u1.vcf", None),
        (ADDRESSBOOK, HTTPStatus.INSUFFICIENT_STORAGE),
    ]
