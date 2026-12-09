from __future__ import annotations
from typing import TYPE_CHECKING

from http import HTTPStatus

from app.dav.DavConst import DAV_XML_CONTENT_TYPE
from app.dav.handler.DavHandler import DavHandler
from app.dav.model.DavResponse import DavResponse
from app.dav.resource.DavResourceResolver import DavResourceResolver
from app.manager.dav.protocol.DavProtocolConst import DAV_NEED_PRIVILEGES, DAV_WRITE_ACL
from app.manager.dav.protocol.model.DavError import DavError
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.serializer.DavErrorSerializerXml import DavErrorSerializerXml

if TYPE_CHECKING:
    from app.dav.DavAuthenticator import DavAuthenticator
    from app.dav.model.DavContext import DavContext
    from app.dav.model.DavRequest import DavRequest
    from app.dav.resource.DavResource import DavResource


class DavAclHandler(DavHandler):
    """Answer ACL (RFC 3744 section 8.1), which would write the access control list of a resource. The rights come
    from the shares of SOGo, never written over DAV: no user is granted DAV:write-acl, and the request is refused with
    403 and the condition DAV:need-privileges, naming the resource and this privilege (RFC 3744 section 7.1.1). The
    body is not read.
    """

    def __init__(self, authenticator: DavAuthenticator) -> None:
        super().__init__(method="ACL", authenticator=authenticator)
        self._serializer: DavErrorSerializerXml = DavErrorSerializerXml()

    def process(self, request: DavRequest, context: DavContext) -> DavResponse:
        """Return 403 with the privilege lacking on the resource of the path.

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown path
        """
        resource: DavResource = DavResourceResolver.resolve(path=request.path, context=context)
        error: DavError = DavError(
            condition=DAV_NEED_PRIVILEGES, href=DavHref(path=resource.path), privilege=DAV_WRITE_ACL
        )
        return DavResponse(
            status=HTTPStatus.FORBIDDEN,
            headers={"Content-Type": DAV_XML_CONTENT_TYPE},
            body=self._serializer.serialize(error),
        )
