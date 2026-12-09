from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.enums.DavComponent import DavComponent


@dataclass(frozen=True)
class DavComponentSet:
    """Value of the supported-calendar-component-set property (RFC 4791 section 5.2.3).

    ``components`` holds the calendar components a calendar holds.
    """

    components: tuple[DavComponent, ...]
