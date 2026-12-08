"""Unit tests for CalendarDataRequestDeserializerElement - the calendar-data asked by a report."""

from datetime import datetime, timezone
from xml.etree.ElementTree import fromstring

import pytest

from app.manager.dav.protocol.model.CalendarDataRequest import CalendarDataRequest
from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange
from app.manager.dav.protocol.serializer.CalendarDataRequestDeserializerElement import (
    CalendarDataRequestDeserializerElement,
)
from app.utils import errors as err
from app.utils.exceptions import RequestException

_deserializer = CalendarDataRequestDeserializerElement()


def _deserialize(children):
    return _deserializer.deserialize(
        fromstring(
            '<C:calendar-multiget xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">'
            f"{children}</C:calendar-multiget>"
        )
    )


def _prop_expand(start, end):
    return f'<D:prop><C:calendar-data><C:expand start="{start}" end="{end}"/></C:calendar-data></D:prop>'


# ========== Tests for deserialize ==========


@pytest.mark.parametrize(
    "children",
    [
        "",
        "<D:prop><D:getetag/></D:prop>",
        "<D:prop><C:calendar-data/></D:prop>",
        # The expand of a prop after the first one is not read
        "<D:prop><D:getetag/></D:prop>" + _prop_expand("20261101T000000Z", "20261201T000000Z"),
    ],
)
def test_without_expand(children):
    assert _deserialize(children) == CalendarDataRequest()


def test_expand_of_the_first_prop():
    calendar_data = _deserialize(
        _prop_expand("20261101T000000Z", "20261201T000000Z") + _prop_expand("20260101T000000Z", "20260201T000000Z")
    )
    assert calendar_data == CalendarDataRequest(
        expand=DavTimeRange(
            start=datetime(2026, 11, 1, tzinfo=timezone.utc), end=datetime(2026, 12, 1, tzinfo=timezone.utc)
        )
    )


def test_expand_not_ical_form():
    # The bounds of an expand are dates with UTC time in the iCalendar form, as 20261101T000000Z (RFC 4791 section
    # 9.6.5): the extended ISO form is refused
    with pytest.raises(RequestException) as ex:
        _deserialize(_prop_expand("2026-11-01T00:00:00Z", "2026-12-01T00:00:00Z"))
    assert ex.value.error is err.ERROR_DAV_XML_INVALID
