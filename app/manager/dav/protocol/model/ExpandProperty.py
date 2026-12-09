from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavName import DavName


@dataclass(frozen=True)
class ExpandProperty:
    """A property asked by an expand-property report (RFC 3253 section 3.8): its name and, for a
    property holding hrefs, the properties asked of the resources they name, an empty tuple to answer the hrefs."""

    name: DavName
    properties: tuple[ExpandProperty, ...] = ()
