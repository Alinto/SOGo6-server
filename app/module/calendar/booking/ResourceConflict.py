from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class ResourceConflict:
    """
    A booking of a resource that prevents another booking.

    Only the slot is given, never the title nor the organizer of the conflicting event: the organizer
    may only see the resource's calendar as date and time (VIEW_DATETIME).
    """
    # Address and display name of the busy resource
    resource_email: str
    resource_name: str
    # Slot of the conflicting booking
    date_start: datetime
    date_end: datetime
    # True when the organizer may force the booking (resource with max_bookings = -1)
    forceable: bool
