from __future__ import annotations

from xml.etree.ElementTree import Element, SubElement

from app.manager.dav.protocol.DavProtocolConst import DAV_REPORT, DAV_SUPPORTED_REPORT
from app.manager.dav.protocol.model.DavReportSet import DavReportSet
from app.utils.serializer.Serializer import Serializer


class DavReportSetSerializerElement(Serializer[DavReportSet, list[Element]]):
    """Write the reports served on a resource as the elements of its supported-report-set property (RFC 3253 section
    3.1.5)."""

    def serialize(self, data: DavReportSet) -> list[Element]:
        """Return one supported-report element per report, holding its name in a report element."""
        elements: list[Element] = []
        for report in data.reports:
            element: Element = Element(DAV_SUPPORTED_REPORT.clark)
            SubElement(SubElement(element, DAV_REPORT), report.clark)
            elements.append(element)
        return elements
