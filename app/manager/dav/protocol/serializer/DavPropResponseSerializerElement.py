from __future__ import annotations
from typing import TYPE_CHECKING

from http import HTTPStatus
from xml.etree.ElementTree import Element, SubElement

from app.manager.dav.protocol.DavProtocolConst import DAV_PROP, DAV_PROPSTAT, DAV_RESPONSE, DAV_STATUS
from app.manager.dav.protocol.model.DavAddressDataTypeSet import DavAddressDataTypeSet
from app.manager.dav.protocol.model.DavCollationSet import DavCollationSet
from app.manager.dav.protocol.model.DavComponentSet import DavComponentSet
from app.manager.dav.protocol.model.DavExpandedHrefs import DavExpandedHrefs
from app.manager.dav.protocol.model.DavHrefs import DavHrefs
from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.manager.dav.protocol.model.DavPropResponse import DavPropResponse
from app.manager.dav.protocol.model.DavReportSet import DavReportSet
from app.manager.dav.protocol.model.DavResourceType import DavResourceType
from app.manager.dav.protocol.model.DavSupportedPrivilegeSet import DavSupportedPrivilegeSet
from app.manager.dav.protocol.model.DavText import DavText
from app.manager.dav.protocol.serializer.DavAddressDataTypeSetSerializerElement import (
    DavAddressDataTypeSetSerializerElement,
)
from app.manager.dav.protocol.serializer.DavCollationSetSerializerElement import DavCollationSetSerializerElement
from app.manager.dav.protocol.serializer.DavComponentSetSerializerElement import DavComponentSetSerializerElement
from app.manager.dav.protocol.serializer.DavHrefSerializerElement import DavHrefSerializerElement
from app.manager.dav.protocol.serializer.DavHrefsSerializerElement import DavHrefsSerializerElement
from app.manager.dav.protocol.serializer.DavPrivilegeSetSerializerElement import DavPrivilegeSetSerializerElement
from app.manager.dav.protocol.serializer.DavReportSetSerializerElement import DavReportSetSerializerElement
from app.manager.dav.protocol.serializer.DavResourceTypeSerializerElement import DavResourceTypeSerializerElement
from app.manager.dav.protocol.serializer.DavScheduleTranspSerializerElement import DavScheduleTranspSerializerElement
from app.manager.dav.protocol.serializer.DavSupportedPrivilegeSetSerializerElement import (
    DavSupportedPrivilegeSetSerializerElement,
)
from app.manager.dav.protocol.serializer.DavTextSerializerElement import DavTextSerializerElement
from app.utils.serializer.Serializer import Serializer

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavName import DavName
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue


# pylint: disable-next=too-many-instance-attributes
class DavPropResponseSerializerElement(Serializer[DavPropResponse, Element]):
    """Write the response of one resource (RFC 4918 section 14.24): the properties found in a 200 propstat, the
    missing ones in a 404 propstat and the ones a PROPPATCH did not write in a propstat per status, or the status of
    the resource as a whole. Each value is written by the serializer of its model, the hrefs an expand-property report
    expands as nested responses."""

    def __init__(self) -> None:
        self._href_serializer: DavHrefSerializerElement = DavHrefSerializerElement()
        self._hrefs_serializer: DavHrefsSerializerElement = DavHrefsSerializerElement()
        self._resource_type_serializer: DavResourceTypeSerializerElement = DavResourceTypeSerializerElement()
        self._component_set_serializer: DavComponentSetSerializerElement = DavComponentSetSerializerElement()
        self._privilege_set_serializer: DavPrivilegeSetSerializerElement = DavPrivilegeSetSerializerElement()
        self._supported_privilege_set_serializer: DavSupportedPrivilegeSetSerializerElement = (
            DavSupportedPrivilegeSetSerializerElement()
        )
        self._report_set_serializer: DavReportSetSerializerElement = DavReportSetSerializerElement()
        self._schedule_transp_serializer: DavScheduleTranspSerializerElement = DavScheduleTranspSerializerElement()
        self._text_serializer: DavTextSerializerElement = DavTextSerializerElement()
        self._address_data_types_serializer: DavAddressDataTypeSetSerializerElement = (
            DavAddressDataTypeSetSerializerElement()
        )
        self._collation_set_serializer: DavCollationSetSerializerElement = DavCollationSetSerializerElement()

    def serialize(self, data: DavPropResponse) -> Element:
        """Return the response element, with a propstat per status, or the status of the resource."""
        node: Element = Element(DAV_RESPONSE)
        node.append(self._href_serializer.serialize(data.href))
        if data.status is not None:
            SubElement(node, DAV_STATUS).text = DavPropResponseSerializerElement._status_line(data.status)
            return node
        # A response needs a propstat: a resource without any property gets an empty one
        if data.found or not (data.missing or data.failed):
            found: list[Element] = [self._write_prop(name=name, value=value) for name, value in data.found.items()]
            DavPropResponseSerializerElement._append_propstat(node=node, props=found, status=HTTPStatus.OK)
        if data.missing:
            missing: list[Element] = [Element(name.clark) for name in data.missing]
            DavPropResponseSerializerElement._append_propstat(node=node, props=missing, status=HTTPStatus.NOT_FOUND)
        failed: dict[HTTPStatus, list[Element]] = {}
        for name, status in data.failed.items():
            failed.setdefault(status, []).append(Element(name.clark))
        for status, props in failed.items():
            DavPropResponseSerializerElement._append_propstat(node=node, props=props, status=status)
        return node

    def _write_prop(self, name: DavName, value: DavPropValue) -> Element:
        """Write a property element holding its value."""
        prop: Element = Element(name.clark)
        if isinstance(value, DavText):
            prop.text = self._text_serializer.serialize(value)
        elif isinstance(value, DavHrefs):
            prop.extend(self._hrefs_serializer.serialize(value))
        elif isinstance(value, DavExpandedHrefs):
            prop.extend(self.serialize(response) for response in value.responses)
        elif isinstance(value, DavResourceType):
            prop.extend(self._resource_type_serializer.serialize(value))
        elif isinstance(value, DavComponentSet):
            prop.extend(self._component_set_serializer.serialize(value))
        elif isinstance(value, DavPrivilegeSet):
            prop.extend(self._privilege_set_serializer.serialize(value))
        elif isinstance(value, DavSupportedPrivilegeSet):
            prop.extend(self._supported_privilege_set_serializer.serialize(value))
        elif isinstance(value, DavReportSet):
            prop.extend(self._report_set_serializer.serialize(value))
        elif isinstance(value, DavAddressDataTypeSet):
            prop.extend(self._address_data_types_serializer.serialize(value))
        elif isinstance(value, DavCollationSet):
            prop.extend(self._collation_set_serializer.serialize(value))
        else:
            prop.extend(self._schedule_transp_serializer.serialize(value))
        return prop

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
