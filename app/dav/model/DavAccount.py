from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass, field

from app.auth.User import ModuleAccess

if TYPE_CHECKING:
    from app.auth.User import User


@dataclass(frozen=True)
class DavAccount:
    """Account of a DAV request, as the paths of its tree name it (see DavPath).

    ``user`` is the authenticated user. ``alias`` is the part after "!" of a login "<login>!<alias>", None without
    "!": it ends the account in the paths. ``root`` is the DAV root the request went through: every path of the
    response starts with it. ``origin`` is the scheme and authority the request went through, which start the absolute
    URLs given to the client (see DavPath.url). ``access`` is the access of the user to the modules, the ones of its
    domain its user source does not refuse it (see DavAuthenticator): its tree has no calendar without
    ``access.calendar``, no address book without ``access.contact``.
    """

    user: User
    alias: str | None
    root: str
    origin: str = ""
    access: ModuleAccess = field(default_factory=ModuleAccess)
