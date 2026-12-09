from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavName import DavName


@dataclass(frozen=True)
class DavPrivilege:
    """A privilege on a resource (RFC 3744 section 3), written in a privilege element.

    ``name`` is the name of the privilege, as DAV:read.
    """

    name: DavName
