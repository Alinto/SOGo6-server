from __future__ import annotations
from typing import TYPE_CHECKING

from http import HTTPStatus

from app.dav.DavConst import DAV_XML_CONTENT_TYPE
from app.dav.handler.DavMkcolHandler import DavMkcolHandler
from app.dav.model.DavResponse import DavResponse
from app.manager.dav.protocol.DavProtocolConst import CALDAV_CALENDAR, CALDAV_MKCALENDAR, DAV_COLLECTION
from app.manager.dav.protocol.model.DavMultistatus import DavMultistatus
from app.manager.dav.protocol.serializer.DavMultistatusSerializerXml import DavMultistatusSerializerXml

if TYPE_CHECKING:
    from app.dav.DavAuthenticator import DavAuthenticator
    from app.manager.dav.protocol.model.DavName import DavName
    from app.manager.dav.protocol.model.DavPropResponse import DavPropResponse


class DavMkcalendarHandler(DavMkcolHandler):
    """Answer MKCALENDAR (RFC 4791 section 5.3.1) as an extended MKCOL creating a calendar: its body, a mkcalendar
    element, sets no resourcetype. A property refused is answered with a multistatus (section 5.3.1.1)."""

    _METHOD: str = "MKCALENDAR"
    _ROOT: str = CALDAV_MKCALENDAR
    _RESOURCE_TYPES: frozenset[DavName] = frozenset({DAV_COLLECTION, CALDAV_CALENDAR})

    def __init__(self, authenticator: DavAuthenticator) -> None:
        super().__init__(authenticator=authenticator)
        self._multistatus_serializer: DavMultistatusSerializerXml = DavMultistatusSerializerXml()

    def _refused(self, response: DavPropResponse) -> DavResponse:
        """Return the answer of a calendar whose properties are refused: 207 with the multistatus of the calendar."""
        return DavResponse(
            status=HTTPStatus.MULTI_STATUS,
            headers={"Content-Type": DAV_XML_CONTENT_TYPE},
            body=self._multistatus_serializer.serialize(DavMultistatus(responses=(response,))),
        )
