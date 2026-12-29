from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from app.module.calendar.imip.ImipFiles import ImipFiles
from app.module.calendar.imip.ImipMessage import ImipMessage
from app.module.calendar.imip.ImipMethod import ImipMethod
from app.module.calendar.model.CalAttachment import CalAttachment
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.ScheduleAgent import ScheduleAgent
from app.manager.storage.ClientStorage import ClientStorage
from app.module.calendar.imip.ImipFile import ImipFile
from app.module.calendar.serializer.CalEventProposalSerializerIcal import CalEventProposalSerializerIcal
from app.module.calendar.serializer.CalEventSerializerIcal import CalEventSerializerIcal
from app.module.calendar.serializer.CalEventsRemovalSerializerIcal import CalEventsRemovalSerializerIcal
from app.module.calendar.serializer.CalEventsSerializerIcal import CalEventsSerializerIcal
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_calendar
from app.utils.strings import same_address

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime

    from app.config.settings.DomainSettings import CalendarContactSettingsObj
    from app.module.calendar.source.CalendarSource import CalendarSource
    from app.module.calendar.source.CalendarSources import CalendarSources
    from app.module.calendar.model.CalAttendee import CalAttendee
    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.model.CalEventFile import CalEventFile
    from app.module.calendar.model.CalendarUser import CalendarUser

_events_serializer: CalEventsSerializerIcal = CalEventsSerializerIcal(CalEventSerializerIcal())


