from __future__ import annotations
from typing import TYPE_CHECKING

from http import HTTPStatus

from app.dav.handler.DavHandler import DavHandler
from app.dav.model.DavResponse import DavResponse
from app.dav.resource.DavResourceResolver import DavResourceResolver

if TYPE_CHECKING:
    from app.dav.DavAuthenticator import DavAuthenticator
    from app.dav.model.DavContext import DavContext
    from app.dav.model.DavRequest import DavRequest
    from app.dav.resource.DavResource import DavResource
    from app.manager.cache.CacheLock import CacheLock


class DavDeleteHandler(DavHandler):
    """Answer DELETE by deleting the resource of the path, a calendar object, an address object, a calendar or an
    address book: 204 (RFC 4918 section 9.6). Another collection is not deleted: 405."""

    def __init__(self, authenticator: DavAuthenticator) -> None:
        super().__init__(method="DELETE", authenticator=authenticator)

    def process(self, request: DavRequest, context: DavContext) -> DavResponse:
        """Delete the resource when its entity tag meets the conditions of the request, or return 405 with the
        methods it serves.

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown path, ERROR_DAV_PRECONDITION_FAILED
            when a condition fails, or the error of the deletion
        """
        resource: DavResource = DavResourceResolver.resolve(path=request.path, context=context)
        if self.method not in resource.methods():
            return self._not_allowed(resource)
        lock: CacheLock | None = self._write_lock(resource)
        if lock is None:
            self._delete(request=request, resource=resource)
        else:
            with lock:
                # Read again under the lock: the conditions are checked against the object about to be deleted
                self._delete(request=request, resource=DavResourceResolver.resolve(path=request.path, context=context))
        return DavResponse(status=HTTPStatus.NO_CONTENT)

    def _delete(self, request: DavRequest, resource: DavResource) -> None:
        """Delete a resource when its entity tag meets the conditions of the request: a collection has none, so that
        an If-Match fails on it.

        :raises RequestException: ERROR_DAV_PRECONDITION_FAILED when a condition fails, or the error of the deletion
        """
        self._check_conditions(
            request=request, etag=self._etag_if_any(resource), schedule_tag=self._schedule_tag(resource)
        )
        # Schedule-Reply: F asks an attendee removing its copy not to reply to the organizer (RFC 6638 section 8.1)
        resource.delete(reply=request.headers.get("schedule-reply", "T").strip().upper() != "F")
