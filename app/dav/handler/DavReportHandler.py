from __future__ import annotations
from typing import TYPE_CHECKING

from http import HTTPStatus

from app.dav.DavConst import DAV_XML_CONTENT_TYPE
from app.dav.handler.DavHandler import DavHandler
from app.dav.model.DavResponse import DavResponse
from app.dav.resource.DavCalendarObjectResource import DavCalendarObjectResource
from app.dav.resource.DavResourceResolver import DavResourceResolver
from app.manager.dav.protocol.DavProtocolConst import CALDAV_CALENDAR_DATA
from app.manager.dav.protocol.model.DavMultistatus import DavMultistatus
from app.manager.dav.protocol.model.DavPropResponse import DavPropResponse
from app.manager.dav.protocol.serializer.CalendarMultigetRequestDeserializerXml import (
    CalendarMultigetRequestDeserializerXml,
)
from app.manager.dav.protocol.serializer.DavMultistatusSerializerXml import DavMultistatusSerializerXml

if TYPE_CHECKING:
    from app.dav.DavAuthenticator import DavAuthenticator
    from app.dav.model.DavContext import DavContext
    from app.dav.model.DavRequest import DavRequest
    from app.dav.resource.DavResource import DavResource
    from app.manager.dav.protocol.model.CalendarMultigetRequest import CalendarMultigetRequest
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue


class DavReportHandler(DavHandler):
    """Answer REPORT calendar-multiget on a calendar, or on an object for itself (RFC 4791 section 7.9): a
    multistatus with the properties asked and the iCalendar (calendar-data) of each object named by an href. Only the
    objects named are read, at once; an href naming no object of the resource, the calendar itself included, is
    answered 404.

    The Depth header is ignored, as the report requires. Another report is refused with 403 and the condition
    DAV:supported-report (RFC 3253 section 3.6), a resource without report with 405.
    """

    def __init__(self, authenticator: DavAuthenticator) -> None:
        super().__init__(method="REPORT", authenticator=authenticator)
        self._deserializer: CalendarMultigetRequestDeserializerXml = CalendarMultigetRequestDeserializerXml()
        self._serializer: DavMultistatusSerializerXml = DavMultistatusSerializerXml()

    def process(self, request: DavRequest, context: DavContext) -> DavResponse:
        """
        Return the multistatus of the objects asked.

        :param request: The REPORT request
        :type request: DavRequest
        :param context: The context of the request
        :type context: DavContext
        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown path, ERROR_DAV_REPORT_NOT_SUPPORTED
            for another report, ERROR_DAV_XML_INVALID for an invalid body
        :return: The 207 response, or 405 for a resource without report
        :rtype: DavResponse
        """
        resource: DavResource = DavResourceResolver.resolve(path=request.path, context=context)
        if self.method not in resource.methods():
            return self._not_allowed(resource)
        multiget: CalendarMultigetRequest = self._deserializer.deserialize(request.body)
        members: dict[str, DavResource] = resource.resources_named(multiget.hrefs)
        multistatus: DavMultistatus = DavMultistatus(
            responses=tuple(
                DavReportHandler._object_response(href=href, member=members.get(href), multiget=multiget)
                for href in multiget.hrefs
            )
        )
        return DavResponse(
            status=HTTPStatus.MULTI_STATUS,
            headers={"Content-Type": DAV_XML_CONTENT_TYPE},
            body=self._serializer.serialize(multistatus),
        )

    @staticmethod
    def _object_response(href: str, member: DavResource | None, multiget: CalendarMultigetRequest) -> DavPropResponse:
        """Return the response of an href: 404 when it names no object, the properties asked otherwise, with the
        iCalendar of the object, or of its instances for an expand, when calendar-data is asked."""
        if member is None:
            return DavPropResponse(href=href, status=HTTPStatus.NOT_FOUND)
        extra: dict[str, DavPropValue] = {}
        if isinstance(member, DavCalendarObjectResource) and CALDAV_CALENDAR_DATA in multiget.propfind.props:
            calendar_data: str | None = member.calendar_data(multiget.expand)
            if calendar_data is not None:
                extra[CALDAV_CALENDAR_DATA] = calendar_data
        return member.prop_response(multiget.propfind, extra)
