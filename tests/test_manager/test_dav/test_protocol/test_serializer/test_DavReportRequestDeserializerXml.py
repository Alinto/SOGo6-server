"""Unit tests for DavReportRequestDeserializerXml."""

import pytest

from app.manager.dav.protocol.model.AddressBookMultigetRequest import AddressBookMultigetRequest
from app.manager.dav.protocol.model.AddressBookQueryRequest import AddressBookQueryRequest
from app.manager.dav.protocol.model.CalendarMultigetRequest import CalendarMultigetRequest
from app.manager.dav.protocol.model.CalendarQueryRequest import CalendarQueryRequest
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.ExpandPropertyRequest import ExpandPropertyRequest
from app.manager.dav.protocol.model.FreeBusyQueryRequest import FreeBusyQueryRequest
from app.manager.dav.protocol.serializer.DavReportRequestDeserializerXml import DavReportRequestDeserializerXml
from app.utils import errors as err
from app.utils.exceptions import RequestException

XMLNS = b'xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"'


def _deserialize(body):
    return DavReportRequestDeserializerXml().deserialize(body)


# ========== Tests for deserialize ==========


def test_calendar_multiget():
    body = b"<C:calendar-multiget " + XMLNS + b"><D:href>/a.ics</D:href></C:calendar-multiget>"
    report = _deserialize(body)
    assert isinstance(report, CalendarMultigetRequest)
    assert report.hrefs == (DavHref(path="/a.ics"),)


def test_calendar_query():
    body = b'<C:filter><C:comp-filter name="VCALENDAR"/></C:filter>'
    assert isinstance(
        _deserialize(b"<C:calendar-query " + XMLNS + b">" + body + b"</C:calendar-query>"), CalendarQueryRequest
    )


def test_free_busy_query():
    body = b'<C:time-range start="20261101T000000Z" end="20261102T000000Z"/>'
    assert isinstance(
        _deserialize(b"<C:free-busy-query " + XMLNS + b">" + body + b"</C:free-busy-query>"), FreeBusyQueryRequest
    )


def test_expand_property():
    body = b'<D:property name="current-user-principal"/>'
    assert isinstance(
        _deserialize(b"<D:expand-property " + XMLNS + b">" + body + b"</D:expand-property>"), ExpandPropertyRequest
    )


@pytest.mark.parametrize("name", [b"D:sync-collection", b"D:free-busy-query", b"C:expand-property"])
def test_other_report_not_supported(name):
    with pytest.raises(RequestException) as ex:
        _deserialize(b"<" + name + b" " + XMLNS + b"/>")
    assert ex.value.error is err.ERROR_DAV_REPORT_NOT_SUPPORTED


@pytest.mark.parametrize(
    "body", [b"", b"<not xml", b'<!DOCTYPE x [<!ENTITY a "a">]><C:calendar-query ' + XMLNS + b"/>"]
)
def test_invalid_body(body):
    with pytest.raises(RequestException) as ex:
        _deserialize(body)
    assert ex.value.error is err.ERROR_DAV_XML_INVALID


@pytest.mark.parametrize("body, report_type", [
    (b'<C:addressbook-multiget xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:carddav"><D:prop><D:getetag/></D:prop>'
     b"<D:href>/a.vcf</D:href></C:addressbook-multiget>", AddressBookMultigetRequest),
    (b'<C:addressbook-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:carddav"><D:prop><D:getetag/></D:prop>'
     b"<C:filter/></C:addressbook-query>", AddressBookQueryRequest),
])
def test_reports_of_carddav(body, report_type):
    assert isinstance(DavReportRequestDeserializerXml().deserialize(body), report_type)
