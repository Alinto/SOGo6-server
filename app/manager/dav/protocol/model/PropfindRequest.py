from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass

from app.manager.dav.protocol.model.enums.PropfindKind import PropfindKind

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavName import DavName


@dataclass(frozen=True)
class PropfindRequest:
    """Properties asked by a PROPFIND request.

    ``props`` holds the names of the properties listed by a prop element, or of the
    extra properties listed by the include element of an allprop.
    """

    kind: PropfindKind
    props: tuple[DavName, ...] = ()
