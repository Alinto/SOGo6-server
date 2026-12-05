from __future__ import annotations
from typing import TYPE_CHECKING

from app.utils.exceptions import RequestException

if TYPE_CHECKING:
    from app.utils.errors import E


class DavPrivilegeException(RequestException):
    """A request is refused for lack of a privilege on a resource, which the response names (RFC 3744 section
    7.1.1). ``href`` is the path of the resource, ``privilege`` the name of the privilege in Clark notation."""

    def __init__(self, error: E, href: str, privilege: str) -> None:
        super().__init__(error=error)
        self.href: str = href
        self.privilege: str = privilege
