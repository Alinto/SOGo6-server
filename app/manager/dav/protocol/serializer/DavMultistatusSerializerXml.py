from __future__ import annotations
from typing import TYPE_CHECKING

import re
from http import HTTPStatus
from xml.etree.ElementTree import Element, SubElement, tostring

from app.manager.dav.protocol.DavHref import DavHref
from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_COMP,
    CALDAV_OPAQUE,
    CALDAV_TRANSPARENT,
    DAV_ABSTRACT,
    DAV_DESCRIPTION,
    DAV_DESCRIPTION_LANGUAGE,
    DAV_HREF,
    DAV_MULTISTATUS,
    DAV_PRIVILEGE,
    DAV_PROP,
    DAV_PROPSTAT,
    DAV_REPORT,
    DAV_RESPONSE,
    DAV_STATUS,
    DAV_SUPPORTED_PRIVILEGE,
    DAV_SUPPORTED_REPORT,
    XML_LANG,
)
from app.manager.dav.protocol.model.DavComponentSet import DavComponentSet
from app.manager.dav.protocol.model.DavExpandedHrefs import DavExpandedHrefs
from app.manager.dav.protocol.model.DavHrefs import DavHrefs
from app.manager.dav.protocol.model.DavMultistatus import DavMultistatus
from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.manager.dav.protocol.model.DavReportSet import DavReportSet
from app.manager.dav.protocol.model.DavResourceType import DavResourceType
from app.manager.dav.protocol.model.DavScheduleTransp import DavScheduleTransp
from app.manager.dav.protocol.model.DavSupportedPrivilegeSet import DavSupportedPrivilegeSet
from app.utils.serializer.Serializer import Serializer

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavPropResponse import DavPropResponse, DavPropValue
    from app.manager.dav.protocol.model.DavSupportedPrivilege import DavSupportedPrivilege


class DavMultistatusSerializerXml(Serializer[DavMultistatus, bytes]):
    """Write a multistatus body (RFC 4918 section 13): for each resource, the properties found in a 200
    propstat, the missing ones in a 404 propstat and the ones a PROPPATCH did not write in a propstat per status,
    or the status of the resource as a whole."""

    # Characters outside the Char production of XML 1.0 (section 2.2), which ElementTree writes as is
    _FORBIDDEN_CHARS: re.Pattern[str] = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")

    def serialize(self, data: DavMultistatus) -> bytes:
        """Write the multistatus in UTF-8, with its XML declaration."""
        multistatus: Element = Element(DAV_MULTISTATUS)
        for response in data.responses:
            DavMultistatusSerializerXml._append_response(parent=multistatus, response=response)
        return tostring(multistatus, encoding="utf-8", xml_declaration=True)

    @staticmethod
    def _append_response(parent: Element, response: DavPropResponse) -> None:
        """Append the response of one resource, with a propstat per status, or its own status: to the multistatus,
        or to a property whose hrefs an expand-property report expands."""
        node: Element = SubElement(parent, DAV_RESPONSE)
        SubElement(node, DAV_HREF).text = DavHref.encode(response.href)
        if response.status is not None:
            SubElement(node, DAV_STATUS).text = DavMultistatusSerializerXml._status_line(response.status)
            return
        # A response needs a propstat: a resource without any property gets an empty one
        if response.found or not (response.missing or response.failed):
            found: list[Element] = [
                DavMultistatusSerializerXml._write_prop(name=name, value=value)
                for name, value in response.found.items()
            ]
            DavMultistatusSerializerXml._append_propstat(node=node, props=found, status=HTTPStatus.OK)
        if response.missing:
            missing: list[Element] = [Element(name) for name in response.missing]
            DavMultistatusSerializerXml._append_propstat(node=node, props=missing, status=HTTPStatus.NOT_FOUND)
        failed: dict[HTTPStatus, list[Element]] = {}
        for name, status in response.failed.items():
            failed.setdefault(status, []).append(Element(name))
        for status, props in failed.items():
            DavMultistatusSerializerXml._append_propstat(node=node, props=props, status=status)

    @staticmethod
    def _write_prop(name: str, value: DavPropValue) -> Element:  # pylint: disable=too-many-branches
        """Write a property element holding its value."""
        prop: Element = Element(name)
        if isinstance(value, DavHrefs):
            for href in value.hrefs:
                SubElement(prop, DAV_HREF).text = DavHref.encode(href)
        elif isinstance(value, DavExpandedHrefs):
            for response in value.responses:
                DavMultistatusSerializerXml._append_response(parent=prop, response=response)
        elif isinstance(value, DavResourceType):
            for resource_type in value.types:
                SubElement(prop, resource_type)
        elif isinstance(value, DavComponentSet):
            for component in value.components:
                SubElement(prop, CALDAV_COMP, attrib={"name": component})
        elif isinstance(value, DavPrivilegeSet):
            for privilege in value.privileges:
                SubElement(SubElement(prop, DAV_PRIVILEGE), privilege)
        elif isinstance(value, DavSupportedPrivilegeSet):
            for supported in value.privileges:
                DavMultistatusSerializerXml._append_supported_privilege(parent=prop, supported=supported)
        elif isinstance(value, DavReportSet):
            prop.extend(DavMultistatusSerializerXml._write_supported_report(report) for report in value.reports)
        elif isinstance(value, DavScheduleTransp):
            SubElement(prop, CALDAV_OPAQUE if value.opaque else CALDAV_TRANSPARENT)
        else:
            prop.text = DavMultistatusSerializerXml._FORBIDDEN_CHARS.sub("", value)
        return prop

    @staticmethod
    def _append_supported_privilege(parent: Element, supported: DavSupportedPrivilege) -> None:
        """Append a supported privilege, then the privileges it aggregates as its children."""
        node: Element = SubElement(parent, DAV_SUPPORTED_PRIVILEGE)
        SubElement(SubElement(node, DAV_PRIVILEGE), supported.privilege)
        if supported.abstract:
            SubElement(node, DAV_ABSTRACT)
        SubElement(node, DAV_DESCRIPTION, attrib={XML_LANG: DAV_DESCRIPTION_LANGUAGE}).text = supported.description
        for contained in supported.contained:
            DavMultistatusSerializerXml._append_supported_privilege(parent=node, supported=contained)

    @staticmethod
    def _write_supported_report(report: str) -> Element:
        """Write a supported report: its name in a report element."""
        supported: Element = Element(DAV_SUPPORTED_REPORT)
        SubElement(SubElement(supported, DAV_REPORT), report)
        return supported

    @staticmethod
    def _append_propstat(node: Element, props: list[Element], status: HTTPStatus) -> None:
        """Append to a response a propstat holding the properties and their status."""
        propstat: Element = SubElement(node, DAV_PROPSTAT)
        SubElement(propstat, DAV_PROP).extend(props)
        SubElement(propstat, DAV_STATUS).text = DavMultistatusSerializerXml._status_line(status)

    @staticmethod
    def _status_line(status: HTTPStatus) -> str:
        """Return the status line of a status element (RFC 4918 section 14.28)."""
        return f"HTTP/1.1 {status.value} {status.phrase}"
