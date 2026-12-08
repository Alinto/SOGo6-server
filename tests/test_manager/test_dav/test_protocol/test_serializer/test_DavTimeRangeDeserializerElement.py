"""Unit tests for DavTimeRangeDeserializerElement - the bounds of a time-range or expand element."""

from datetime import datetime, timezone
from xml.etree.ElementTree import fromstring

import pytest

from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange
from app.manager.dav.protocol.serializer.DavTimeRangeDeserializerElement import DavTimeRangeDeserializerElement
from app.utils import errors as err
from app.utils.exceptions import RequestException

NOVEMBER = datetime(2026, 11, 1, tzinfo=timezone.utc)
DECEMBER = datetime(2026, 12, 1, tzinfo=timezone.utc)


def _deserialize(attributes):
    return DavTimeRangeDeserializerElement().deserialize(
        fromstring(f'<C:time-range xmlns:C="urn:ietf:params:xml:ns:caldav" {attributes}/>')
    )


# ========== Tests for deserialize ==========


@pytest.mark.parametrize(
    "attributes, time_range",
    [
        ('start="20261101T000000Z" end="20261201T000000Z"', DavTimeRange(start=NOVEMBER, end=DECEMBER)),
        # A bound left out is open (RFC 4791 section 9.9)
        ('start="20261101T000000Z"', DavTimeRange(start=NOVEMBER)),
        ('end="20261201T000000Z"', DavTimeRange(end=DECEMBER)),
    ],
)
def test_deserialize(attributes, time_range):
    assert _deserialize(attributes) == time_range


@pytest.mark.parametrize(
    "attributes",
    [
        "",
        'start="2026-11-01T00:00:00Z"',
        'start="20261101T000000"',
        'start="20261201T000000Z" end="20261101T000000Z"',
        'start="20261101T000000Z" end="20261101T000000Z"',
    ],
)
def test_invalid(attributes):
    with pytest.raises(RequestException) as ex:
        _deserialize(attributes)
    assert ex.value.error is err.ERROR_DAV_XML_INVALID
