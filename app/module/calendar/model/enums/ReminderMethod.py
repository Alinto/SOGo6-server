from __future__ import annotations

from enum import Enum


class ReminderMethod(Enum):
    """
    Delivery method for a calendar event reminder (RFC 5545 VALARM ACTION).
    """
    POPUP = "popup"
    EMAIL = "email"
    # ACTION:NONE (RFC 9074): an alarm that never fires, the one Apple Calendar writes when its default alarm is off
    NONE = "none"
