from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavPropertyUpdate import DavPropertyUpdate


@dataclass(frozen=True)
class ProppatchRequest:
    """Instructions of a PROPPATCH request, in the order of its body, which is the order they are processed in (RFC
    4918 section 9.2)."""

    updates: tuple[DavPropertyUpdate, ...]
