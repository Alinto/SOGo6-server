from __future__ import annotations

from enum import Enum


class ImipMethod(str, Enum):
    """iTIP method values used in iMIP email delivery (RFC 5546 §1.4)."""
    REQUEST = "REQUEST"
    REPLY = "REPLY"
    CANCEL = "CANCEL"
    # An attendee proposes another time (RFC 5546 section 3.2.7)
    COUNTER = "COUNTER"
    # The organizer declines the time an attendee proposed (RFC 5546 section 3.2.8)
    DECLINECOUNTER = "DECLINECOUNTER"
