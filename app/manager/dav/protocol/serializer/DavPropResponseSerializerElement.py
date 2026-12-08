from __future__ import annotations
from typing import TYPE_CHECKING

import re
from http import HTTPStatus
from xml.etree.ElementTree import Element, SubElement

from app.manager.dav.protocol.DavHref import DavHref
from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_COMP,
    CALDAV_OPAQUE,
    CALDAV_TRANSPARENT,
    DAV_ABSTRACT,
    DAV_DESCRIPTION,
    DAV_DESCRIPTION_LANGUAGE,
    DAV_HREF,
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
from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.manager.dav.protocol.model.DavPropResponse import DavPropResponse
from app.manager.dav.protocol.model.DavReportSet import DavReportSet
from app.manager.dav.protocol.model.DavResourceType import DavResourceType
from app.manager.dav.protocol.model.DavScheduleTransp import DavScheduleTransp
from app.manager.dav.protocol.model.DavSupportedPrivilegeSet import DavSupportedPrivilegeSet
from app.manager.dav.protocol.serializer.DavHrefsSerializerElement import DavHrefsSerializerElement
from app.manager.dav.protocol.serializer.DavPrivilegeSetSerializerElement import DavPrivilegeSetSerializerElement
from app.utils.serializer.Serializer import Serializer

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue
    from app.manager.dav.protocol.model.DavSupportedPrivilege import DavSupportedPrivilege


class DavPropResponseSerializerElement(Serializer[DavPropResponse, Element]):
    """Write the response of one resource (RFC 4918 section 14.24): the properties found in a 200 propstat, the
    missing ones in a 404 propstat and the ones a PROPPATCH did not write in a propstat per status, or the status of
    the resource as a whole. The hrefs an expand-property report expands are written as nested responses."""

    # Characters outside the Char production of XML 1.0 (section 2.2), which ElementTree writes as is
    _FORBIDDEN_CHARS: re.Pattern[str] = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")

    def __init__(self) -> None:
        self._hrefs_serializer: DavHrefsSerializerElement = DavHrefsSerializerElement()
        self._privilege_set_serializer: DavPrivilegeSetSerializerElement = DavPrivilegeSetSerializerElement()

    def serialize(self, data: DavPropResponse) -> Element:
        """Return the response element, with a propstat per status, or the status of the resource."""
        node: Element = Element(DAV_RESPONSE)
        SubElement(node, DAV_HREF).text = DavHref.encode(data.href)
        if data.status is not None:
            SubElement(node, DAV_STATUS).text = DavPropResponseSerializerElement._status_line(data.status)
            return node
        # A response needs a propstat: a resource without any property gets an empty one
        if data.found or not (data.missing or data.failed):
            found: list[Element] = [self._write_prop(name=name, value=value) for name, value in data.found.items()]
            DavPropResponseSerializerElement._append_propstat(node=node, props=found, status=HTTPStatus.OK)
        if data.missing:
            missing: list[Element] = [Element(name) for name in data.missing]
            DavPropResponseSerializerElement._append_propstat(node=node, props=missing, status=HTTPStatus.NOT_FOUND)
        failed: dict[HTTPStatus, list[Element]] = {}
        for name, status in data.failed.items():
            failed.setdefault(status, []).append(Element(name))
        for status, props in failed.items():
            DavPropResponseSerializerElement._append_propstat(node=node, props=props, status=status)
        return node

    def _write_prop(self, name: str, value: DavPropValue) -> Element:
        """Write a property element holding its value."""
        prop: Element = Element(name)
        if isinstance(value, DavHrefs):
            prop.extend(self._hrefs_serializer.serialize(value))
        elif isinstance(value, DavExpandedHrefs):
            prop.extend(self.serialize(response) for response in value.responses)
        elif isinstance(value, DavResourceType):
            for resource_type in value.types:
                SubElement(prop, resource_type)
        elif isinstance(value, DavComponentSet):
            for component in value.components:
                SubElement(prop, CALDAV_COMP, attrib={"name": component})
        elif isinstance(value, DavPrivilegeSet):
            prop.extend(self._privilege_set_serializer.serialize(value))
        elif isinstance(value, DavSupportedPrivilegeSet):
            for supported in value.privileges:
                DavPropResponseSerializerElement._append_supported_privilege(parent=prop, supported=supported)
        elif isinstance(value, DavReportSet):
            prop.extend(DavPropResponseSerializerElement._write_supported_report(report) for report in value.reports)
        elif isinstance(value, DavScheduleTransp):
            SubElement(prop, CALDAV_OPAQUE if value.opaque else CALDAV_TRANSPARENT)
        else:
            prop.text = DavPropResponseSerializerElement._FORBIDDEN_CHARS.sub("", value)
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
            DavPropResponseSerializerElement._append_supported_privilege(parent=node, supported=contained)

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
        SubElement(propstat, DAV_STATUS).text = DavPropResponseSerializerElement._status_line(status)

    @staticmethod
    def _status_line(status: HTTPStatus) -> str:
        """Return the status line of a status element (RFC 4918 section 14.28)."""
        return f"HTTP/1.1 {status.value} {status.phrase}"
