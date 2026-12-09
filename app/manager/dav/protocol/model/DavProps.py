from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass, field

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavName import DavName
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue


@dataclass(frozen=True)
class DavProps:
    """Properties of a resource, by name (RFC 4918 section 4): the ones a resource has, or the
    changes a PROPPATCH asks, ``values`` being the properties set and ``removed`` the names of the ones removed."""

    values: dict[DavName, DavPropValue] = field(default_factory=dict)
    removed: frozenset[DavName] = frozenset()
