from __future__ import annotations
from typing import TYPE_CHECKING

from http import HTTPStatus

from app.dav.DavConst import DAV_XML_CONTENT_TYPE, DAV_XML_MEDIA_TYPES
from app.dav.handler.DavHandler import DavHandler
from app.dav.model.DavResponse import DavResponse
from app.dav.resource.DavResourceResolver import DavResourceResolver
from app.manager.dav.protocol.DavPropertyException import DavPropertyException
from app.manager.dav.protocol.DavProtocolConst import DAV_COLLECTION, DAV_MKCOL
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavPropResponse import DavPropResponse
from app.manager.dav.protocol.serializer.DavMkcolResponseSerializerXml import DavMkcolResponseSerializerXml
from app.manager.dav.protocol.serializer.MkcolRequestDeserializerXml import MkcolRequestDeserializerXml
from app.utils import errors as err
from app.utils.exceptions import RequestException

if TYPE_CHECKING:
    from app.dav.DavAuthenticator import DavAuthenticator
    from app.dav.model.DavContext import DavContext
    from app.dav.model.DavRequest import DavRequest
    from app.dav.resource.DavResource import DavResource
    from app.manager.dav.protocol.model.DavName import DavName
    from app.manager.dav.protocol.model.MkcolRequest import MkcolRequest


class DavMkcolHandler(DavHandler):
    """Answer an extended MKCOL (RFC 5689 section 3) by creating the collection of the path in its parent: an address
    book in the home of the address books, or a calendar in the home of the calendars (see
    DavResource.create_collection). 201 without body (RFC 4791 section 5.3.1 asks for no cache of the answer). A path
    naming a resource is answered 405 with its methods (RFC 4918 section 9.3.1), one whose parent is unknown 409, a
    body that is not XML 415 (RFC 4918 section 9.3). A property refused leaves the collection uncreated: its answer
    gives each property its status, the refused ones theirs, the others 424 (see _refused).

    ``_METHOD`` is the method, ``_ROOT`` the element of its body and ``_RESOURCE_TYPES`` the types of the collection a
    body without resourcetype creates: a plain collection, which no resource creates, for MKCOL.
    """

    _METHOD: str = "MKCOL"
    _ROOT: str = DAV_MKCOL
    _RESOURCE_TYPES: frozenset[DavName] = frozenset({DAV_COLLECTION})

    def __init__(self, authenticator: DavAuthenticator) -> None:
        super().__init__(method=self._METHOD, authenticator=authenticator)
        self._deserializer: MkcolRequestDeserializerXml = MkcolRequestDeserializerXml(
            root=self._ROOT, resource_types=self._RESOURCE_TYPES
        )
        self._refused_serializer: DavMkcolResponseSerializerXml = DavMkcolResponseSerializerXml()

    def process(self, request: DavRequest, context: DavContext) -> DavResponse:
        """
        Create the collection and return 201, or the answer of its properties refused.

        :param request: The MKCOL or MKCALENDAR request
        :type request: DavRequest
        :param context: The context of the request
        :type context: DavContext
        :raises RequestException: ERROR_DAV_PARENT_NOT_FOUND for an unknown parent, ERROR_DAV_BODY_NOT_XML for a body
            of another type, ERROR_DAV_XML_INVALID for an invalid body, or the error of the creation (see
            DavResource.create_collection)
        :return: The response
        :rtype: DavResponse
        """
        existing: DavResource | None = DavResourceResolver.find(path=request.path, context=context)
        if existing is not None:
            return self._not_allowed(existing)
        parent_path, _, name = request.path.rstrip("/").rpartition("/")
        parent: DavResource | None = DavResourceResolver.find(path=parent_path, context=context)
        if parent is None:
            raise RequestException(error=err.ERROR_DAV_PARENT_NOT_FOUND)
        if request.body.strip() and request.media_type not in DAV_XML_MEDIA_TYPES:
            raise RequestException(error=err.ERROR_DAV_BODY_NOT_XML)
        mkcol: MkcolRequest = self._deserializer.deserialize(request.body)
        try:
            parent.create_collection(name=name, mkcol=mkcol)
        except DavPropertyException as ex:
            names: tuple[DavName, ...] = (*mkcol.props.values, *mkcol.refused)
            return self._refused(
                DavPropResponse(
                    href=DavHref(path=f"{parent.path}{name}/"),
                    failed={
                        prop: HTTPStatus(ex.refused[prop].h) if prop in ex.refused else HTTPStatus.FAILED_DEPENDENCY
                        for prop in names
                    },
                )
            )
        return DavResponse(status=HTTPStatus.CREATED, headers={"Cache-Control": "no-cache"})

    def _refused(self, response: DavPropResponse) -> DavResponse:
        """Return the answer of a collection whose properties are refused: 403 with a mkcol-response (RFC 5689
        section 3)."""
        return DavResponse(
            status=HTTPStatus.FORBIDDEN,
            headers={"Content-Type": DAV_XML_CONTENT_TYPE},
            body=self._refused_serializer.serialize(response),
        )
