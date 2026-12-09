from __future__ import annotations
from typing import TYPE_CHECKING

from app.utils.exceptions import RequestException

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavHref import DavHref
    from app.manager.dav.protocol.model.DavPrivilege import DavPrivilege
    from app.utils.errors import E


class DavPrivilegeException(RequestException):
    """A request is refused for lack of a privilege on a resource, which the response names (RFC 3744 section
    7.1.1). ``href`` names the resource, ``privilege`` the privilege lacking."""

    def __init__(self, error: E, href: DavHref, privilege: DavPrivilege) -> None:
        super().__init__(error=error)
        self.href: DavHref = href
        self.privilege: DavPrivilege = privilege
