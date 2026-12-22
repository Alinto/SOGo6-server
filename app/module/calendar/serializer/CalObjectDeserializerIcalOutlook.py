from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from app.module.calendar.serializer.CalObjectDeserializerIcal import CalObjectDeserializerIcal

if TYPE_CHECKING:
    from datetime import datetime

    from app.module.calendar.model.CalAttendee import CalAttendee
    from app.module.calendar.model.CalEvent import CalEvent


class CalObjectDeserializerIcalOutlook(CalObjectDeserializerIcal):
    """Deserializes the objects Outlook writes through CalDav Synchronizer, which rewrites the copy of an attendee."""

    def _keep_rewritten_by_attendee(self, stored: CalEvent, written: CalEvent) -> None:
        """Give back to a component of the copy of an attendee what Outlook rewrites when the user answers: it answers
        again for the organizer among the attendees and writes it a second time as chair, sets SCHEDULE-AGENT=CLIENT
        on every attendee, writes the address of the user as its name, a priority, the Windows name of the time zone at
        the same instants, and the text of the invitation or cancellation mail it received as description. The line of
        the organizer among the attendees, the line of every other attendee stored but its answer, the priority, the
        time zone and the description are the stored ones, an attendee written twice is kept once and one left out is
        given back: the answer of the user is taken, and a change of the answer of another attendee is still refused by
        the calendar module.

        :param stored: The component replaced, or the series for a new occurrence
        :type stored: CalEvent
        :param written: The component Outlook writes, changed in place
        :type written: CalEvent
        """
        organizer: str = stored.organizer.email if stored.organizer is not None else ""
        attendees: list[CalAttendee] = []
        seen: set[str] = set()
        for attendee in written.attendees:
            if attendee.email in seen:
                continue
            seen.add(attendee.email)
            kept: CalAttendee | None = stored.attendee_for(attendee.email)
            if attendee.email == organizer:
                attendees.extend([kept] if kept is not None else [])
            elif kept is not None:
                # Outlook never writes the start an attendee proposes: a new answer replaces the one proposed
                proposed: datetime | None = kept.proposed_date_start if attendee.status == kept.status else None
                attendees.append(replace(kept, status=attendee.status, proposed_date_start=proposed))
            else:
                attendees.append(attendee)
        # CalDav Synchronizer may leave out an attendee of the invitation, which an attendee does not take off
        attendees.extend(kept for kept in stored.attendees if kept.email not in seen)
        written.attendees = attendees
        written.priority = stored.priority
        written.timezone = stored.timezone
        written.description = stored.description
