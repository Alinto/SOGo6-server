from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavPropResponse import DavPropResponse


@dataclass(frozen=True)
class DavExpandedHrefs:
    """Value of a property holding hrefs, each one replaced by the response of the resource it names, with the
    properties an expand-property report asks of it (RFC 3253 section 3.8)."""

    responses: tuple[DavPropResponse, ...]
