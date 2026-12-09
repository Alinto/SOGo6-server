from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass, field

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavName import DavName
    from app.manager.dav.protocol.model.DavProps import DavProps
    from app.utils.errors import E


@dataclass(frozen=True)
class ProppatchRequest:
    """Body of a PROPPATCH request (RFC 4918 section 9.2): the properties it sets and removes, its instructions applied
    in their order, and the properties whose value it holds is not one of theirs, by name with their error."""

    props: DavProps
    refused: dict[DavName, E] = field(default_factory=dict)
