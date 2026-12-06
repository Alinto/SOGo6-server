from __future__ import annotations

from enum import Enum


class ScheduleAgent(Enum):
    """
    Who delivers the scheduling messages of an organizer or an attendee (RFC 6638 section 7.1 SCHEDULE-AGENT).
    """
    SERVER = "server"
    CLIENT = "client"
    NONE = "none"
