from __future__ import annotations

from typing import TYPE_CHECKING
from http import HTTPStatus

from app.dav.DavConst import DAV_XML_CONTENT_TYPE
from app.dav.handler.DavHandler import DavHandler
from app.dav.model.DavResponse import DavResponse
from app.dav.resource.DavResourceResolver import DavResourceResolver

if TYPE_CHECKING:
    from app.dav.DavAuthenticator import DavAuthenticator
    from app.dav.model.DavContext import DavContext
    from app.dav.model.DavRequest import DavRequest
    from app.dav.resource.DavResource import DavResource


class DavPostHandler(DavHandler):
    """Answer POST on the scheduling outbox, a busy time request (RFC 6638 section 5): 200 with the XML of the answer.
    Any other resource is answered 405 with the methods it serves."""

    def __init__(self, authenticator: DavAuthenticator) -> None:
        super().__init__(method="POST", authenticator=authenticator)

    def process(self, request: DavRequest, context: DavContext) -> DavResponse:
        """Return the answer of the resource to the body posted, or 405 with the methods it serves.

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown path, or the error of the request
        """
        resource: DavResource = DavResourceResolver.resolve(path=request.path, context=context)
        if self.method not in resource.methods():
            return self._not_allowed(resource)
        body: bytes = resource.post(body=request.body, media_type=request.media_type, charset=request.charset)
        return DavResponse(status=HTTPStatus.OK, headers={"Content-Type": DAV_XML_CONTENT_TYPE}, body=body)
