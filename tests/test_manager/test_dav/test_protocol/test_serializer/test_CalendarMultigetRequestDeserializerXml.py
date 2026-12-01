"""Unit tests for CalendarMultigetRequestDeserializerXml."""

from datetime import datetime, timezone

import pytest

from app.manager.dav.protocol.model.CalendarMultigetRequest import CalendarMultigetRequest
from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange
from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest
from app.manager.dav.protocol.model.enums.PropfindKind import PropfindKind
from app.manager.dav.protocol.serializer.CalendarMultigetRequestDeserializerXml import (
    CalendarMultigetRequestDeserializerXml,
)
from app.utils import errors as err
from app.utils.exceptions import RequestException

CALENDAR_DATA = "{urn:ietf:params:xml:ns:caldav}calendar-data"


def _deserialize(body):
    return CalendarMultigetRequestDeserializerXml().deserialize(body)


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
        propfind=PropfindRequest(kind=PropfindKind.PROP, props=("{DAV:}getetag", CALENDAR_DATA)),
        hrefs=(
            "/dav/alice@example.org/Calendar/personal/k-1.ics",
            "/SOGo/dav/alice@example.org/Calendar/personal/k 2.ics",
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


def test_other_report_not_supported():
    body = b'<D:sync-collection xmlns:D="DAV:"><D:sync-token/></D:sync-collection>'
    with pytest.raises(RequestException) as ex:
        _deserialize(body)
    assert ex.value.error is err.ERROR_DAV_REPORT_NOT_SUPPORTED


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"<not xml",
        b'<C:calendar-multiget xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"><D:prop/></C:calendar-multiget>',
        b'<!DOCTYPE x [<!ENTITY a "a">]><C:calendar-multiget xmlns:C="urn:ietf:params:xml:ns:caldav"/>',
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
