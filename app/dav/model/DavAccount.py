from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass

if TYPE_CHECKING:
    from app.auth.User import User


@dataclass(frozen=True)
class DavAccount:
    """Account of a DAV request, as the paths of its tree name it (see DavPath).

    ``user`` is the authenticated user. ``alias`` is the part after "!" of a login "<login>!<alias>", None without
    "!": it ends the account in the paths. ``root`` is the DAV root the request went through: every path of the
    response starts with it. ``origin`` is the scheme and authority the request went through, which start the absolute
    URLs given to the client (see DavPath.url).
    """

    user: User
    alias: str | None
    root: str
    origin: str = ""
