from __future__ import annotations

from xml.etree.ElementTree import Element, SubElement, tostring

from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_CALENDAR_DATA,
    CALDAV_RECIPIENT,
    CALDAV_REQUEST_STATUS,
    CALDAV_RESPONSE,
    CALDAV_SCHEDULE_RESPONSE,
)
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavScheduleResponse import DavScheduleResponse
from app.manager.dav.protocol.serializer.DavHrefSerializerElement import DavHrefSerializerElement
from app.utils.serializer.Serializer import Serializer


class DavScheduleResponseSerializerXml(Serializer[DavScheduleResponse, bytes]):
    """Write the body of the answer to a busy time request (RFC 6638 section 10.1): a response per calendar user,
    with its address, its scheduling status and, when there is one, the VCALENDAR of its busy time."""

    def __init__(self) -> None:
        self._href_serializer: DavHrefSerializerElement = DavHrefSerializerElement()

    def serialize(self, data: DavScheduleResponse) -> bytes:
        """Write the answer in UTF-8, with its XML declaration."""
        root: Element = Element(CALDAV_SCHEDULE_RESPONSE)
        for recipient in data.recipients:
            response: Element = SubElement(root, CALDAV_RESPONSE)
            SubElement(response, CALDAV_RECIPIENT).append(
                self._href_serializer.serialize(DavHref(path=recipient.address))
            )
            SubElement(response, CALDAV_REQUEST_STATUS).text = recipient.status
            if recipient.calendar_data is not None:
                SubElement(response, CALDAV_CALENDAR_DATA.clark).text = recipient.calendar_data
        return tostring(root, encoding="utf-8", xml_declaration=True)
