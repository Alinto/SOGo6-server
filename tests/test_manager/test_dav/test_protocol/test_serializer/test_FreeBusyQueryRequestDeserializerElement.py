"""Unit tests for FreeBusyQueryRequestDeserializerElement."""

from datetime import datetime, timezone
from xml.etree.ElementTree import fromstring

import pytest

from app.manager.dav.protocol.serializer.FreeBusyQueryRequestDeserializerElement import (
    FreeBusyQueryRequestDeserializerElement,
)
from app.utils import errors as err
from app.utils.exceptions import RequestException


def _deserialize(ranges):
    body = '<C:free-busy-query xmlns:C="urn:ietf:params:xml:ns:caldav">' + ranges + "</C:free-busy-query>"
    return FreeBusyQueryRequestDeserializerElement().deserialize(fromstring(body))


# ========== Tests for deserialize ==========


def test_time_range():
    report = _deserialize('<C:time-range start="20261101T000000Z" end="20261102T120000Z"/>')
    assert report.start == datetime(2026, 11, 1, tzinfo=timezone.utc)
    assert report.end == datetime(2026, 11, 2, 12, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "ranges",
    [
        "",
        '<C:time-range start="20261101T000000Z" end="20261102T000000Z"/>' * 2,
        "<C:time-range/>",
        '<C:time-range start="2026-11-01T00:00:00Z" end="20261102T000000Z"/>',
        '<C:time-range start="20261102T000000Z" end="20261102T000000Z"/>',
    ],
)
def test_time_range_invalid(ranges):
    with pytest.raises(RequestException) as ex:
        _deserialize(ranges)
    assert ex.value.error is err.ERROR_DAV_XML_INVALID


def test_time_range_open():
    assert _deserialize('<C:time-range start="20261101T000000Z"/>').end is None
    assert _deserialize('<C:time-range end="20261102T000000Z"/>').start is None
