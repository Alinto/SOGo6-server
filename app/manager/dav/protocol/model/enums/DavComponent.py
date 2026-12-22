from __future__ import annotations

from enum import Enum


class DavComponent(Enum):
    """
    Calendar components a calendar holds and a calendar-query filters (RFC 4791 sections 5.2.3 and 9.7.1), and the
    busy time requests a scheduling outbox receives (RFC 6638 section 5).
    """

    VEVENT = "VEVENT"
    VTODO = "VTODO"
    VFREEBUSY = "VFREEBUSY"
