"""Unit tests for CalendarMultigetRequestDeserializerElement."""

from datetime import datetime, timezone
from xml.etree.ElementTree import fromstring

import pytest

from app.manager.dav.protocol.model.CalendarMultigetRequest import CalendarMultigetRequest
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange
from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest
from app.manager.dav.protocol.model.enums.PropfindKind import PropfindKind
from app.manager.dav.protocol.serializer.CalendarMultigetRequestDeserializerElement import (
    CalendarMultigetRequestDeserializerElement,
)
from app.utils import errors as err
from app.utils.exceptions import RequestException

CALENDAR_DATA = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="calendar-data")


def _deserialize(body):
    return CalendarMultigetRequestDeserializerElement().deserialize(fromstring(body))


# ========== Tests for deserialize ==========


def test_props_and_hrefs():
    body = (
        b'<C:calendar-multiget xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">'
        b"<D:prop><D:getetag/><C:calendar-data><C:comp name='VCALENDAR'/></C:calendar-data></D:prop>"
        b"<D:href>/dav/alice%40example.org/Calendar/personal/k-1.ics</D:href>"
        b"<D:href>https://dav.example.org/SOGo/dav/alice@example.org/Calendar/personal/k%202.ics</D:href>"
        b"</C:calendar-multiget>"
    )
    assert _deserialize(body) == CalendarMultigetRequest(
        propfind=PropfindRequest(
            kind=PropfindKind.PROP, props=(DavName(namespace="DAV:", name="getetag"), CALENDAR_DATA)
        ),
        hrefs=(
            DavHref(path="/dav/alice@example.org/Calendar/personal/k-1.ics"),
            DavHref(path="/SOGo/dav/alice@example.org/Calendar/personal/k 2.ics"),
        ),
    )


def test_without_prop_as_allprop():
    body = b'<C:calendar-multiget xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"><D:href>/a.ics</D:href>'
    body += b"</C:calendar-multiget>"
    assert _deserialize(body).propfind == PropfindRequest(kind=PropfindKind.ALLPROP)


def test_propname():
    body = b'<C:calendar-multiget xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"><D:propname/>'
    body += b"<D:href>/a.ics</D:href></C:calendar-multiget>"
    assert _deserialize(body).propfind == PropfindRequest(kind=PropfindKind.PROPNAME)


@pytest.mark.parametrize(
    "body",
    [
        b'<C:calendar-multiget xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"><D:prop/></C:calendar-multiget>',
        b'<C:calendar-multiget xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"><D:href>http://[x/</D:href>'
        b"</C:calendar-multiget>",
    ],
)
def test_invalid_body(body):
    with pytest.raises(RequestException) as ex:
        _deserialize(body)
    assert ex.value.error is err.ERROR_DAV_XML_INVALID


def _with_expand(attributes):
    return (
        b'<C:calendar-multiget xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">'
        b"<D:prop><C:calendar-data><C:expand " + attributes + b"/></C:calendar-data></D:prop>"
        b"<D:href>/a.ics</D:href></C:calendar-multiget>"
    )


def test_expand_time_range():
    expand = _deserialize(_with_expand(b'start="20261101T000000Z" end="20261201T000000Z"')).expand
    assert expand == DavTimeRange(
        start=datetime(2026, 11, 1, tzinfo=timezone.utc), end=datetime(2026, 12, 1, tzinfo=timezone.utc)
    )


@pytest.mark.parametrize(
    "attributes",
    [
        b'start="20261101T000000Z"',
        b'end="20261101T000000Z"',
        b'start="20261201T000000Z" end="20261101T000000Z"',
        b'start="soon" end="later"',
        b'start="00010101T000000+0100" end="20261101T000000Z"',
    ],
)
def test_expand_invalid(attributes):
    with pytest.raises(RequestException) as ex:
        _deserialize(_with_expand(attributes))
    assert ex.value.error is err.ERROR_DAV_XML_INVALID
