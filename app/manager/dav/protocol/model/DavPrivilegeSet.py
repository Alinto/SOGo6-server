from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavPrivilege import DavPrivilege


@dataclass(frozen=True)
class DavPrivilegeSet:
    """Value of the current-user-privilege-set property (RFC 3744 section 5.4): the privileges of the user on the
    resource."""

    privileges: tuple[DavPrivilege, ...]
