"""Unit tests for CalendarFilterDeserializerElement."""

import logging
from datetime import datetime, timezone
from xml.etree.ElementTree import fromstring

import pytest

from app.manager.dav.protocol.DavFilterException import DavFilterException
from app.manager.dav.protocol.model.CalendarFilter import CalendarFilter
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavRefusedFilter import DavRefusedFilter
from app.manager.dav.protocol.model.enums.DavComponent import DavComponent
from app.manager.dav.protocol.serializer.CalendarFilterDeserializerElement import CalendarFilterDeserializerElement
from app.utils import errors as err
from app.utils.exceptions import RequestException

EVENTS = '<C:comp-filter name="VEVENT"/>'
START = datetime(2026, 11, 1, tzinfo=timezone.utc)
END = datetime(2026, 12, 1, tzinfo=timezone.utc)


def _deserialize(content):
    namespaces = 'xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:X="urn:x"'
    return CalendarFilterDeserializerElement().deserialize(fromstring(f"<C:filter {namespaces}>{content}</C:filter>"))


def _calendar(conditions):
    return f'<C:comp-filter name="VCALENDAR">{conditions}</C:comp-filter>'


def _events(conditions):
    return _calendar(f'<C:comp-filter name="VEVENT">{conditions}</C:comp-filter>')


# ========== Tests for deserialize ==========


@pytest.mark.parametrize(
    "conditions, component",
    [(EVENTS, DavComponent.VEVENT), ('<C:comp-filter name="VTODO"></C:comp-filter>', DavComponent.VTODO), ("", None)],
)
def test_component(conditions, component):
    assert _deserialize(_calendar(conditions)) == CalendarFilter(component=component)


@pytest.mark.parametrize(
    "bounds, start, end",
    [
        ('start="20261101T000000Z" end="20261201T000000Z"', START, END),
        ('start="20261101T000000Z"', START, None),
        ('end="20261201T000000Z"', None, END),
    ],
)
def test_time_range(bounds, start, end):
    content = _events(f"<C:time-range {bounds}/>")
    assert _deserialize(content) == CalendarFilter(component=DavComponent.VEVENT, start=start, end=end)


def test_elements_out_of_caldav_ignored():
    unknown = '<X:color><C:comp-filter name="VTODO"/></X:color><plain/>'
    events = f'<C:comp-filter name="VEVENT">{unknown}<C:time-range start="20261101T000000Z"/></C:comp-filter>'
    content = f"{unknown}{_calendar(unknown + events + unknown)}"
    assert _deserialize(content) == CalendarFilter(component=DavComponent.VEVENT, start=START)


@pytest.mark.parametrize(
    "content",
    [
        "",
        EVENTS,
        _calendar("") * 2,
        '<C:prop-filter name="VCALENDAR"/>',
        _calendar("<C:comp-filter/>"),
        _events("<C:prop-filter/>"),
        _events('<C:comp-filter name="VTODO"/>'),
        _calendar('<C:comp-filter name="VTODO"><C:comp-filter name="VEVENT"/></C:comp-filter>'),
        _events('<C:time-range start="20261101T000000Z"/><C:comp-filter name="VEVENT"/>'),
        _calendar('<C:time-range start="20261101T000000Z"/>'),
        _events('<C:time-range start="20261101T000000Z"/>' * 2),
        _events("<C:time-range/>"),
        _events('<C:time-range start="" end="20261201T000000Z"/>'),
        _events('<C:time-range start="soon"/>'),
        _events('<C:time-range start="20261101"/>'),
        _events('<C:time-range start="20261101T000000"/>'),
        _events('<C:time-range end="20261101T000000+0100"/>'),
        _events('<C:time-range start="20261201T000000Z" end="20261101T000000Z"/>'),
        _events('<C:time-range start="20261101T000000Z" end="20261101T000000Z"/>'),
    ],
)
def test_invalid(content):
    with pytest.raises(RequestException) as ex:
        _deserialize(content)
    assert ex.value.error is err.ERROR_DAV_FILTER_INVALID


@pytest.mark.parametrize(
    "content, element, name",
    [
        (_calendar('<C:comp-filter name="VJOURNAL"/>'), "comp-filter", "VJOURNAL"),
        (_calendar(EVENTS + '<C:comp-filter name="VTODO"/>'), "comp-filter", "VTODO"),
        (_calendar('<C:prop-filter name="METHOD"/>'), "prop-filter", "METHOD"),
        (_calendar("<C:is-not-defined/>"), "comp-filter", "VCALENDAR"),
        (_events('<C:comp-filter name="VALARM"/>'), "comp-filter", "VALARM"),
        (_events('<C:prop-filter name="UID"><C:text-match>x</C:text-match></C:prop-filter>'), "prop-filter", "UID"),
        (_events('<C:time-range end="20261201T000000Z"/><C:prop-filter name="UID"/>'), "prop-filter", "UID"),
        (_events('<C:prop-filter name="VTODO"/>'), "prop-filter", "VTODO"),
        (_events("<C:is-not-defined/>"), "comp-filter", "VEVENT"),
        (_events("<C:later/>"), "comp-filter", "VEVENT"),
    ],
)
def test_not_supported(content, element, name):
    with pytest.raises(DavFilterException) as ex:
        _deserialize(content)
    assert ex.value.error is err.ERROR_DAV_FILTER_NOT_SUPPORTED
    assert ex.value.refused == DavRefusedFilter(
        element=DavName(namespace="urn:ietf:params:xml:ns:caldav", name=element), name=name
    )


def test_not_supported_logged(caplog):
    content = _events(f'<C:prop-filter name="U&#10;ID{"x" * 5000}"><C:text-match>secret</C:text-match></C:prop-filter>')
    with caplog.at_level(logging.WARNING), pytest.raises(DavFilterException):
        _deserialize(content)
    assert "'U\\nIDxxx" in caplog.text
    assert "secret" not in caplog.text
    assert len(caplog.text) < 500


def test_unknown_element_logged(caplog):
    with caplog.at_level(logging.WARNING), pytest.raises(DavFilterException):
        _deserialize(_events(f"<C:later{'x' * 5000}/>"))
    assert "laterxxx" in caplog.text
    assert len(caplog.text) < 500