class ImipBuilder:
    """Builds outgoing iMIP email payloads from CalEvent objects (RFC 6047).

    A message goes only to the calendar users whose SCHEDULE-AGENT leaves the scheduling to the server, and never
    carries this parameter (RFC 6638 section 7.1). A REQUEST carries the whole object of the event and its files,
    read in the calendars and the storage of the calendar module, which builds it (ModuleCalendar.build_imip_requests);
    the other messages have none.
    """

    def __init__(self, storage: ClientStorage, sources: CalendarSources) -> None:
        """``storage`` holds the bytes of the files of the events, ``sources`` the calendars they are read in."""
        self._storage: ClientStorage = storage
        self._sources: CalendarSources = sources

    def build_request(
        self,
        calendar_user: CalendarUser,
        event_key: str,
        domain_settings: CalendarContactSettingsObj,
        exclude_emails: Iterable[str] | None = None,
    ) -> list[ImipMessage]:
        """Build the REQUEST its organizer sends for an event created, revised or whose files changed: the whole
        object read again, its series and its detached occurrences, or the occurrences of an invitation to some only
        (see _components). Each attendee the server schedules gets one message with the components it attends
        (RFC 5546 section 3.2.2.1), carrying the files the domain of the user lets it attach (see _files), cited as
        cid:<Content-ID> (RFC 6047 section 5.1), and asking a reply of each attendee who has not answered (see
        _asking_replies). None when someone else organizes the event: an attendee storing or editing an invitation
        never sends it in the name of its organizer; nor while its client moves it between two calendars of its
        organizer (see CalendarSources.reaches_copies): its attendees hold it.

        :param calendar_user: The user writing the event and the owner of its calendar
        :type calendar_user: CalendarUser
        :param event_key: The key of the event written, or of one of its components
        :type event_key: str
        :param domain_settings: The calendar settings of the domain of the user
        :type domain_settings: CalendarContactSettingsObj
        :param exclude_emails: Addresses never sent the message, as the resources, which answer by themselves and get
            no email; they stay among the attendees of the components
        :type exclude_emails: Iterable[str] | None
        :return: One message per set of components attended, none without an attendee the server schedules
        :rtype: list[ImipMessage]
        """
        events: list[CalEvent] = self._components(calendar_user=calendar_user, event_key=event_key)
        if not events:
            return []
        series: CalEvent = next((event for event in events if event.recurrence_id is None), events[0])
        if not series.organizer or not calendar_user.organizes(series):
            return []
        if not self._sources.reaches_copies(calendar_user, series):
            return []
        attended: dict[str, list[int]] = {}
        for index, event in enumerate(events):
            for recipient in ImipBuilder._recipients(event, exclude_emails):
                attended.setdefault(recipient, []).append(index)
        if not attended:
            return []
        files: ImipFiles = self._files(events=events, domain_settings=domain_settings)
        recipients_of: dict[tuple[int, ...], list[str]] = {}
        for recipient, indexes in attended.items():
            recipients_of.setdefault(tuple(indexes), []).append(recipient)
        return [
            ImipMessage(
                method=ImipMethod.REQUEST,
                event=events[indexes[0]],
                from_email=series.organizer.email,
                to_emails=recipients,
                ical_content=_events_serializer.build_imip(
                    [
                        ImipBuilder._with_cid_attachments(
                            ImipBuilder._asking_replies(events[i].without_schedule_agent()), files
                        )
                        for i in indexes
                    ],
                    "REQUEST",
                ),
                files=files,
            )
            for indexes, recipients in recipients_of.items()
        ]

    @staticmethod
    def build_cancel(event: CalEvent, exclude_emails: Iterable[str] | None = None) -> ImipMessage | None:
        """Build a METHOD:CANCEL message addressed to the attendees the server schedules.

        Sent when an organizer deletes an event that has attendees.
        exclude_emails are never addressed (resources: they answer by themselves and get no email).
        Returns None if the event has no organizer or no attendee the server schedules.
        """
        if not event.organizer:
            return None
        recipients: list[str] = ImipBuilder._recipients(event, exclude_emails)
        if not recipients:
            return None
        ical = _events_serializer.build_imip([event.without_schedule_agent()], "CANCEL")
        return ImipMessage(
            method=ImipMethod.CANCEL,
            event=event,
            from_email=event.organizer.email,
            to_emails=recipients,
            ical_content=ical,
        )

    @staticmethod
    def build_removal_cancels(
        components: list[tuple[CalEvent, CalEvent]], exclude_emails: Iterable[str] | None = None
    ) -> list[ImipMessage]:
        """Build the METHOD:CANCEL of the attendees the organizer took off components, the ones the server schedules
        (RFC 6638 section 3.2.1.2, RFC 5546 section 3.2.5): each one gets a single message with the components it was
        taken off, each written listing the attendees taken off it without STATUS (see CalEventsRemovalSerializerIcal),
        as the REQUEST of an object (see build_request).

        :param components: Each component before the writing with the one its organizer wrote: (stored, written)
        :type components: list[tuple[CalEvent, CalEvent]]
        :param exclude_emails: Addresses never sent the message, as the resources (see build_request)
        :type exclude_emails: Iterable[str] | None
        :return: One message per set of components taken off, none when no attendee was taken off
        :rtype: list[ImipMessage]
        """
        taken: list[tuple[CalEvent, str]] = []
        for stored, written in components:
            kept: set[str] = {attendee.email.lower() for attendee in written.attendees}
            removed: list[CalAttendee] = [a for a in stored.attendees if a.email.lower() not in kept]
            if removed and written.organizer is not None:
                taken.append((dataclasses.replace(written, attendees=removed), written.organizer.email))
        taken_off: dict[str, list[int]] = {}
        for index, (event, _) in enumerate(taken):
            for recipient in ImipBuilder._recipients(event, exclude_emails):
                taken_off.setdefault(recipient, []).append(index)
        recipients_of: dict[tuple[int, ...], list[str]] = {}
        for recipient, indexes in taken_off.items():
            recipients_of.setdefault(tuple(indexes), []).append(recipient)
        return [
            ImipMessage(
                method=ImipMethod.CANCEL,
                event=taken[indexes[0]][0],
                from_email=taken[indexes[0]][1],
                to_emails=recipients,
                ical_content=CalEventsRemovalSerializerIcal().serialize(
                    [taken[index][0].without_schedule_agent() for index in indexes]
                ),
            )
            for indexes, recipients in recipients_of.items()
        ]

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
        if event.is_organized_by(owner_mail):
            return None
        replying_attendee = event.attendee_for(owner_mail)
        if replying_attendee is None:
            return None
        reply_event: CalEvent = dataclasses.replace(event, attendees=[replying_attendee])
        ical = _events_serializer.build_imip([reply_event.without_schedule_agent()], "REPLY")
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
                if same_address(attendee.email, owner_mail)
                else attendee
                for attendee in event.attendees
            ],
        )
        return ImipBuilder.build_reply(declined, calendar_user)

    @staticmethod
    def build_proposal(event: CalEvent, calendar_user: CalendarUser) -> ImipMessage | None:
        """Build the METHOD:COUNTER of the start the owner of the copy proposes (RFC 5546 section 3.2.7): the event
        moved to it (see CalEvent.moved_to), at the revision it answers, with the owner as its only attendee and its
        answer, and its current time for Outlook (see CalEventProposalSerializerIcal).
        None on the conditions of build_reply, without a start proposed, or for one whose end would pass 9999.

        :param event: The copy of the attendee, its proposal on its line.
        :param calendar_user: The acting user and the calendar owner (the invitee).
        :return: The iMIP COUNTER message, or None.
        """
        reply: ImipMessage | None = ImipBuilder.build_reply(event, calendar_user)
        proposed: datetime | None = event.proposed_start_for(calendar_user.owner.mail)
        if reply is None or proposed is None:
            return None
        try:
            counter_event: CalEvent = reply.event.moved_to(proposed)
        except OverflowError:
            logger_calendar.warning("No COUNTER for uid=%s: the time proposed ends after 9999", event.uid)
            return None
        return ImipMessage(
            method=ImipMethod.COUNTER,
            event=counter_event,
            from_email=reply.from_email,
            to_emails=reply.to_emails,
            ical_content=CalEventProposalSerializerIcal(
                date_start=event.require_date_start, date_end=event.date_end
            ).serialize(counter_event.without_schedule_agent()),
        )

    @staticmethod
    def build_proposal_decline(event: CalEvent, attendee_email: str) -> ImipMessage | None:
        """Build the METHOD:DECLINECOUNTER of the organizer declining the time attendee_email proposed (RFC 5546
        section 3.2.8): the event as it stands, with that attendee only. None without organizer, for an attendee not
        invited, the organizer itself, or one its own client schedules (SCHEDULE-AGENT, as for build_request).

        :param event: The event of the organizer.
        :param attendee_email: The attendee whose proposal is declined.
        :return: The iMIP DECLINECOUNTER message, or None.
        """
        attendee: CalAttendee | None = event.attendee_for(attendee_email)
        if (
            event.organizer is None
            or attendee is None
            or attendee.email == event.organizer.email
            or attendee.schedule_agent != ScheduleAgent.SERVER
        ):
            return None
        declined: CalEvent = dataclasses.replace(event, attendees=[attendee])
        return ImipMessage(
            method=ImipMethod.DECLINECOUNTER,
            event=declined,
            from_email=event.organizer.email,
            to_emails=[attendee.email],
            ical_content=_events_serializer.build_imip([declined.without_schedule_agent()], "DECLINECOUNTER"),
        )

    def _components(self, calendar_user: CalendarUser, event_key: str) -> list[CalEvent]:
        """Return the components of the object of an event, its series first. None when it is no longer found: the
        event is written already, its invitation is not sent rather than the write failing."""
        try:
            source: CalendarSource
            event: CalEvent
            source, event = self._sources.require_event(calendar_user.owner.uid, event_key)
        except RequestException as ex:
            logger_calendar.error("Invitation of event %s not built: %s", event_key, ex)
            return []
        series: CalEvent | None = source.get_master_event_by_uid(event.require_uid)
        return ([series] if series is not None else []) + source.get_all_occurrences_by_uid(event.require_uid)

    def _files(self, events: list[CalEvent], domain_settings: CalendarContactSettingsObj) -> ImipFiles:
        """Return the files a REQUEST attaches and the ones it only names, as the domain allows: none when it turns
        them off (SOGO_D_CALENDAR_INVITATION_FILES_ENABLED), within its size limit in MB otherwise, 0 being no limit
        (SOGO_D_CALENDAR_INVITATION_FILES_SIZE_LIMIT_MB; see CalEvent.files_within). The files are the same on every
        component: read on one the attendees are invited to, a series having none when only an occurrence invites. A
        file no longer stored, or that the storage fails to read, is only named, the invitation going all the same.
        Each is cited as cid:<key>@<domain of the organizer>."""
        if not domain_settings.SOGO_D_CALENDAR_INVITATION_FILES_ENABLED:
            return ImipFiles()
        invited: CalEvent = next((event for event in events if event.attendees), events[0])
        limit: int = domain_settings.SOGO_D_CALENDAR_INVITATION_FILES_SIZE_LIMIT_MB
        within: list[CalEventFile] = invited.files_within(limit * 1024 * 1024 if limit else None)
        left_out: list[CalEventFile] = [file for file in invited.files if file not in within]
        domain: str = invited.organizer.email.rsplit("@", 1)[-1] if invited.organizer is not None else ""
        attached: list[ImipFile] = []
        for file in within:
            try:
                payload: tuple[bytes, str] | None = self._storage.load(ClientStorage.make_reference(file.key))
            except Exception as exc:  # pylint: disable=broad-exception-caught
                # The event is written already: its invitation goes without the file
                logger_calendar.error(
                    "File %s of event %s not read for its invitation: %s", file.key, invited.uid, exc
                )
                payload = None
            if payload is None:
                logger_calendar.warning("File %s of event %s left out of its invitation", file.key, invited.uid)
                left_out.append(file)
                continue
            attached.append(ImipFile(file=file, data=payload[0], content_id=f"{file.key}@{domain}"))
        return ImipFiles(attached=attached, left_out=left_out)

    @staticmethod
    def _with_cid_attachments(event: CalEvent, files: ImipFiles) -> CalEvent:
        """Return a copy of a component with an ATTACH:cid: for each file its mail attaches (RFC 6047 section 5.1)."""
        return dataclasses.replace(
            event,
            attachments=[
                *event.attachments,
                *(
                    CalAttachment(
                        url=f"cid:{attached.content_id}",
                        filename=attached.file.filename,
                        mime_type=attached.file.mime_type,
                        size=attached.file.size,
                    )
                    for attached in files.attached
                ),
            ],
        )

    @staticmethod
    def _asking_replies(event: CalEvent) -> CalEvent:
        """Return a copy of a component asking a reply (RSVP=TRUE, RFC 5545 section 3.2.17) of each attendee who has
        not answered. Apple Calendar writes no RSVP, and Outlook files an invitation without it but sends no reply."""
        return dataclasses.replace(
            event,
            attendees=[
                dataclasses.replace(attendee, rsvp=True) if attendee.status == AttendeeStatus.NEEDS_ACTION else attendee
                for attendee in event.attendees
            ],
        )

    @staticmethod
    def _recipients(event: CalEvent, exclude_emails: Iterable[str] | None = None) -> list[str]:
        """Return the addresses of the attendees the server schedules, but the organizer, who some clients list
        among the attendees, and the addresses excluded (compared without case)."""
        organizer: str | None = event.organizer.email if event.organizer else None
        excluded: set[str] = {email.lower() for email in exclude_emails or ()}
        return [
            attendee.email
            for attendee in event.attendees
            if attendee.schedule_agent == ScheduleAgent.SERVER
            and attendee.email != organizer
            and attendee.email.lower() not in excluded
        ]
