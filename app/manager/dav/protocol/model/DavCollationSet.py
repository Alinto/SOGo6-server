from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.enums.DavCollation import DavCollation


@dataclass(frozen=True)
class DavCollationSet:
    """Value of the supported-collation-set property (RFC 6352 section 8.3.1): the collations of the text matches the
    reports of an address book serve."""

    collations: tuple[DavCollation, ...]
