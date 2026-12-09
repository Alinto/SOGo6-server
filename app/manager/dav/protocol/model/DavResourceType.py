from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavName import DavName


@dataclass(frozen=True)
class DavResourceType:
    """Value of the resourcetype property (RFC 4918 section 15.9).

    ``types`` holds the names of the types of the resource, as DAV:collection. A
    resource that is not a collection, as a calendar object, has none.
    """

    types: tuple[DavName, ...] = ()
