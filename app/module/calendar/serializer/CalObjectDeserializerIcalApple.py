from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from app.module.calendar.serializer.CalObjectDeserializerIcal import CalObjectDeserializerIcal

if TYPE_CHECKING:
    from app.module.calendar.model.CalAttendee import CalAttendee
    from app.module.calendar.model.CalEvent import CalEvent


class CalObjectDeserializerIcalApple(CalObjectDeserializerIcal):
    """Deserializes the objects Apple Calendar writes, which rewrites the parameters of the attendees of the copy of an
    attendee."""

    def _keep_rewritten_by_attendee(self, stored: CalEvent, written: CalEvent) -> None:
        """Give back to a component of the copy of an attendee the CUTYPE and the RSVP of its attendees: Apple Calendar
        answers with CUTYPE=UNKNOWN and without RSVP. The other parameters are taken, the answer of the user among
        them.

        :param stored: The component replaced, or the series for a new occurrence
        :type stored: CalEvent
        :param written: The component Apple Calendar writes, changed in place
        :type written: CalEvent
        """
        attendees: list[CalAttendee] = []
        for attendee in written.attendees:
            kept: CalAttendee | None = stored.attendee_for(attendee.email)
            attendees.append(
                attendee
                if kept is None
                else replace(attendee, cutype=kept.cutype, cutype_explicit=kept.cutype_explicit, rsvp=kept.rsvp)
            )
        written.attendees = attendees
