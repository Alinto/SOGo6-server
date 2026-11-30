from __future__ import annotations
from typing import TYPE_CHECKING

from app.dav.handler.DavGetHandler import DavGetHandler

if TYPE_CHECKING:
    from app.dav.DavAuthenticator import DavAuthenticator


class DavHeadHandler(DavGetHandler):
    """Answer HEAD like GET (RFC 9110 section 9.3.2): the WSGI layer drops the body and keeps the headers. Without
    this handler, a HEAD would go to DavNotAllowedHandler and be answered 405."""

    def __init__(self, authenticator: DavAuthenticator) -> None:
        super().__init__(authenticator=authenticator, method="HEAD")
