from __future__ import annotations
from typing import TYPE_CHECKING

from http import HTTPStatus

from app.dav.DavConst import DAV_CALENDAR_CONTENT_TYPE, DAV_XML_CONTENT_TYPE
from app.dav.handler.DavHandler import DavHandler
from app.dav.model.DavResponse import DavResponse
from app.dav.resource.DavAddressObjectResource import DavAddressObjectResource
from app.dav.resource.DavCalendarObjectResource import DavCalendarObjectResource
from app.dav.resource.DavCalendarResource import DavCalendarResource
from app.dav.resource.DavResourceResolver import DavResourceResolver
from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_CALENDAR_DATA,
    CALDAV_CALENDAR_MULTIGET,
    CALDAV_CALENDAR_QUERY,
    CALDAV_FREE_BUSY_QUERY,
    CARDDAV_ADDRESS_DATA,
    CARDDAV_ADDRESSBOOK_MULTIGET,
    CARDDAV_ADDRESSBOOK_QUERY,
    DAV_EXPAND_PROPERTY,
)
from app.manager.dav.protocol.model.AddressBookMultigetRequest import AddressBookMultigetRequest
from app.manager.dav.protocol.model.AddressBookQueryRequest import AddressBookQueryRequest
from app.manager.dav.protocol.model.CalendarMultigetRequest import CalendarMultigetRequest
from app.manager.dav.protocol.model.CalendarQueryRequest import CalendarQueryRequest
from app.manager.dav.protocol.model.DavExpandedHrefs import DavExpandedHrefs
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavHrefs import DavHrefs
from app.manager.dav.protocol.model.DavMultistatus import DavMultistatus
from app.manager.dav.protocol.model.DavPropResponse import DavPropResponse
from app.manager.dav.protocol.model.DavText import DavText
from app.manager.dav.protocol.model.ExpandPropertyRequest import ExpandPropertyRequest
from app.manager.dav.protocol.model.FreeBusyQueryRequest import FreeBusyQueryRequest
from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest
from app.manager.dav.protocol.model.enums.PropfindKind import PropfindKind
from app.manager.dav.protocol.serializer.DavMultistatusSerializerXml import DavMultistatusSerializerXml
from app.manager.dav.protocol.serializer.DavReportRequestDeserializerXml import DavReportRequestDeserializerXml
from app.utils import errors as err
from app.utils.exceptions import BugException, RequestException

if TYPE_CHECKING:
    from app.dav.DavAuthenticator import DavAuthenticator
    from app.dav.model.DavContext import DavContext
    from app.dav.model.DavRequest import DavRequest
    from app.dav.resource.DavResource import DavResource
    from app.manager.dav.protocol.model.DavName import DavName
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue
    from app.manager.dav.protocol.model.DavReportRequest import DavReportRequest
    from app.manager.dav.protocol.model.ExpandProperty import ExpandProperty


