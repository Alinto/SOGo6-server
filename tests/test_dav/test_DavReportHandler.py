"""Unit tests for DavReportHandler - the resolver is patched, the body is given parsed."""

from datetime import datetime, timezone
from http import HTTPStatus
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.auth.User import User
from app.dav.DavConst import DAV_CALENDAR_REPORTS
from app.dav.handler.DavReportHandler import DavReportHandler
from app.dav.model.DavAccount import DavAccount
from app.dav.model.DavRequest import DavRequest
from app.dav.resource.DavCalendarObjectResource import DavCalendarObjectResource
from app.dav.resource.DavCalendarResource import DavCalendarResource
from app.dav.resource.DavResource import DavResource
from app.manager.dav.protocol.model.CalendarFilter import CalendarFilter
from app.manager.dav.protocol.model.CalendarMultigetRequest import CalendarMultigetRequest
from app.manager.dav.protocol.model.CalendarQueryRequest import CalendarQueryRequest
from app.manager.dav.protocol.model.DavExpandedHrefs import DavExpandedHrefs
from app.manager.dav.protocol.model.DavHrefs import DavHrefs
from app.manager.dav.protocol.model.DavPropResponse import DavPropResponse
from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange
from app.manager.dav.protocol.model.ExpandProperty import ExpandProperty
from app.manager.dav.protocol.model.ExpandPropertyRequest import ExpandPropertyRequest
from app.manager.dav.protocol.model.FreeBusyQueryRequest import FreeBusyQueryRequest
from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest
from app.manager.dav.protocol.model.enums.PropfindKind import PropfindKind
from app.utils import errors as err
from app.utils.exceptions import RequestException

CALENDAR = "/dav/alice@example.org/Calendar/personal/"
GETETAG = "{DAV:}getetag"
CALENDAR_DATA = "{urn:ietf:params:xml:ns:caldav}calendar-data"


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
        return DavPropResponse(href=self.path, found={GETETAG: '"v1"', **(extra or {})})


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

    def resources_named(self, paths):
        # As DavCalendarResource: the objects only, never the calendar itself
        self.named.append(paths)
        return {member.path: member for member in self.members if member.path in paths}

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
    return CalendarMultigetRequest(propfind=PropfindRequest(kind=PropfindKind.PROP, props=props), hrefs=hrefs)


# ========== Tests for calendar-multiget ==========


def test_multiget_in_order():
    calendar = FakeCalendar()
    response, [multistatus] = _process(calendar, _multiget(f"{CALENDAR}k-2.ics", f"{CALENDAR}k-1.ics"))
    assert response.status == HTTPStatus.MULTI_STATUS
    assert response.headers == {"Content-Type": "application/xml; charset=utf-8"}
    assert multistatus.responses == (
        DavPropResponse(href=f"{CALENDAR}k-2.ics", found={GETETAG: '"v1"', CALENDAR_DATA: "BEGIN:VCALENDAR"}),
        DavPropResponse(href=f"{CALENDAR}k-1.ics", found={GETETAG: '"v1"', CALENDAR_DATA: "BEGIN:VCALENDAR"}),
    )
    assert calendar.named == [(f"{CALENDAR}k-2.ics", f"{CALENDAR}k-1.ics")]


def test_href_of_no_object_not_found():
    hrefs = (f"{CALENDAR}unknown.ics", "/dav/bob@example.org/x.ics", CALENDAR)
    _, [multistatus] = _process(FakeCalendar(), _multiget(*hrefs))
    assert multistatus.responses == tuple(DavPropResponse(href=href, status=HTTPStatus.NOT_FOUND) for href in hrefs)


def test_content_read_only_for_calendar_data():
    calendar = FakeCalendar()
    _, [multistatus] = _process(calendar, _multiget(f"{CALENDAR}k-1.ics", props=(GETETAG,)))
    assert multistatus.responses[0].found == {GETETAG: '"v1"'}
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
        hrefs=(f"{CALENDAR}k-1.ics",),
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
        calendar_filter=CalendarFilter(component="VEVENT"),
        expand=expand,
        timezone="BEGIN:VCALENDAR",
    )
    response, [multistatus] = _process(calendar, query, headers={"depth": "1"})
    assert response.status == HTTPStatus.MULTI_STATUS
    assert multistatus.responses == (
        DavPropResponse(href=f"{CALENDAR}k-2.ics", found={GETETAG: '"v1"', CALENDAR_DATA: "BEGIN:VCALENDAR"}),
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
    assert [response.href for response in multistatus.responses] == [f"{CALENDAR}k-1.ics"]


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
HOME_SET = "{urn:ietf:params:xml:ns:caldav}calendar-home-set"
DISPLAYNAME = "{DAV:}displayname"
PRINCIPAL_URL = "{DAV:}principal-URL"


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
            {DISPLAYNAME: "Alice", HOME_SET: DavHrefs(hrefs), PRINCIPAL_URL: DavHrefs(("/dav/alice@example.org/",))},
        ),
        "alice@example.org/Calendar/": FakeCollection("/dav/alice@example.org/Calendar/", {DISPLAYNAME: "Calendar"}),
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
            ExpandProperty(name="{DAV:}owner"),
        )
    )
    response, [multistatus] = _expand(report)
    assert response.status == HTTPStatus.MULTI_STATUS
    home = DavPropResponse(href="/dav/alice@example.org/Calendar/", found={DISPLAYNAME: "Calendar"})
    unknown = DavPropResponse(href="/dav/alice@example.org/unknown/", status=HTTPStatus.NOT_FOUND)
    elsewhere = DavPropResponse(href="/elsewhere/", status=HTTPStatus.NOT_FOUND)
    assert multistatus.responses == (
        DavPropResponse(
            href="/dav/alice@example.org/",
            found={HOME_SET: DavExpandedHrefs(responses=(home, unknown, elsewhere)), DISPLAYNAME: "Alice"},
            missing=("{DAV:}owner",),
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
