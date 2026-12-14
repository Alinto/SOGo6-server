from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.enums.DavCollation import DavCollation
    from app.manager.dav.protocol.model.enums.DavMatchType import DavMatchType


@dataclass(frozen=True)
class DavTextMatch:
    """A text-match of a filter (RFC 6352 section 10.5.4): the text looked for in a value, where, with which collation,
    and whether the condition is met when the text is not found (negate-condition)."""

    text: str
    match_type: DavMatchType
    collation: DavCollation
    negate: bool = False
