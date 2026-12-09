"""Unit tests for CalendarQueryRequestDeserializerElement."""

from datetime import datetime, timezone
from xml.etree.ElementTree import fromstring

import pytest

from app.manager.dav.protocol.model.CalendarFilter import CalendarFilter
from app.manager.dav.protocol.model.CalendarQueryRequest import CalendarQueryRequest
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavText import DavText
from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange
from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest
from app.manager.dav.protocol.model.enums.DavComponent import DavComponent
from app.manager.dav.protocol.model.enums.PropfindKind import PropfindKind
from app.manager.dav.protocol.serializer.CalendarQueryRequestDeserializerElement import (
    CalendarQueryRequestDeserializerElement,
)
from app.utils import errors as err
from app.utils.exceptions import RequestException

CALENDAR_DATA = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="calendar-data")
EVENTS = '<C:filter><C:comp-filter name="VCALENDAR"><C:comp-filter name="VEVENT"/></C:comp-filter></C:filter>'


def _deserialize(content):
    namespaces = 'xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"'
    body = f"<C:calendar-query {namespaces}>{content}</C:calendar-query>"
    return CalendarQueryRequestDeserializerElement().deserialize(fromstring(body))


def _expand(bounds):
    return f"<D:prop><C:calendar-data><C:expand {bounds}/></C:calendar-data></D:prop>"


# ========== Tests for deserialize ==========


def test_props_and_filter():
    content = f"<D:prop><D:getetag/><C:calendar-data/></D:prop>{EVENTS}"
    assert _deserialize(content) == CalendarQueryRequest(
        propfind=PropfindRequest(
            kind=PropfindKind.PROP, props=(DavName(namespace="DAV:", name="getetag"), CALENDAR_DATA)
        ),
        calendar_filter=CalendarFilter(component=DavComponent.VEVENT),
    )


def test_without_prop_as_allprop():
    assert _deserialize(EVENTS).propfind == PropfindRequest(kind=PropfindKind.ALLPROP)


def test_expand():
    expand = _deserialize(_expand('start="20261101T000000Z" end="20261201T000000Z"') + EVENTS).expand
    assert expand == DavTimeRange(
        start=datetime(2026, 11, 1, tzinfo=timezone.utc), end=datetime(2026, 12, 1, tzinfo=timezone.utc)
    )


@pytest.mark.parametrize(
    "timezone_element, text",
    [
        ("<C:timezone>BEGIN:VCALENDAR&#13;\nEND:VCALENDAR</C:timezone>", "BEGIN:VCALENDAR\r\nEND:VCALENDAR"),
        ("<C:timezone><![CDATA[BEGIN:VCALENDAR]]></C:timezone>", "BEGIN:VCALENDAR"),
        ("<C:timezone/>", ""),
    ],
)
def test_timezone_as_received(timezone_element, text):
    assert _deserialize(EVENTS + timezone_element).timezone == text


def test_expand_invalid():
    with pytest.raises(RequestException) as ex:
        _deserialize(_expand('start="20261101T000000Z"') + EVENTS)
    assert ex.value.error is err.ERROR_DAV_XML_INVALID


@pytest.mark.parametrize("filters", ["", EVENTS * 2, "<C:filter/>"])
def test_one_filter_required(filters):
    with pytest.raises(RequestException) as ex:
        _deserialize(filters)
    assert ex.value.error is err.ERROR_DAV_FILTER_INVALID
