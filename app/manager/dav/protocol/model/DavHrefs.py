from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavHref import DavHref


@dataclass(frozen=True)
class DavHrefs:
    """Value of a property referencing resources, as calendar-home-set or calendar-user-address-set."""

    hrefs: tuple[DavHref, ...]
