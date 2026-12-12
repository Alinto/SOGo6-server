from __future__ import annotations

from typing import TYPE_CHECKING

from app.interface.calendar.InterfaceDavCalendar import InterfaceDavCalendar
from app.module.calendar.serializer.CalObjectDeserializerIcalOutlook import CalObjectDeserializerIcalOutlook

if TYPE_CHECKING:
    from app.module.calendar.serializer.CalObjectDeserializerIcal import CalObjectDeserializerIcal


class InterfaceDavCalendarOutlook(InterfaceDavCalendar):
    """Serves the calendars to Outlook, through CalDav Synchronizer."""

    def _object_deserializer_class(self) -> type[CalObjectDeserializerIcal]:
        """Outlook rewrites the copy of an attendee: the line of the organizer, the attendees, the priority, the time
        zone and the description."""
        return CalObjectDeserializerIcalOutlook

    def _client_sends_its_replies(self) -> bool:
        """CalDav Synchronizer sends the answer of Outlook by mail, the one it gives by removing an invitation
        included."""
        return True
