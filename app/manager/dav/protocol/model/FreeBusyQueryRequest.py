from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass

if TYPE_CHECKING:
    from datetime import datetime


@dataclass(frozen=True)
class FreeBusyQueryRequest:
    """A free-busy-query report (RFC 4791 section 7.10): the time range of the busy time asked, in UTC, a bound None
    being open (RFC 4791 section 9.9)."""

    start: datetime | None
    end: datetime | None
