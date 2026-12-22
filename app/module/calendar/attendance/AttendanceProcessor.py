from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_calendar
from app.utils.strings import lower_addresses

if TYPE_CHECKING:
    from app.module.calendar.model.CalAttendee import CalAttendee
    from app.module.calendar.model.CalendarUser import CalendarUser
    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.source.CalendarSource import CalendarSource


class AttendanceProcessor:
    """Applies an attendee participation status on a stored event.

    Shared by every path through which a response can reach a calendar - a user answering their own
    invitation, or an inbound iMIP REPLY - so they resolve the target occurrence, arbitrate the
    revision and propagate identically. Callers keep what is specific to them: permission checks
    for a direct answer, organizer and sender validation for iMIP.
    """

    @staticmethod
    def drop_proposal(
        source: CalendarSource, event: CalEvent, attendee_email: str, recurrence_id: datetime | None = None,
        declined_at: datetime | None = None,
    ) -> CalEvent | None:
        """Remove the start attendee_email proposes on the targeted event, its answer kept, and mirror it to the local
        copies: the organizer declines it (iTIP DECLINECOUNTER, RFC 5546 section 3.2.8).

        :param source: Source holding the event.
        :param event: Master event of the series, or the standalone event.
        :param attendee_email: Address of the attendee whose proposal is removed.
        :param recurrence_id: When set, target that detached occurrence; the series when it is not detached.
        :param declined_at: When the decline was issued, the DTSTAMP of a DECLINECOUNTER received or the time the
            organizer declines: one issued before the last answer of the attendee declines an older proposal, and
            removes nothing. Recorded as the date of that answer, so that a message of the attendee issued before the
            decline, its COUNTER opened late, is out of order.
        :return: The targeted event, or None when there is nothing to remove.
        :raises RequestException: ERROR_CALENDAR_NOT_ATTENDEE when attendee_email is absent from the event.
        """
        target: CalEvent = event
        if recurrence_id is not None:
            target = source.get_event_by_recurrence_id(event.require_uid, recurrence_id) or event
        attendee: CalAttendee | None = target.attendee_for(attendee_email)
        if attendee is None:
            raise RequestException(error=err.ERROR_CALENDAR_NOT_ATTENDEE)
        if attendee.proposed_date_start is None:
            return None
        if declined_at is not None and attendee.reply_dtstamp is not None and declined_at < attendee.reply_dtstamp:
            logger_calendar.info(
                "Decline of an older proposal for uid=%s attendee=%s - ignored", target.uid, attendee_email
            )
            return None
        attendee.proposed_date_start = None
        if declined_at is not None:
            attendee.reply_dtstamp = declined_at
        source.update_event_or_fail(target, "removing a proposed time")
        source.propagate_partstat_to_copies(event=target, attendee_email=attendee_email, status=attendee.status)
        return target

    @staticmethod
    def keep_answers(calendar_user: CalendarUser, stored: list[CalEvent], events: list[CalEvent]) -> None:
        """Give back to each component written the answers of its attendees but the owner of the calendar, as the
        server recorded them: a client writing on a version read before them has not read the answers arrived since
        (RFC 6638 section 3.2.10.1). A component is compared with the stored one of its key, which a detached
        occurrence of a series moved keeps at its slot moved as much, else of its RECURRENCE-ID, or the series for a
        new occurrence; an attendee the client adds keeps the answer written.

        :param calendar_user: The user writing the components and the owner of their calendar
        :type calendar_user: CalendarUser
        :param stored: The stored components, the series first
        :type stored: list[CalEvent]
        :param events: The components written, changed in place
        :type events: list[CalEvent]
        """
        owner: frozenset[str] = lower_addresses(calendar_user.owner.mail, *calendar_user.owner.extra_mail)
        by_key: dict[str | None, CalEvent] = {component.key: component for component in stored}
        by_slot: dict[datetime | None, CalEvent] = {component.recurrence_id: component for component in stored}
        for event in events:
            replaced: CalEvent = by_key.get(event.key) or by_slot.get(event.recurrence_id, stored[0])
            for attendee in event.attendees:
                kept: CalAttendee | None = replaced.attendee_for(attendee.email)
                if kept is not None and attendee.email.lower() not in owner:
                    attendee.status = kept.status

    @staticmethod
    def declined_by_removal(calendar_user: CalendarUser, event: CalEvent) -> bool:
        """Return whether removing an event declines it: an invitation of another organizer the owner of the calendar
        has not declined yet (RFC 6638 section 3.2.2.4). Whatever the SCHEDULE-AGENT of the organizer on the copy: a
        client handling its own scheduling, as Outlook does, still has its answer read by the organizer."""
        answer: AttendeeStatus | None = event.attendance_status_for(calendar_user.owner.mail)
        return (
            event.organizer is not None
            and not calendar_user.organizes(event)
            and answer is not None
            and answer != AttendeeStatus.DECLINED
        )

    @staticmethod
    def require_proposal(event: CalEvent, attendee_email: str) -> CalAttendee:
        """Return the attendee proposing a start for the event (iTIP COUNTER, RFC 5546 section 3.2.7).

        :raises RequestException: ERROR_CALENDAR_NOT_ATTENDEE when attendee_email is not invited;
            ERROR_CALENDAR_NO_PROPOSAL when it proposes nothing.
        """
        proposing: CalAttendee | None = event.attendee_for(attendee_email)
        if proposing is None:
            raise RequestException(error=err.ERROR_CALENDAR_NOT_ATTENDEE)
        if proposing.proposed_date_start is None:
            raise RequestException(error=err.ERROR_CALENDAR_NO_PROPOSAL)
        return proposing

    @staticmethod
    def decline_proposal(source: CalendarSource, event: CalEvent, proposing: CalAttendee) -> CalEvent:
        """Decline the start an attendee proposes for an event its organizer holds (iTIP DECLINECOUNTER, RFC 5546
        section 3.2.8): the proposal is removed, the answer of the attendee kept, the decline dated as its last answer
        (see drop_proposal).

        :raises RequestException: ERROR_CALENDAR_NO_PROPOSAL when there is nothing to remove;
            ERROR_CALENDAR_ATTENDANCE_UPDATE_FAILED on an unexpected error.
        """
        try:
            # Never before the last answer of the attendee, which its clock may date ahead of the server's
            now: datetime = datetime.now(timezone.utc)
            declined_at: datetime = max(now, proposing.reply_dtstamp) if proposing.reply_dtstamp else now
            declined: CalEvent | None = AttendanceProcessor.drop_proposal(
                source=source, event=event, attendee_email=proposing.email, declined_at=declined_at
            )
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Unexpected error declining the time proposed for event %s", event.key)
            raise RequestException(error=err.ERROR_CALENDAR_ATTENDANCE_UPDATE_FAILED) from exc
        if declined is None:
            raise RequestException(error=err.ERROR_CALENDAR_NO_PROPOSAL)
        return declined

    @staticmethod
    def accepted_proposal(event: CalEvent, proposing: CalAttendee) -> CalEvent:
        """Return the event moved to the start an attendee proposes, as an update moving it (see CalEvent.moved_to),
        its attendees copied for the update to write.

        :raises RequestException: ERROR_CALENDAR_NO_PROPOSAL when it proposes the start of the event already, which
            moves nothing; ERROR_CALENDAR_JSON_PARSE_FAILED when the event would end after 9999.
        """
        proposed: datetime | None = proposing.proposed_date_start
        if proposed is None or proposed == event.date_start:
            raise RequestException(error=err.ERROR_CALENDAR_NO_PROPOSAL)
        try:
            moved: CalEvent = event.moved_to(proposed)
        except OverflowError as exc:
            raise RequestException(error=err.ERROR_CALENDAR_JSON_PARSE_FAILED) from exc
        return replace(moved, attendees=[replace(attendee) for attendee in event.attendees])

    @staticmethod
    def apply_response(
        source: CalendarSource,
        event: CalEvent,
        attendee_email: str,
        status: AttendeeStatus,
        incoming_sequence: int,
        incoming_dtstamp: datetime,
        recurrence_id: datetime | None = None,
        proposed_date_start: datetime | None = None,
    ) -> CalEvent | None:
        """Set attendee_email's PARTSTAT on the targeted event and mirror it to the local copies.

        Writes nothing when the status and the start proposed are already current: they are the
        only fields touched here, so a no-op write would move the ETag and trigger a pointless
        resynchronization on every CalDAV client. A refused response leaves no trace at all - in
        particular it never detaches the occurrence it targeted.

        :param source: Source holding the event, used for the occurrence lookup and the writes.
        :param event: Master event of the series, or the standalone event.
        :param attendee_email: Address of the attendee whose status is being set.
        :param status: The participation status to apply.
        :param incoming_sequence: Revision the response answers. A strictly older one is refused.
            Always known: a direct answer carries the revision the user was shown, and an iMIP
            message omitting SEQUENCE is answering revision 0 by RFC 5545 §3.8.7.4.
        :param incoming_dtstamp: Emission time of the response, stated by the caller: the DTSTAMP
            of the scheduling message, or the current time for an answer being made directly.
            Orders successive responses from one attendee (RFC 5546 §2.1.5): one not newer than the
            last applied response is refused as delivered out of order or replayed.
        :param recurrence_id: When set, target that single occurrence, detaching it if needed.
        :param proposed_date_start: The start the attendee proposes with the response (iTIP COUNTER), None for
            none: it replaces the one of the previous response, and is never given to the occurrences of a series.
        :return: The targeted event, or None when the response was refused as obsolete - answering
            a superseded revision, or older than a response already applied.
        :raises RequestException: ERROR_CALENDAR_NOT_ATTENDEE when attendee_email is absent from the
            event - answering for an event one was not invited to is reported, never silently kept.
        :raises RequestException: ERROR_CALENDAR_OCCURRENCE_NOT_FOUND when recurrence_id names a
            slot the organizer cancelled.
        """
        # Detaching writes a row and adds an EXDATE on the master, so every gate below runs first: a
        # response that ends up refused must leave the stored series untouched. Until the occurrence
        # exists, the master carries the revision and the attendee list it would inherit, so it is
        # what the gates read.
        target: CalEvent = event
        if recurrence_id is not None:
            existing: CalEvent | None = source.get_event_by_recurrence_id(event.require_uid, recurrence_id)
            if existing is not None:
                target = existing
            elif recurrence_id in (event.recurrence_exceptions or []):
                # An EXDATE with no live override row means the organizer cancelled that single
                # slot. Materializing an occurrence for it would resurrect the cancelled instance,
                # since overrides take precedence over EXDATE in expansion.
                raise RequestException(error=err.ERROR_CALENDAR_OCCURRENCE_NOT_FOUND)

        if not target.accepts_revision(incoming_sequence):
            logger_calendar.info(
                "Obsolete attendance response for uid=%s attendee=%s (local seq=%d > incoming seq=%d) - ignored",
                target.uid, attendee_email, target.sequence, incoming_sequence,
            )
            return None

        # RFC 5546 §2.1.5: successive responses from one attendee are ordered by SEQUENCE then
        # DTSTAMP, against the couple recorded with their last applied response. A REPLY never
        # increments SEQUENCE, so DTSTAMP is what separates two answers to the same revision -
        # without this gate, mail delivered out of order would settle on the older answer.
        prior: CalAttendee | None = target.attendee_for(attendee_email)
        if prior is not None and prior.reply_dtstamp is not None:
            prior_sequence: int = prior.reply_sequence or 0
            if incoming_sequence < prior_sequence or (
                incoming_sequence == prior_sequence and incoming_dtstamp <= prior.reply_dtstamp
            ):
                logger_calendar.info(
                    "Out-of-order attendance response for uid=%s attendee=%s "
                    "(incoming seq=%d dtstamp=%s, last applied seq=%d dtstamp=%s) - ignored",
                    target.uid, attendee_email, incoming_sequence, incoming_dtstamp,
                    prior_sequence, prior.reply_dtstamp,
                )
                return None

        if prior is not None and prior.status == status and prior.proposed_date_start == proposed_date_start:
            return target

        if prior is None:
            raise RequestException(error=err.ERROR_CALENDAR_NOT_ATTENDEE)
        previous: AttendeeStatus = prior.status

        if recurrence_id is not None and target is event:
            target = source.get_or_create_occurrence(event, recurrence_id)

        target.set_attendance(
            email=attendee_email, status=status,
            reply_sequence=incoming_sequence, reply_dtstamp=incoming_dtstamp,
            proposed_date_start=proposed_date_start,
        )
        source.update_event_or_fail(target, "applying an attendance response")
        if target.recurrence_id is None and status != previous:
            # An answer to the series is the one of the occurrences the attendee has not answered apart
            for occurrence in source.get_all_occurrences_by_uid(target.require_uid):
                if occurrence.attendance_status_for(attendee_email) == previous:
                    occurrence.set_attendance(
                        email=attendee_email, status=status,
                        reply_sequence=incoming_sequence, reply_dtstamp=incoming_dtstamp,
                        proposed_date_start=occurrence.proposed_start_for(attendee_email),
                    )
                    source.update_event_or_fail(occurrence, "applying an attendance response to an occurrence")
        source.propagate_partstat_to_copies(event=target, attendee_email=attendee_email, status=status)
        return target