class DavReportHandler(DavHandler):
    """Answer the REPORT of a resource: a multistatus with the properties asked and the iCalendar (calendar-data) or the
    vCard (address-data) of each object, the busy time of a calendar, or the properties of the resource and of the
    resources it names.

    The objects of a calendar-multiget are the ones named by its href (RFC 4791 section 7.9): they are the only ones
    read, at once, and an href naming no object of the resource, the calendar itself included, is answered 404. The
    ones of a calendar-query are selected by its filter (RFC 4791 section 7.8). free-busy-query answers the VFREEBUSY
    of a calendar (RFC 4791 section 7.10), and is refused on an object.

    addressbook-multiget and addressbook-query are their counterparts on an address book (RFC 6352 sections 8.6 and
    8.7), the vCard answered in the version its address-data asks.

    calendar-multiget and addressbook-multiget ignore the Depth header. A calendar-query or a free-busy-query without
    it, or with Depth 0, targets the resource alone: a calendar answers no object, and no busy time. expand-property
    answers the properties asked of the resource, the hrefs of a property asked with properties replaced by the
    responses of the resources they name (RFC 3253 section 3.8), with Depth 0 only. A report the resource does not serve
    is refused with 403 and the condition DAV:supported-report (RFC 3253 section 3.6). """

    _DEPTHS: tuple[str, ...] = ("0", "1", "infinity")
    _REPORTS: dict[type, DavName] = {
        CalendarMultigetRequest: CALDAV_CALENDAR_MULTIGET,
        CalendarQueryRequest: CALDAV_CALENDAR_QUERY,
        FreeBusyQueryRequest: CALDAV_FREE_BUSY_QUERY,
        ExpandPropertyRequest: DAV_EXPAND_PROPERTY,
        AddressBookMultigetRequest: CARDDAV_ADDRESSBOOK_MULTIGET,
        AddressBookQueryRequest: CARDDAV_ADDRESSBOOK_QUERY,
    }

    def __init__(self, authenticator: DavAuthenticator) -> None:
        super().__init__(method="REPORT", authenticator=authenticator)
        self._deserializer: DavReportRequestDeserializerXml = DavReportRequestDeserializerXml()
        self._serializer: DavMultistatusSerializerXml = DavMultistatusSerializerXml()

    def process(self, request: DavRequest, context: DavContext) -> DavResponse:
        """
        Return the multistatus of the objects asked.

        :param request: The REPORT request
        :type request: DavRequest
        :param context: The context of the request
        :type context: DavContext
        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown path, ERROR_DAV_REPORT_NOT_SUPPORTED
            for a report the resource does not serve, ERROR_DAV_XML_INVALID for an invalid body,
            ERROR_DAV_FILTER_INVALID, ERROR_DAV_FILTER_NOT_SUPPORTED or ERROR_CALENDAR_ICS_PARSE_FAILED for an invalid
            calendar-query, ERROR_DAV_DEPTH_INVALID for a Depth other than 0, 1 or infinity, or other than 0 for
            expand-property, ERROR_CALENDAR_FREEBUSY_DATE_RANGE_TOO_LARGE for a free-busy-query over more than
            MAX_FREEBUSY_DAYS
        :return: The 207 response, the 200 one of a free-busy-query, or 405 for a resource without report
        :rtype: DavResponse
        """
        resource: DavResource = DavResourceResolver.resolve(path=request.path, context=context)
        if self.method not in resource.methods():
            return self._not_allowed(resource)
        report: DavReportRequest = self._deserializer.deserialize(request.body)
        if DavReportHandler._REPORTS[type(report)] not in resource.reports():
            raise RequestException(error=err.ERROR_DAV_REPORT_NOT_SUPPORTED)
        if isinstance(report, FreeBusyQueryRequest):
            return self._free_busy(resource=resource, report=report, depth=self._depth(request))
        if isinstance(report, ExpandPropertyRequest):
            if self._depth(request) != "0":
                raise RequestException(error=err.ERROR_DAV_DEPTH_INVALID)
            return self._multistatus(
                (
                    self._expanded(
                        resource=resource,
                        properties=report.properties,
                        context=context,
                        resolved={resource.path: resource},
                    ),
                )
            )
        members: list[tuple[DavHref, DavResource | None]]
        if isinstance(report, (CalendarQueryRequest, AddressBookQueryRequest)):
            depth: str = self._depth(request)
            members = []
            if resource.has_content() or depth != "0":
                members = [(DavHref(path=member.path), member) for member in resource.resources_matching(report)]
        elif isinstance(report, (CalendarMultigetRequest, AddressBookMultigetRequest)):
            named: dict[str, DavResource] = resource.resources_named(report.hrefs)
            members = [(href, named.get(href.path)) for href in report.hrefs]
        else:
            raise BugException(f"Report {type(report).__name__} read but not served")
        # The objects past the limit an addressbook-query asks are left out, the request URI answered 507 (RFC 6352
        # section 8.6.1)
        limit: int | None = report.limit if isinstance(report, AddressBookQueryRequest) else None
        responses: tuple[DavPropResponse, ...] = tuple(
            self._object_response(href=href, member=member, report=report) for href, member in members[:limit]
        )
        if limit is not None and len(members) > limit:
            responses += (DavPropResponse(href=DavHref(path=resource.path), status=HTTPStatus.INSUFFICIENT_STORAGE),)
        return self._multistatus(responses)

    def _multistatus(self, responses: tuple[DavPropResponse, ...]) -> DavResponse:
        """Return the 207 response of a report."""
        return DavResponse(
            status=HTTPStatus.MULTI_STATUS,
            headers={"Content-Type": DAV_XML_CONTENT_TYPE},
            body=self._serializer.serialize(DavMultistatus(responses=responses)),
        )

    def _depth(self, request: DavRequest) -> str:
        """Return the Depth of a report that reads it, 0 without the header.

        :raises RequestException: ERROR_DAV_DEPTH_INVALID for a Depth other than 0, 1 or infinity
        """
        depth: str = request.headers.get("depth", "0").lower()
        if depth not in DavReportHandler._DEPTHS:
            raise RequestException(error=err.ERROR_DAV_DEPTH_INVALID)
        return depth

    def _free_busy(self, resource: DavResource, report: FreeBusyQueryRequest, depth: str) -> DavResponse:
        """Return the VCALENDAR of the busy time of a calendar. A calendar object, which does not serve the report, is
        refused before by its reports(): the type is only narrowed here.

        :raises RequestException: ERROR_DAV_REPORT_NOT_SUPPORTED for a resource that is not a calendar
        """
        if not isinstance(resource, DavCalendarResource):
            raise RequestException(error=err.ERROR_DAV_REPORT_NOT_SUPPORTED)
        ics: str = resource.free_busy_ics(start=report.start, end=report.end, objects=depth != "0")
        return DavResponse(
            status=HTTPStatus.OK, headers={"Content-Type": DAV_CALENDAR_CONTENT_TYPE}, body=ics.encode("utf-8")
        )

    def _expanded(
        self,
        resource: DavResource,
        properties: tuple[ExpandProperty, ...],
        context: DavContext,
        resolved: dict[str, DavResource | None],
    ) -> DavPropResponse:
        """Return the properties asked of a resource, the hrefs of a property asked with properties replaced by the
        responses of the resources they name. ``resolved`` keeps the resource of each href met in the report, None
        for an href naming none: each resolution builds a calendar interface, with its connection to the database."""
        values: dict[DavName, DavPropValue] = resource.properties(frozenset(prop.name for prop in properties))
        expanded: dict[DavName, DavPropValue] = {}
        for prop in properties:
            value: DavPropValue | None = values.get(prop.name)
            if prop.properties and isinstance(value, DavHrefs):
                expanded[prop.name] = DavExpandedHrefs(
                    responses=tuple(
                        self._expanded_href(href=href, properties=prop.properties, context=context, resolved=resolved)
                        for href in value.hrefs
                    )
                )
        propfind: PropfindRequest = PropfindRequest(
            kind=PropfindKind.PROP, props=tuple(prop.name for prop in properties)
        )
        return resource.prop_response(propfind, expanded)

    def _expanded_href(
        self,
        href: DavHref,
        properties: tuple[ExpandProperty, ...],
        context: DavContext,
        resolved: dict[str, DavResource | None],
    ) -> DavPropResponse:
        """Return the response of the resource an href names, with the properties asked of it, or 404 for an href
        naming no resource. An href is resolved once per report."""
        if href.path not in resolved:
            resolved[href.path] = self._resolved(href=href, context=context)
        target: DavResource | None = resolved[href.path]
        if target is None:
            return DavPropResponse(href=href, status=HTTPStatus.NOT_FOUND)
        return self._expanded(resource=target, properties=properties, context=context, resolved=resolved)

    def _resolved(self, href: DavHref, context: DavContext) -> DavResource | None:
        """Return the resource an href names, resolved as the path of a request, or None for an href out of the tree
        of the account or an unknown path."""
        root: str = context.account.root
        if not href.path.startswith(root):
            return None
        return DavResourceResolver.find(path=href.path.removeprefix(root), context=context)

    def _object_response(
        self,
        href: DavHref,
        member: DavResource | None,
        report: CalendarMultigetRequest | CalendarQueryRequest | AddressBookMultigetRequest | AddressBookQueryRequest,
    ) -> DavPropResponse:
        """Return the response of an href: 404 when it names no object, the properties asked otherwise, with the
        iCalendar of the object, or of its instances for an expand, when calendar-data is asked, and its vCard when
        address-data is asked."""
        if member is None:
            return DavPropResponse(href=href, status=HTTPStatus.NOT_FOUND)
        extra: dict[DavName, DavPropValue] = {}
        if isinstance(member, DavAddressObjectResource) and isinstance(
            report, (AddressBookMultigetRequest, AddressBookQueryRequest)
        ):
            if CARDDAV_ADDRESS_DATA in report.propfind.props:
                extra[CARDDAV_ADDRESS_DATA] = DavText(value=member.address_data(report.address_data))
        elif (
            isinstance(member, DavCalendarObjectResource)
            and isinstance(report, (CalendarMultigetRequest, CalendarQueryRequest))
            and CALDAV_CALENDAR_DATA in report.propfind.props
        ):
            calendar_data: str | None = member.calendar_data(report.expand)
            if calendar_data is not None:
                extra[CALDAV_CALENDAR_DATA] = DavText(value=calendar_data)
        return member.prop_response(report.propfind, extra)
