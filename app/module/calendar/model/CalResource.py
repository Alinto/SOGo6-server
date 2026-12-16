from __future__ import annotations

from dataclasses import dataclass

from app.module.calendar.CalendarConst import RESOURCE_DEFAULT_ACL_LEVEL


@dataclass(frozen=True)
class CalResource:
    """
    A resource (room, car, projector...) invited to an event as an attendee.

    The interface finds the resources among the attendees (user sources) and gives them to the calendar
    module, which books them: a resource accepts by itself when it is free (see ResourceBookingEngine).
    """
    # Owner uid of the resource's personal calendar (its user source uid, not always its address)
    uid: str
    # Address of the resource, as it appears in the attendee list
    email: str
    # Display name (cn)
    name: str = ""
    # Maximum simultaneous bookings: 0 no limit; N > 0 refused once N bookings overlap (cannot be forced);
    # -1 a conflict at the first overlapping booking, that the organizer can force
    max_bookings: int = 0
    # Share level given to "anyone" (<default>) when the resource's personal calendar is created
    default_acl: str = RESOURCE_DEFAULT_ACL_LEVEL

    @property
    def email_key(self) -> str:
        """Lowercased address, to match attendees whatever the case."""
        return self.email.lower()
