"""Unit tests for DavReportSetSerializerElement - one supported-report element per report."""

from xml.etree.ElementTree import tostring

from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavReportSet import DavReportSet
from app.manager.dav.protocol.serializer.DavReportSetSerializerElement import DavReportSetSerializerElement

# ========== Tests for serialize ==========


def test_one_supported_report_per_report():
    elements = DavReportSetSerializerElement().serialize(
        DavReportSet(reports=(DavName(namespace="DAV:", name="sync-collection"),))
    )
    assert [tostring(element) for element in elements] == [
        b'<D:supported-report xmlns:D="DAV:"><D:report><D:sync-collection /></D:report></D:supported-report>'
    ]
