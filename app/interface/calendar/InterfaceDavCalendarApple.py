from __future__ import annotations

from typing import TYPE_CHECKING

from app.interface.calendar.InterfaceDavCalendar import InterfaceDavCalendar
from app.manager.dav.protocol.DavProtocolConst import APPLE_ICAL_CALENDAR_ORDER
from app.module.calendar.serializer.CalObjectDeserializerIcalApple import CalObjectDeserializerIcalApple

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavName import DavName
    from app.module.calendar.serializer.CalObjectDeserializerIcal import CalObjectDeserializerIcal


class InterfaceDavCalendarApple(InterfaceDavCalendar):
    """Serves the calendars to Apple Calendar, of macOS and iOS."""

    def _object_deserializer_class(self) -> type[CalObjectDeserializerIcal]:
        """Apple Calendar rewrites the CUTYPE and the RSVP of the attendees of the copy of an attendee."""
        return CalObjectDeserializerIcalApple

    def _accepted_without_being_kept(self, name: DavName) -> bool:
        """Apple Calendar writes the position of every calendar of the account (calendar-order) at each
        synchronization, and reports its refusal as an error on the account."""
        return name == APPLE_ICAL_CALENDAR_ORDER
