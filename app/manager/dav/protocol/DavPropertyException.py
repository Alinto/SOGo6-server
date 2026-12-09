from __future__ import annotations
from typing import TYPE_CHECKING

from app.utils.exceptions import RequestException

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavName import DavName
    from app.utils.errors import E


class DavPropertyException(RequestException):
    """A PROPPATCH is refused. ``refused`` maps the name of each property refused to its error;
    the other properties of the request are not written either (RFC 4918 section 9.2). The error of the exception is
    the one of the first property refused."""

    def __init__(self, refused: dict[DavName, E]) -> None:
        super().__init__(error=next(iter(refused.values())))
        self.refused: dict[DavName, E] = refused
