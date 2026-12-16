from __future__ import annotations

from typing import TYPE_CHECKING

from app.utils.exceptions import RequestException

if TYPE_CHECKING:
    from app.module.calendar.booking.ResourceConflict import ResourceConflict
    from app.utils.errors import E


class ResourceBookingException(RequestException):
    """
    A resource of the event cannot be booked: nothing was saved.

    The error is ERROR_CALENDAR_RESOURCE_BUSY (the organizer may force) or
    ERROR_CALENDAR_RESOURCE_MAX_BOOKINGS (cannot be forced); conflicts lists the bookings in the way.
    """

    def __init__(self, error: E, conflicts: list[ResourceConflict]) -> None:
        super().__init__(error=error)
        self.conflicts: list[ResourceConflict] = conflicts
