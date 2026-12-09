from __future__ import annotations

from enum import Enum


class DavComponent(Enum):
    """
    Calendar components a calendar holds and a calendar-query filters (RFC 4791 sections 5.2.3 and 9.7.1).
    """

    VEVENT = "VEVENT"
    VTODO = "VTODO"
