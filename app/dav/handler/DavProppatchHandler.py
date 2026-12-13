from __future__ import annotations
from typing import TYPE_CHECKING

from http import HTTPStatus

from app.dav.DavConst import DAV_XML_CONTENT_TYPE
from app.dav.handler.DavHandler import DavHandler
from app.dav.model.DavResponse import DavResponse
from app.dav.resource.DavCalendarFileResource import DavCalendarFileResource
from app.dav.resource.DavFreeBusyResource import DavFreeBusyResource
from app.dav.resource.DavResourceResolver import DavResourceResolver
from app.manager.dav.protocol.DavPropertyException import DavPropertyException
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavMultistatus import DavMultistatus
from app.manager.dav.protocol.model.DavPropResponse import DavPropResponse
from app.manager.dav.protocol.model.DavText import DavText
from app.manager.dav.protocol.serializer.DavMultistatusSerializerXml import DavMultistatusSerializerXml
from app.manager.dav.protocol.serializer.ProppatchRequestDeserializerXml import ProppatchRequestDeserializerXml
from app.utils.logger.logger import logger_dav

if TYPE_CHECKING:
    from app.dav.DavAuthenticator import DavAuthenticator
    from app.dav.model.DavContext import DavContext
    from app.dav.model.DavRequest import DavRequest
    from app.dav.resource.DavResource import DavResource
    from app.manager.dav.protocol.model.DavName import DavName
    from app.manager.dav.protocol.model.ProppatchRequest import ProppatchRequest
    from app.utils.errors import E


class DavProppatchHandler(DavHandler):
    """Answer PROPPATCH by writing the properties of the resource of the path, all of them or none (RFC 4918 section
    9.2): a multistatus with every property 200, or with the status of each property refused and 424 for the others.
    A value the body holds that is not one of its property is refused before the resource is written. Every resource
    serves it, and refuses each property it does not write (see DavResource.update_properties). A
    property refused with 403 is not told protected (DAV:cannot-modify-protected-property): its 403 is the one of a
    property the server does not let the client alter. The log gives the number of properties refused and the first
    names, never their values.
    """

    # Properties refused named in the log, and characters of each name: the body of a client is not logged whole
    _LOGGED_NAMES: int = 5
    _LOGGED_NAME_CHARS: int = 100

    def __init__(self, authenticator: DavAuthenticator) -> None:
        super().__init__(method="PROPPATCH", authenticator=authenticator)
        self._deserializer: ProppatchRequestDeserializerXml = ProppatchRequestDeserializerXml()
        self._serializer: DavMultistatusSerializerXml = DavMultistatusSerializerXml()

    def process(self, request: DavRequest, context: DavContext) -> DavResponse:
        """
        Write the properties and return the multistatus of the resource.

        :param request: The PROPPATCH request
        :type request: DavRequest
        :param context: The context of the request
        :type context: DavContext
        :raises RequestException: ERROR_DAV_XML_INVALID for an invalid body, ERROR_DAV_RESOURCE_NOT_FOUND for an
            unknown path, or the error of the writing
        :return: The 207 response
        :rtype: DavResponse
        """
        proppatch: ProppatchRequest = self._deserializer.deserialize(request.body)
        resource: DavResource = DavResourceResolver.resolve(path=request.path, context=context)
        if isinstance(resource, (DavCalendarFileResource, DavFreeBusyResource)):
            # A file of a calendar object (RFC 8607 section 3.8) or a busy time is no WebDAV resource, only read
            # by GET
            return self._not_allowed(resource)
        names: tuple[DavName, ...] = (
            *proppatch.props.values,
            *sorted(proppatch.props.removed, key=lambda name: name.clark),
            *proppatch.refused,
        )
        refused: dict[DavName, E] = proppatch.refused
        if not refused:
            try:
                resource.update_properties(proppatch.props)
            except DavPropertyException as ex:
                refused = ex.refused
        response: DavPropResponse = DavPropResponse(
            href=DavHref(path=resource.path), found={name: DavText(value="") for name in names}
        )
        if refused:
            first: list[tuple[str, str]] = [
                (name.clark[: DavProppatchHandler._LOGGED_NAME_CHARS], error.c)
                for name, error in list(refused.items())[: DavProppatchHandler._LOGGED_NAMES]
            ]
            logger_dav.warning(
                "PROPPATCH %s%s refused for %d properties, the first ones: %r",
                request.root,
                request.path,
                len(refused),
                first,
            )
            response = DavPropResponse(
                href=DavHref(path=resource.path),
                failed={
                    name: HTTPStatus(refused[name].h) if name in refused else HTTPStatus.FAILED_DEPENDENCY
                    for name in names
                },
            )
        return DavResponse(
            status=HTTPStatus.MULTI_STATUS,
            headers={"Content-Type": DAV_XML_CONTENT_TYPE},
            body=self._serializer.serialize(DavMultistatus(responses=(response,))),
        )
