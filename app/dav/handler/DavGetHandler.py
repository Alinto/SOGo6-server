from __future__ import annotations
from typing import TYPE_CHECKING

from http import HTTPStatus

from app.dav.handler.DavHandler import DavHandler
from app.dav.model.DavResponse import DavResponse
from app.dav.resource.DavResourceResolver import DavResourceResolver

if TYPE_CHECKING:
    from app.dav.DavAuthenticator import DavAuthenticator
    from app.dav.model.DavContent import DavContent
    from app.dav.model.DavContext import DavContext
    from app.dav.model.DavRequest import DavRequest
    from app.dav.resource.DavResource import DavResource


class DavGetHandler(DavHandler):
    """Answer GET with the content of the resource of the path, typed and tagged with its entity tag: the
    iCalendar of a calendar object, or the bytes of one of its files with the headers of a download. A collection has
    no content: GET on it is answered 405 (RFC 4918 section 9.4).

    ``method`` is GET, or HEAD for DavHeadHandler, which answers the same headers without the body.
    """

    def __init__(self, authenticator: DavAuthenticator, method: str = "GET") -> None:
        super().__init__(method=method, authenticator=authenticator)

    def process(self, request: DavRequest, context: DavContext) -> DavResponse:
        """Return the content of the resource, or 405 with the methods it serves for a collection.

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown path
        """
        resource: DavResource = DavResourceResolver.resolve(path=request.path, context=context)
        content: DavContent | None = resource.content()
        if content is None:
            return self._not_allowed(resource)
        return DavResponse(
            status=HTTPStatus.OK,
            headers={**content.headers, "Content-Type": content.content_type, "ETag": content.etag},
            body=content.body,
        )
