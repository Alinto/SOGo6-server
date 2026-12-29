from __future__ import annotations
from typing import TYPE_CHECKING, final

from abc import ABC, abstractmethod
from http import HTTPStatus

from app.dav.DavTag import DavTag
from app.dav.model.DavResponse import DavResponse
from app.dav.resource.DavAddressObjectResource import DavAddressObjectResource
from app.dav.resource.DavCalendarObjectResource import DavCalendarObjectResource
from app.manager.dav.protocol.DavProtocolConst import CALDAV_SCHEDULE_TAG, DAV_GETETAG
from app.manager.dav.protocol.model.DavText import DavText
from app.service import sogo_cache
from app.utils import errors as err
from app.utils.exceptions import BugException, RequestException

if TYPE_CHECKING:
    from app.dav.DavAuthenticator import DavAuthenticator
    from app.dav.model.DavContext import DavContext
    from app.dav.model.DavRequest import DavRequest
    from app.dav.resource.DavResource import DavResource
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue
    from app.manager.cache.CacheLock import CacheLock


class DavHandler(ABC):
    """Handles one HTTP method, whatever the DAV resource targeted.

    The dispatcher routes on ``method``. ``handle`` authenticates the request before ``process``, which
    cannot run without it; resolving the targeted resource is the job of ``process``.
    """

    def __init__(self, method: str, authenticator: DavAuthenticator) -> None:
        self.method: str = method
        self._authenticator: DavAuthenticator = authenticator

    @final
    def handle(self, request: DavRequest) -> DavResponse:
        """Authenticate the request, then process it.

        The cache client of the worker is shared by the authentication and the processing through the
        context.

        :raises RequestException: when the authentication or the operation fails; the dispatcher
            answers with the HTTP status carried by the error
        """
        # Not closed: a client of sogo_cache() gives its connection back to the worker pool after each command
        context: DavContext = self._authenticator.authenticate(request, sogo_cache())
        return self.process(request, context)

    @abstractmethod
    def process(self, request: DavRequest, context: DavContext) -> DavResponse:
        """Process the authenticated request and build its response.

        :raises RequestException: when the operation fails
        """

    @staticmethod
    def _not_allowed(resource: DavResource) -> DavResponse:
        """Return 405 with the methods served on the resource, which this status requires (RFC 9110 section
        15.5.6)."""
        return DavResponse(
            status=HTTPStatus.METHOD_NOT_ALLOWED, headers={"Allow": ", ".join(sorted(resource.methods()))}
        )

    @staticmethod
    def _write_lock(resource: DavResource) -> CacheLock | None:
        """Return the lock held while a resource is read again, its conditions checked and it is written or deleted,
        so that no write of another request comes between the check and this one (see CacheLock): the lock of the
        event of a calendar object, whose copies the answers of its attendees write too, or of the contact or the list
        of an address object; None for another resource."""
        if isinstance(resource, (DavCalendarObjectResource, DavAddressObjectResource)):
            return resource.lock()
        return None

    @staticmethod
    def _etag(resource: DavResource) -> str:
        """Return the entity tag of a resource whose methods() hold the method of the handler."""
        etag: DavPropValue = resource.properties(names=frozenset({DAV_GETETAG}))[DAV_GETETAG]
        if not isinstance(etag, DavText):
            raise BugException("getetag read without a text")
        return etag.value

    @staticmethod
    def _etag_if_any(resource: DavResource) -> str | None:
        """Return the entity tag of a resource, None for a collection, which has none."""
        etag: DavPropValue | None = resource.properties(names=frozenset({DAV_GETETAG})).get(DAV_GETETAG)
        return etag.value if isinstance(etag, DavText) else None

    @staticmethod
    def _schedule_tag(resource: DavResource) -> str | None:
        """Return the schedule tag of a scheduling object (RFC 6638 section 3.2.10), None for another resource."""
        schedule_tag: DavPropValue | None = resource.properties(names=frozenset({CALDAV_SCHEDULE_TAG})).get(
            CALDAV_SCHEDULE_TAG
        )
        return schedule_tag.value if isinstance(schedule_tag, DavText) else None

    @staticmethod
    def _check_conditions(request: DavRequest, etag: str | None, schedule_tag: str | None = None) -> None:
        """Refuse a write whose If-Match or If-None-Match header fails against the entity tag of the resource, None
        when it does not exist (RFC 9110 sections 13.1.1 and 13.1.2): a client changes only the version it read. An
        If-Schedule-Tag-Match header fails against the schedule tag of a scheduling object, and on any other resource
        (RFC 6638 section 3.2.10): the client changes the version it read but for the answers applied since. An
        If-Match naming a version of a scheduling object read before such answers stands for its schedule tag, for
        the clients without one (see DavTag.carries_schedule_tag).

        :raises RequestException: ERROR_DAV_PRECONDITION_FAILED, answered 412
        """
        if_schedule_tag_match: str | None = request.headers.get("if-schedule-tag-match")
        if if_schedule_tag_match is not None and not DavHandler._matches(
            header=if_schedule_tag_match, etag=schedule_tag, weak=False
        ):
            raise RequestException(error=err.ERROR_DAV_PRECONDITION_FAILED)
        if_match: str | None = request.headers.get("if-match")
        if (
            if_match is not None
            and not DavHandler._matches(header=if_match, etag=etag, weak=False)
            and not DavTag.carries_schedule_tag(header=if_match, schedule_tag=schedule_tag)
        ):
            raise RequestException(error=err.ERROR_DAV_PRECONDITION_FAILED)
        if_none_match: str | None = request.headers.get("if-none-match")
        if if_none_match is not None and DavHandler._matches(header=if_none_match, etag=etag, weak=True):
            raise RequestException(error=err.ERROR_DAV_PRECONDITION_FAILED)

    @staticmethod
    def _matches(header: str, etag: str | None, weak: bool) -> bool:
        """Return whether the entity tags of a condition header, or "*", name the resource. A weak tag ("W/" prefix)
        matches only in a weak comparison, the one of If-None-Match (RFC 9110 section 8.8.3.2)."""
        if etag is None:
            return False
        tags: list[str] = [tag.strip() for tag in header.split(",")]
        if "*" in tags:
            return True
        if weak:
            tags = [tag.removeprefix("W/") for tag in tags]
        return etag in tags
