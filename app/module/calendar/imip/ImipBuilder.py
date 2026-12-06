from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from app.module.calendar.imip.ImipMessage import ImipMessage
from app.module.calendar.imip.ImipMethod import ImipMethod
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.ScheduleAgent import ScheduleAgent
from app.module.calendar.serializer.CalEventSerializerIcal import CalEventSerializerIcal

if TYPE_CHECKING:
    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.model.CalendarUser import CalendarUser

_serializer: CalEventSerializerIcal = CalEventSerializerIcal()


class ImipBuilder:
    """Builds outgoing iMIP email payloads from CalEvent objects (RFC 6047).

    A message goes only to the calendar users whose SCHEDULE-AGENT leaves the scheduling to the server, and never
    carries this parameter (RFC 6638 section 7.1).
    """

    @staticmethod
    def build_request(event: CalEvent, calendar_user: CalendarUser) -> ImipMessage | None:
        """Build a METHOD:REQUEST message addressed to the attendees the server schedules.

        Sent when an organizer creates or updates an event with attendees.
        Returns None if the event has no organizer or no attendee the server schedules, or if someone else organizes
        it: an attendee storing or editing an invitation never sends it in the name of its organizer.
        """
        if not event.organizer or not calendar_user.organizes(event):
            return None
        recipients: list[str] = ImipBuilder._recipients(event)
        if not recipients:
            return None
        ical = _serializer.build_imip(event.without_schedule_agent(), "REQUEST")
        return ImipMessage(
            method=ImipMethod.REQUEST,
            event=event,
            from_email=event.organizer.email,
            to_emails=recipients,
            ical_content=ical,
        )

    @staticmethod
    def build_cancel(event: CalEvent) -> ImipMessage | None:
        """Build a METHOD:CANCEL message addressed to the attendees the server schedules.

        Sent when an organizer deletes an event that has attendees.
        Returns None if the event has no organizer or no attendee the server schedules.
        """
        if not event.organizer:
            return None
        recipients: list[str] = ImipBuilder._recipients(event)
        if not recipients:
            return None
        ical = _serializer.build_imip(event.without_schedule_agent(), "CANCEL")
        return ImipMessage(
            method=ImipMethod.CANCEL,
            event=event,
            from_email=event.organizer.email,
            to_emails=recipients,
            ical_content=ical,
        )

    @staticmethod
    def build_reply(event: CalEvent, calendar_user: CalendarUser) -> ImipMessage | None:
        """Build a METHOD:REPLY on behalf of the invited party.

        The responding attendee is the calendar owner, not necessarily the connected user: on a
        delegated calendar the owner is the invitee while ``user`` is the delegate acting for them.
        Locates the attendee whose email matches the owner, then produces a REPLY VCALENDAR containing
        only that attendee (RFC 5546 §3.2.3). Returns None if the event has no organizer, if the client of the
        attendee sends its replies itself (SCHEDULE-AGENT of the organizer), or if the owner is not listed as an
        attendee.

        :param event: The event being responded to.
        :param calendar_user: The acting user and the calendar owner (the invitee).
        :return: The iMIP REPLY message, or None if the owner is not an attendee or its client replies itself.
        """
        if not event.organizer or event.organizer.schedule_agent != ScheduleAgent.SERVER:
            return None
        owner_mail: str = calendar_user.owner.mail
        # The organizer does not reply to their own event (RFC 5546): there is no one to notify.
        if event.organizer.email == owner_mail:
            return None
        replying_attendee = event.attendee_for(owner_mail)
        if replying_attendee is None:
            return None
        reply_event: CalEvent = dataclasses.replace(event, attendees=[replying_attendee])
        ical = _serializer.build_imip(reply_event.without_schedule_agent(), "REPLY")
        return ImipMessage(
            method=ImipMethod.REPLY,
            event=reply_event,
            from_email=owner_mail,
            to_emails=[event.organizer.email],
            ical_content=ical,
        )

    @staticmethod
    def build_decline(event: CalEvent, calendar_user: CalendarUser) -> ImipMessage | None:
        """Build the METHOD:REPLY declining an event its attendee removes from its calendar (RFC 6638 section
        3.2.2.4), on the conditions of build_reply."""
        owner_mail: str = calendar_user.owner.mail
        declined: CalEvent = dataclasses.replace(
            event,
            attendees=[
                dataclasses.replace(attendee, status=AttendeeStatus.DECLINED)
                if attendee.email == owner_mail
                else attendee
                for attendee in event.attendees
            ],
        )
        return ImipBuilder.build_reply(declined, calendar_user)

    @staticmethod
    def _recipients(event: CalEvent) -> list[str]:
        """Return the addresses of the attendees the server schedules, but the organizer, who some clients list
        among the attendees."""
        organizer: str | None = event.organizer.email if event.organizer else None
        return [
            attendee.email
            for attendee in event.attendees
            if attendee.schedule_agent == ScheduleAgent.SERVER and attendee.email != organizer
        ]
