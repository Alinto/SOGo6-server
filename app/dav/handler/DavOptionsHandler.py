from __future__ import annotations
from typing import TYPE_CHECKING

from http import HTTPStatus

from app.dav.DavConst import DAV_AUTO_SCHEDULE_CLASS, DAV_COMPLIANCE_CLASSES, DAV_MANAGED_ATTACHMENTS_CLASSES
from app.dav.handler.DavHandler import DavHandler
from app.dav.model.DavResponse import DavResponse
from app.dav.resource.DavCalendarFileResource import DavCalendarFileResource
from app.dav.resource.DavCalendarHomeResource import DavCalendarHomeResource
from app.dav.resource.DavCalendarObjectResource import DavCalendarObjectResource
from app.dav.resource.DavCalendarResource import DavCalendarResource
from app.dav.resource.DavFreeBusyResource import DavFreeBusyResource
from app.dav.resource.DavPrincipalResource import DavPrincipalResource
from app.dav.resource.DavResourceResolver import DavResourceResolver

if TYPE_CHECKING:
    from app.dav.DavAuthenticator import DavAuthenticator
    from app.dav.model.DavContext import DavContext
    from app.dav.model.DavRequest import DavRequest
    from app.dav.resource.DavResource import DavResource


class DavOptionsHandler(DavHandler):
    """Answer OPTIONS with the DAV compliance classes and the methods served on the resource of the path.

    Clients send OPTIONS first to learn whether the server speaks WebDAV (RFC 4918 section 10.1),
    then CalDAV or CardDAV through the same header (RFC 4791 section 5.1, RFC 6352 section 6.1).
    """

    def __init__(self, authenticator: DavAuthenticator) -> None:
        super().__init__(method="OPTIONS", authenticator=authenticator)

    def process(self, request: DavRequest, context: DavContext) -> DavResponse:
        """Return the DAV and Allow headers, without body.

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown path
        """
        resource: DavResource = DavResourceResolver.resolve(path=request.path, context=context)
        if isinstance(resource, (DavCalendarFileResource, DavFreeBusyResource)):
            # A file of a calendar object (RFC 8607 section 3.8) or a busy time is served over plain HTTP: no WebDAV
            # class
            return DavResponse(status=HTTPStatus.OK, headers={"Allow": ", ".join(sorted(resource.methods()))})
        classes: tuple[str, ...] = DAV_COMPLIANCE_CLASSES
        if resource.schedules():
            classes += (DAV_AUTO_SCHEDULE_CLASS,)
        # The files of the events are served from the home of the calendars down to their objects; the Apple clients
        # read the classes of the server on the principal only
        if isinstance(
            resource, (DavPrincipalResource, DavCalendarHomeResource, DavCalendarResource, DavCalendarObjectResource)
        ):
            classes += DAV_MANAGED_ATTACHMENTS_CLASSES
        headers: dict[str, str] = {
            "DAV": ", ".join(classes),
            "Allow": ", ".join(sorted(resource.methods())),
        }
        return DavResponse(status=HTTPStatus.OK, headers=headers)
