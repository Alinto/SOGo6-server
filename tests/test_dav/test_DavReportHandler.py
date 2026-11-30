"""Unit tests for DavReportHandler - the resolver is patched, the body is given parsed."""

from datetime import datetime, timezone
from http import HTTPStatus
from unittest.mock import patch

from app.dav.handler.DavReportHandler import DavReportHandler
from app.dav.model.DavRequest import DavRequest
from app.dav.resource.DavCalendarObjectResource import DavCalendarObjectResource
from app.manager.dav.protocol.model.CalendarMultigetRequest import CalendarMultigetRequest
from app.manager.dav.protocol.model.DavPropResponse import DavPropResponse
from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange
from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest
from app.manager.dav.protocol.model.enums.PropfindKind import PropfindKind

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

    def methods(self):
        return self._methods

    def resources_named(self, paths):
        # As DavCalendarResource: the objects only, never the calendar itself
        self.named.append(paths)
        return {member.path: member for member in self.members if member.path in paths}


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


def _process(resource, multiget):
    handler = DavReportHandler(authenticator=None)
    handler._deserializer = FakeDeserializer(multiget)
    handler._serializer = FakeMultistatusSerializer()
    with patch("app.dav.handler.DavReportHandler.DavResourceResolver.resolve", return_value=resource):
        response = handler.process(DavRequest(method="REPORT", path="alice@example.org/Calendar/personal/"), None)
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
