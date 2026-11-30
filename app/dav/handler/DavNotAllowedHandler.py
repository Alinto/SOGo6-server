from __future__ import annotations
from typing import TYPE_CHECKING

from app.dav.handler.DavHandler import DavHandler
from app.dav.resource.DavResourceResolver import DavResourceResolver

if TYPE_CHECKING:
    from app.dav.DavAuthenticator import DavAuthenticator
    from app.dav.model.DavContext import DavContext
    from app.dav.model.DavRequest import DavRequest
    from app.dav.model.DavResponse import DavResponse
    from app.dav.resource.DavResource import DavResource


class DavNotAllowedHandler(DavHandler):
    """Answer a known method served on no resource, as PUT or DELETE while the calendars are read only: 405 with the
    methods served on the resource of the path, which this status requires (RFC 9110 section 15.5.6). The request
    is authenticated first, like any other: the methods of a resource are not disclosed to an anonymous client."""

    def __init__(self, authenticator: DavAuthenticator) -> None:
        super().__init__(method="*", authenticator=authenticator)

    def process(self, request: DavRequest, context: DavContext) -> DavResponse:
        """Return 405 with the Allow header of the resource of the path.

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown path
        """
        resource: DavResource = DavResourceResolver.resolve(path=request.path, context=context)
        return self._not_allowed(resource)
