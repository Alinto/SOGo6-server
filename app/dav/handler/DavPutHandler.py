from __future__ import annotations
from typing import TYPE_CHECKING

from http import HTTPStatus

from app.dav.DavTag import DavTag
from app.dav.handler.DavHandler import DavHandler
from app.dav.model.DavResponse import DavResponse
from app.dav.resource.DavResourceResolver import DavResourceResolver
from app.utils import errors as err
from app.utils.exceptions import RequestException

if TYPE_CHECKING:
    from app.dav.DavAuthenticator import DavAuthenticator
    from app.dav.model.DavContext import DavContext
    from app.dav.model.DavRequest import DavRequest
    from app.dav.resource.DavResource import DavResource
    from app.manager.cache.CacheLock import CacheLock


class DavPutHandler(DavHandler):
    """Answer PUT by writing the resource of the path, a calendar object: 204 when it is replaced, 201 when it is
    created (RFC 4918 section 9.7). A collection is not written: 405. The response has no entity tag: the object stored
    is not the one received, and its client reads it again (RFC 4791 section 5.3.4)."""

    def __init__(self, authenticator: DavAuthenticator) -> None:
        super().__init__(method="PUT", authenticator=authenticator)

    def process(self, request: DavRequest, context: DavContext) -> DavResponse:
        """Write the resource when its entity tag meets the conditions of the request, or return 405 with the methods
        it serves.

        :raises RequestException: ERROR_DAV_PRECONDITION_FAILED when a condition fails, ERROR_DAV_PARENT_NOT_FOUND to
            create a resource out of a calendar, or the error of the writing
        """
        resource: DavResource | None = DavResourceResolver.find(path=request.path, context=context)
        if resource is None:
            return self._create(request=request, context=context)
        if self.method not in resource.methods():
            return self._not_allowed(resource)
        lock: CacheLock | None = self._write_lock(resource)
        if lock is None:
            self._replace(request=request, resource=resource)
        else:
            with lock:
                # Read again under the lock: the conditions are checked against the object about to be replaced
                locked: DavResource | None = DavResourceResolver.find(path=request.path, context=context)
                if locked is None:
                    return self._create(request=request, context=context)
                self._replace(request=request, resource=locked)
        headers: dict[str, str] = self._written_headers(request=request, context=context)
        return DavResponse(status=HTTPStatus.NO_CONTENT, headers=headers)

    def _replace(self, request: DavRequest, resource: DavResource) -> None:
        """Replace a resource when its entity tag meets the conditions of the request.

        :raises RequestException: ERROR_DAV_PRECONDITION_FAILED when a condition fails, or the error of the writing
        """
        # A creation of the copy of an invitation already delivered to the calendar answers it (see
        # DavResource.answered_by_creation): its If-None-Match does not refuse it
        answered: bool = request.headers.get("if-none-match", "").strip() == "*" and resource.answered_by_creation()
        self._check_conditions(
            request=request, etag=None if answered else self._etag(resource), schedule_tag=self._schedule_tag(resource)
        )
        resource.write(
            body=request.body,
            media_type=request.media_type,
            charset=request.charset,
            keep_answers="if-schedule-tag-match" in request.headers
            or DavTag.carries_schedule_tag(
                header=request.headers.get("if-match", ""), schedule_tag=self._schedule_tag(resource)
            ),
        )

    def _create(self, request: DavRequest, context: DavContext) -> DavResponse:
        """Create the resource of the path in its collection."""
        parent_path, _, name = request.path.rstrip("/").rpartition("/")
        parent: DavResource | None = DavResourceResolver.find(path=parent_path, context=context)
        if parent is None:
            raise RequestException(error=err.ERROR_DAV_PARENT_NOT_FOUND)
        self._check_conditions(request=request, etag=None)
        parent.create_member(name=name, body=request.body, media_type=request.media_type, charset=request.charset)
        return DavResponse(status=HTTPStatus.CREATED, headers=self._written_headers(request=request, context=context))

    def _written_headers(self, request: DavRequest, context: DavContext) -> dict[str, str]:
        """Return the headers of the response to a write: the schedule tag of a scheduling object written (RFC 6638
        section 3.2.10), read again since the calendar module stores what it receives its own way."""
        written: DavResource | None = DavResourceResolver.find(path=request.path, context=context)
        schedule_tag: str | None = self._schedule_tag(written) if written is not None else None
        return {"Schedule-Tag": schedule_tag} if schedule_tag else {}
