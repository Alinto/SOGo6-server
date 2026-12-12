from __future__ import annotations

from email.message import Message
from http import HTTPStatus
from typing import TYPE_CHECKING, ClassVar

from app.dav.DavConst import (
    DAV_ACTION_PARAMETER,
    DAV_ATTACHMENT_ADD,
    DAV_ATTACHMENT_REMOVE,
    DAV_ATTACHMENT_UPDATE,
    DAV_MANAGED_ID_HEADER,
    DAV_MANAGED_ID_PARAMETER,
    DAV_MAX_ATTACHMENT_SIZE,
    DAV_RID_PARAMETER,
    DAV_XML_CONTENT_TYPE,
)
from app.dav.handler.DavHandler import DavHandler
from app.dav.model.DavResponse import DavResponse
from app.dav.resource.DavCalendarObjectResource import DavCalendarObjectResource
from app.dav.resource.DavResourceResolver import DavResourceResolver
from app.utils import errors as err
from app.utils.exceptions import RequestException

if TYPE_CHECKING:
    from app.dav.DavAuthenticator import DavAuthenticator
    from app.dav.model.DavContext import DavContext
    from app.dav.model.DavRequest import DavRequest
    from app.dav.resource.DavResource import DavResource


class DavPostHandler(DavHandler):
    """Answer POST on the scheduling outbox, a busy time request (RFC 6638 section 5): 200 with the XML of the answer;
    and on a calendar object, an action on its files (RFC 8607 section 3.3): 201, 200 or 204, with the new entity tag
    of the object and the key of the file written. Any other resource is answered 405 with the methods it serves."""

    # Status of each action on a file, as RFC 8607 shows them
    _ACTION_STATUS: ClassVar[dict[str, HTTPStatus]] = {
        DAV_ATTACHMENT_ADD: HTTPStatus.CREATED,
        DAV_ATTACHMENT_UPDATE: HTTPStatus.OK,
        DAV_ATTACHMENT_REMOVE: HTTPStatus.NO_CONTENT,
    }

    def __init__(self, authenticator: DavAuthenticator) -> None:
        super().__init__(method="POST", authenticator=authenticator)

    def process(self, request: DavRequest, context: DavContext) -> DavResponse:
        """Return the answer of the resource to the body posted, or 405 with the methods it serves.

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown path, or the error of the request
        """
        resource: DavResource = DavResourceResolver.resolve(path=request.path, context=context)
        if self.method not in resource.methods():
            return self._not_allowed(resource)
        if isinstance(resource, DavCalendarObjectResource) and DAV_ACTION_PARAMETER in request.query:
            return self._manage_file(request=request, context=context, resource=resource)
        body: bytes = resource.post(body=request.body, media_type=request.media_type, charset=request.charset)
        return DavResponse(status=HTTPStatus.OK, headers={"Content-Type": DAV_XML_CONTENT_TYPE}, body=body)

    def _manage_file(
        self, request: DavRequest, context: DavContext, resource: DavCalendarObjectResource
    ) -> DavResponse:
        """Add, replace or remove a file of a calendar object, when the object still has the entity tag of If-Match:
        a single action, no file of a single occurrence (rid), the key of the file to replace or to remove and only
        then, a file of DAV_MAX_ATTACHMENT_SIZE at most, named after the Content-Disposition of the request. The
        body of a removal is ignored. The answer carries the new entity tag of the object, read again, the key of the
        file added or replacing (Cal-Managed-ID) and its URL (Location), which CalendarServer gives and Apple Calendar
        reads to link its file to the one of the server, failing without it; no body, the client reads the object
        again.

        :raises RequestException: ERROR_DAV_ACTION_INVALID, ERROR_DAV_RID_NOT_SUPPORTED, ERROR_DAV_MANAGED_ID_INVALID,
            ERROR_FILE_TOO_LARGE, ERROR_DAV_PRECONDITION_FAILED, or the error of the object
        """
        actions: list[str] = request.query[DAV_ACTION_PARAMETER]
        if len(actions) != 1 or actions[0] not in DavPostHandler._ACTION_STATUS:
            raise RequestException(error=err.ERROR_DAV_ACTION_INVALID)
        action: str = actions[0]
        if DAV_RID_PARAMETER in request.query:
            raise RequestException(error=err.ERROR_DAV_RID_NOT_SUPPORTED)
        managed_ids: list[str] = request.query.get(DAV_MANAGED_ID_PARAMETER, [])
        if len(managed_ids) != (0 if action == DAV_ATTACHMENT_ADD else 1):
            raise RequestException(error=err.ERROR_DAV_MANAGED_ID_INVALID)
        body: bytes = b"" if action == DAV_ATTACHMENT_REMOVE else request.body
        if len(body) > DAV_MAX_ATTACHMENT_SIZE:
            raise RequestException(error=err.ERROR_FILE_TOO_LARGE)
        self._check_conditions(request=request, etag=self._etag(resource), schedule_tag=self._schedule_tag(resource))
        key: str | None = resource.manage_file(
            action=action,
            managed_id=managed_ids[0] if managed_ids else None,
            body=body,
            media_type=request.media_type,
            filename=DavPostHandler._filename(request.headers.get("content-disposition", "")),
        )
        written: DavResource = DavResourceResolver.resolve(path=request.path, context=context)
        headers: dict[str, str] = {"ETag": self._etag(written)}
        if key is not None:
            headers[DAV_MANAGED_ID_HEADER] = key
            headers["Location"] = resource.file_url(key)
        return DavResponse(status=DavPostHandler._ACTION_STATUS[action], headers=headers)

    @staticmethod
    def _filename(disposition: str) -> str:
        """Return the name of the file a Content-Disposition gives, its filename* first (RFC 6266 section 4.3, RFC
        2231), or an empty name."""
        message: Message = Message()
        message["content-disposition"] = disposition
        return message.get_filename() or ""
