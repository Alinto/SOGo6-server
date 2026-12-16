from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import replace
from http import HTTPStatus

from app.dav.DavConst import DAV_FREEBUSY_NAME
from app.dav.model.DavResponse import DavResponse
from app.service import sogo_cache
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_dav

if TYPE_CHECKING:
    from app.dav.DavAuthenticator import DavAuthenticator
    from app.dav.handler.DavGetHandler import DavGetHandler
    from app.dav.model.DavContext import DavContext
    from app.dav.model.DavRequest import DavRequest


class DavPublicHandler:
    """Answer the requests of the public path (DAV_PUBLIC_NAME), without credentials: only GET and HEAD of the busy
    time of an address, public/<address>/freebusy.ifb, that Outlook reads at its Internet free/busy address without
    signing in, as SOGo 5 served it. The domain of the address opens it (see DavAuthenticator.public_context); the
    busy time is then the one of <address>/freebusy.ifb, read by the anonymous user (see DavFreeBusyResource).

    Any other path is unknown and any other method answered 405: nothing else of the server is reached without
    credentials. Any failure is answered 404, without saying why, never 401: its challenge would have Outlook ask for
    a password.
    """

    _METHODS: tuple[str, ...] = ("GET", "HEAD")

    def __init__(self, authenticator: DavAuthenticator, get_handler: DavGetHandler) -> None:
        self._authenticator: DavAuthenticator = authenticator
        self._get_handler: DavGetHandler = get_handler

    def handle(self, request: DavRequest) -> DavResponse:
        """Return the busy time of the address of the path, or 405 with the methods served.

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for another path, an address refused, a domain closed
            or a failure of the busy time
        """
        segments: list[str] = [segment for segment in request.path.split("/") if segment]
        if len(segments) != 3 or segments[2] != DAV_FREEBUSY_NAME:
            raise RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND)
        if request.method not in DavPublicHandler._METHODS:
            return DavResponse(
                status=HTTPStatus.METHOD_NOT_ALLOWED, headers={"Allow": ", ".join(DavPublicHandler._METHODS)}
            )
        address: str = segments[1]
        try:
            # Not closed: a client of sogo_cache() gives its connection back to the worker pool after each command
            context: DavContext = self._authenticator.public_context(
                request=request, address=address, cache=sogo_cache()
            )
            return self._get_handler.process(replace(request, path=f"{address}/{DAV_FREEBUSY_NAME}"), context)
        except RequestException as ex:
            if ex.error is not err.ERROR_DAV_RESOURCE_NOT_FOUND:
                logger_dav.warning("Public busy time of %s failed: %s %s", address, ex.error.c, ex.error.m)
            raise RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND) from ex
