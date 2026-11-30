from __future__ import annotations
from typing import TYPE_CHECKING, final

from abc import ABC, abstractmethod
from http import HTTPStatus

from app.dav.model.DavResponse import DavResponse
from app.service import sogo_cache

if TYPE_CHECKING:
    from app.dav.DavAuthenticator import DavAuthenticator
    from app.dav.model.DavContext import DavContext
    from app.dav.model.DavRequest import DavRequest
    from app.dav.resource.DavResource import DavResource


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
        # Never closed: the client of sogo_cache() is shared by every request of the worker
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
