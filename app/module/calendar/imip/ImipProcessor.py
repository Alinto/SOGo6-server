from __future__ import annotations

# pylint: disable=raise-missing-from
import dataclasses
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from app.manager.cache.CacheLock import CacheLock
from app.module.calendar.CalendarConst import CALENDAR_EVENT_LOCK_PREFIX
from app.module.calendar.attendance.AttendanceEngine import AttendanceEngine
from app.module.calendar.imip.ImipMethod import ImipMethod
from app.module.calendar.imip.ImipParser import ImipParser
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_calendar
from app.utils.strings import lower_addresses, same_address

if TYPE_CHECKING:
    from app.auth.User import User
    from app.manager.cache.ClientRedis import ClientRedis
    from app.module.calendar.model.CalAttendee import CalAttendee
    from app.module.calendar.imip.ImipMessage import ImipMessage
    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.source.CalendarSource import CalendarSource
    from app.module.calendar.source.CalendarSources import CalendarSources


class ImipProcessor:
    """Processes incoming iMIP messages (RFC 6047) on behalf of a calendar user.

    Delegates cross-user lookups to CalendarSources and write operations to the
    CalendarSource returned by those lookups. Designed to be called by:
    - The Celery agent when it detects an iMIP email in the user's mailbox.
    - ModuleCalendar thin-wrapper methods for backward compatibility.
    """

    def __init__(self, sources: CalendarSources, cache: ClientRedis | None = None) -> None:
        """``cache`` holds the lock of an event (see CALENDAR_EVENT_LOCK_PREFIX), its copies written one message at a
        time: none without cache."""
        self._sources = sources
        self._cache: ClientRedis | None = cache

    def process(self, calendar_user: CalendarUser, ical_bytes: bytes, from_email: str) -> CalEvent | None:
        """Process an incoming iMIP message, dispatching on its iTIP method.

        Reads METHOD from the iCalendar payload and routes to the matching handler: REQUEST adds or
        updates the event, REPLY records an attendee's response, COUNTER the response with the time it
        proposes, DECLINECOUNTER removes the time the owner proposed, CANCEL removes the event. Returns
        the affected event, None for CANCEL or when the payload is not a recognized iMIP message (so the
        caller can safely hand any opened mail's calendar part here). Every handler acts on the calendar owner.
        """
        method: ImipMethod | None = ImipParser.detect_method(ical_bytes)
        if method == ImipMethod.REQUEST:
            return self.process_request(calendar_user.owner, ical_bytes, from_email)
        if method == ImipMethod.REPLY:
            return self.process_reply(calendar_user.owner, ical_bytes, from_email)
        if method == ImipMethod.CANCEL:
            self.process_cancel(calendar_user.owner, ical_bytes, from_email)
        if method == ImipMethod.COUNTER:
            return self.process_proposal(calendar_user.owner, ical_bytes, from_email)
        if method == ImipMethod.DECLINECOUNTER:
            return self.process_proposal_decline(calendar_user.owner, ical_bytes, from_email)
        return None

    @staticmethod
    def _parse_and_validate(ical_bytes: bytes, expected_method: ImipMethod) -> ImipMessage:
        """Parse a raw text/calendar payload and validate its METHOD.

        The bytes are the iCalendar object itself, not a full MIME email: unwrapping the email is the
        caller's job (the agent uses ImipParser.parse on the raw mail; the mail interface already holds
        the extracted text/calendar part). The sender address is supplied separately by the caller.

        :raises RequestException: ERROR_CALENDAR_ICS_PARSE_FAILED on parse failure.
        :raises RequestException: ERROR_CALENDAR_IMIP_INVALID_REQUEST if the METHOD does not match.
        """
        try:
            message: ImipMessage = ImipParser.parse_calendar(ical_bytes)
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Failed to parse iMIP iCalendar payload")
            raise RequestException(error=err.ERROR_CALENDAR_ICS_PARSE_FAILED) from exc
        if message.method != expected_method:
            raise RequestException(error=err.ERROR_CALENDAR_IMIP_INVALID_REQUEST)
        return message

    @staticmethod
    def _require_sender_is_organizer(event: CalEvent, from_email: str) -> None:
        """Reject an iMIP REQUEST/CANCEL whose sender is not the event's organizer.

        Only the organizer may create, update or cancel an event for an attendee (RFC 5546 §3.2 /
        RFC 6047 security considerations). For an existing event the LOCAL organizer is checked - the
        incoming message's organizer is attacker-controlled - so a forged mail opened by the victim
        cannot overwrite or delete their event by reusing its UID.
        """
        if not event.is_organized_by(from_email):
            raise RequestException(error=err.ERROR_CALENDAR_IMIP_SENDER_MISMATCH)

    @staticmethod
    def _organized_by_owner(owner: User, event: CalEvent, method: ImipMethod) -> bool:
        """Tell whether the owner organizes ``event``, under any of its addresses, and log it: the organizer that opens
        a REQUEST, a CANCEL or a DECLINECOUNTER it sent holds its event as it is, which the message never changes. A
        cancellation sent to an attendee taken off the event would delete it."""
        if not CalendarUser(user=owner, owner=owner).owner_organizes(event):
            return False
        logger_calendar.info(
            "iMIP %s for uid=%s opened by its organizer %s - ignored", method.value, event.uid, owner.mail
        )
        return True

    def _find_own_copy(self, owner: User, uid: str) -> tuple[CalendarSource, CalEvent] | None:
        """Find the copy of an event in the calendars of the owner, the attendee a message is sent to. The calendars
        shared with the owner, read after its own (CalendarSources.get_all), hold the copies of other people, which a
        message to the owner never changes: the copy of an assistant is not the one of the person it assists."""
        result: tuple[CalendarSource, CalEvent] | None = self._sources.find_by_uid(owner.uid, uid)
        if result is None or result[0].calendar.user_uid != owner.uid:
            return None
        return result

    def _removed(self, owner: User, event: CalEvent) -> bool:
        """Tell whether the owner removed its copy of a new invitation, and log it: a copy its attendee removed, or a
        cancellation removed, is not created again by a message of that revision or an older one sent before the
        removal, read again. A new revision invites the attendee again, as a message sent after the removal, an
        organizer inviting it again without a new SEQUENCE."""
        removed: CalEvent | None = max(
            (
                found
                for source in self._sources.get_all_owned(owner.uid)
                if (found := source.get_removed(event.require_uid)) is not None
            ),
            key=lambda found: found.sequence,
            default=None,
        )
        sent: datetime = event.dtstamp or datetime.now(timezone.utc)
        if removed is None or removed.updated_at is None:
            return False
        if event.sequence > removed.sequence or sent > removed.updated_at:
            return False
        logger_calendar.info("iMIP REQUEST for uid=%s removed at seq=%d - ignored", event.uid, removed.sequence)
        return True

    @staticmethod
    def _keep_answers(owner: User, held: list[CalAttendee], event: CalEvent) -> None:
        """Give back to ``event`` the answers ``held`` that a REQUEST of the same revision, opened again, carries as
        they were when it was sent: the one of the owner, given since, and the ones the message leaves at NEEDS-ACTION,
        written into the copy as the attendees answered. An answer the message carries for another attendee is
        applied."""
        addresses: frozenset[str] = lower_addresses(owner.mail, *owner.extra_mail)
        answers: dict[str, CalAttendee] = {attendee.email.lower(): attendee for attendee in held}
        event.attendees = [
            answers[line.email.lower()]
            if line.email.lower() in answers
            and (line.email.lower() in addresses or line.status == AttendeeStatus.NEEDS_ACTION)
            else line
            for line in event.attendees
        ]

    def process_reply(self, owner: User, ical_bytes: bytes, from_email: str) -> CalEvent | None:
        """Process an incoming iMIP REPLY by updating the attendee status on the local event.

        Validates that the message reached the organizer's copy and that the sender is the attendee
        it answers for, then hands the response to AttendanceEngine, which resolves the targeted
        occurrence, refuses obsolete revisions and mirrors the status to the local copies.
        Does not increment SEQUENCE - a REPLY does not alter event content (RFC 5545 §3.8.7.4).

        The From: header is taken on trust: nothing here proves the sender is who they claim. On this
        path the caller only holds the extracted text/calendar part, so no DKIM signature is available
        to check. Spoofing protection is therefore delegated to the MTA (SPF/DKIM/DMARC) upstream.

        :param owner: The calendar owner receiving the reply (the organizer).
        :param ical_bytes: Raw iCalendar bytes from the iMIP email body.
        :param from_email: Email of the replying attendee (From: header of the iMIP message).
        :return: The updated event, or None when the reply is not ours to apply - unknown event,
            not addressed to the organizer, obsolete revision, sender absent from the targeted row,
            or a slot the organizer cancelled.
        """
        return self._apply_answer(owner=owner, ical_bytes=ical_bytes, from_email=from_email, method=ImipMethod.REPLY)

    def process_proposal(self, owner: User, ical_bytes: bytes, from_email: str) -> CalEvent | None:
        """Process an incoming iMIP COUNTER (RFC 5546 section 3.2.7) as a REPLY: the answer of the attendee and the
        start it proposes, the DTSTART of the message, are recorded on the organizer's copy, which does not move until
        the organizer changes it. Same checks and return as process_reply."""
        return self._apply_answer(
            owner=owner, ical_bytes=ical_bytes, from_email=from_email, method=ImipMethod.COUNTER
        )

    def _apply_answer(self, owner: User, ical_bytes: bytes, from_email: str, method: ImipMethod) -> CalEvent | None:
        """Apply the answer of an attendee received in a REPLY, or in a COUNTER with the start it proposes (see
        process_reply), under the lock of the event: the answers of the other attendees are written into the same
        copies."""
        message: ImipMessage = self._parse_and_validate(ical_bytes, method)
        with CacheLock(self._cache, CALENDAR_EVENT_LOCK_PREFIX + message.event.require_uid):
            return self._apply_answer_to(owner=owner, message=message, from_email=from_email, method=method)

    def _apply_answer_to(
        self, owner: User, message: ImipMessage, from_email: str, method: ImipMethod
    ) -> CalEvent | None:
        """Apply the answer a REPLY or a COUNTER read carries (see _apply_answer)."""
        result: tuple[CalendarSource, CalEvent] | None = self._sources.find_by_uid(owner.uid, message.event.require_uid)
        if result is None:
            logger_calendar.info(
                "iMIP %s for unknown event uid=%s from=%s - ignored", method.value, message.event.uid, from_email
            )
            return None

        source, event = result
        if not source.is_writable():
            raise RequestException(error=err.ERROR_CALENDAR_NOT_SUPPORTED)

        # Attendee responses are recorded on the organizer's copy only. A REPLY landing in another
        # attendee's mailbox is misdirected, not hostile - drop it without raising. Logged as a
        # warning rather than an error: it is anomalous, but caused by an external sender and there
        # is nothing an operator can act on. The owner organizes under any of its addresses, an alias included.
        if not CalendarUser(user=owner, owner=owner).owner_organizes(event):
            logger_calendar.warning(
                "iMIP %s for uid=%s received by %s who is not the organizer - ignored",
                method.value, message.event.uid, owner.mail,
            )
            return None
        if method == ImipMethod.COUNTER and event.component_type == ComponentType.TASK:
            logger_calendar.info(
                "iMIP COUNTER for the task uid=%s from=%s - ignored: a task holds no time proposed",
                message.event.uid, from_email,
            )
            return None

        # Who is answering is decided from the stored guest list, never from the payload. Matching
        # SENT-BY (RFC 5545 §3.2.18) against the incoming attendee would be circular: a forged reply
        # would simply name its own delegate. Read from our copy, the delegation had to be recorded
        # by a path the organizer controls, which is what RFC 6047 §3 asks for.
        #
        # SECURITY: this still binds the response to an unverified identity. from_email comes from
        # the From: header and nothing here authenticates it, so anyone able to forge that header can
        # flip the PARTSTAT of an existing attendee on an event whose UID they know - and UIDs leak
        # through every ICS export, subscription feed and invitation. The deployment MUST reject
        # spoofed senders at the MTA; that is the only thing standing between this and impersonation.
        # The guest list that arbitrates is the one of the row the reply targets: an attendee may
        # have been invited to a single occurrence only, in which case the master never lists them.
        guest_list: CalEvent = event
        if message.event.recurrence_id is not None:
            occurrence: CalEvent | None = source.get_event_by_recurrence_id(
                event.require_uid, message.event.recurrence_id,
            )
            if occurrence is not None:
                guest_list = occurrence
        answering: list[CalAttendee] = [
            att
            for att in guest_list.attendees
            if same_address(from_email, att.email) or same_address(from_email, att.sent_by)
        ]
        if len(answering) != 1:
            raise RequestException(error=err.ERROR_CALENDAR_IMIP_REPLY_SENDER_MISMATCH)

        # RFC 5546 §3.2.3 constrains a REPLY to one ATTENDEE, but clients routinely echo the
        # organizer or the whole guest list, so only the sender's own answer is read out of it.
        replier: CalAttendee | None = message.event.attendee_for(answering[0].email)
        if replier is None:
            raise RequestException(error=err.ERROR_CALENDAR_IMIP_REPLY_SENDER_MISMATCH)

        # TODO: handle delegation. RFC 5546 §3.2.2.3 has the delegator reply PARTSTAT=DELEGATED with
        # DELEGATED-TO plus a new ATTENDEE for the delegate; only the PARTSTAT is applied here, so the
        # delegate is never added to the stored guest list and the reply they must send in turn finds
        # no match. Deserialization already carries delegated_to, and storing it is also what would
        # let a delegate's SENT-BY be recognised on the next reply.
        try:
            return AttendanceEngine.apply_response(
                source=source,
                event=event,
                attendee_email=replier.email,
                status=replier.status,
                recurrence_id=message.event.recurrence_id,
                # An omitted SEQUENCE reaches us as 0, which is what RFC 5545 §3.8.7.4 says it
                # means: the reply answers revision 0. Against a stored revision it is stale like
                # any other, and refusing it is what keeps the guard from being sidestepped by
                # simply leaving the property out.
                incoming_sequence=message.event.sequence,
                # DTSTAMP is mandatory but clients break; a message omitting it counts as
                # received now rather than being refused.
                incoming_dtstamp=message.event.dtstamp or datetime.now(timezone.utc),
                proposed_date_start=message.event.date_start if method == ImipMethod.COUNTER else None,
            )
        except RequestException as exc:
            # Not ours to apply - the sender is absent from the row actually targeted, or the slot
            # was cancelled by the organizer. Same drop-without-raising policy as the checks above.
            if exc.error in (err.ERROR_CALENDAR_NOT_ATTENDEE, err.ERROR_CALENDAR_OCCURRENCE_NOT_FOUND):
                logger_calendar.warning(
                    "iMIP %s for uid=%s from %s refused (%s) - ignored",
                    method.value, message.event.uid, from_email, exc.error.c,
                )
                return None
            raise
        except Exception as exc:
            logger_calendar.exception(
                "Unexpected error applying iMIP reply for event uid=%s", message.event.uid,
            )
            raise RequestException(error=err.ERROR_CALENDAR_ATTENDANCE_UPDATE_FAILED) from exc

    def process_request(self, owner: User, ical_bytes: bytes, from_email: str) -> CalEvent | None:
        """Process an incoming iMIP REQUEST, adding or updating the event in the owner's calendar.

        When the event already exists (matched by UID in the calendars of the owner), its mutable content fields are
        updated; a REQUEST of the revision held, opened again, keeps the answers given since (see _keep_answers).
        When it does not exist, it is inserted into the owner's default calendar.
        Called when an attendee's mailbox receives an invitation or update. Ignored when the owner organizes the
        event, opening the invitation it sent: its event is neither rewritten nor, deleted since, created again.

        The detached occurrences the message carries with its series are written after it, unless the series held
        is newer than the one of the message (RFC 5546 section 3.2.2.1): read alone, the series would show them at
        their former time.

        :param owner: The attendee (calendar owner) receiving the invitation.
        :param ical_bytes: Raw iCalendar bytes from the iMIP email body.
        :param from_email: Sender (From: header); must match the event organizer or the message is rejected.
        :return: The created or updated event, None when the owner organizes it or removed its copy of that revision.
        """
        message: ImipMessage = self._parse_and_validate(ical_bytes, ImipMethod.REQUEST)
        # The answers of the other attendees are written into the same copy
        with CacheLock(self._cache, CALENDAR_EVENT_LOCK_PREFIX + message.event.require_uid):
            event: CalEvent | None = self._apply_request(owner=owner, event=message.event, from_email=from_email)
            if event is not None and event.accepts_revision(message.event.sequence):
                for occurrence in message.occurrences:
                    self._apply_request(
                        owner=owner,
                        event=occurrence,
                        from_email=from_email,
                        with_series=message.event.recurrence_id is None,
                    )
        return event

    def _apply_request(
        self, owner: User, event: CalEvent, from_email: str, with_series: bool = False
    ) -> CalEvent | None:
        """Add or update one component of a REQUEST in the calendars of its attendee, a series, a single event or an
        occurrence. An occurrence that comes ``with_series``, not detached yet, is as current as that series, applied
        before: it is compared with the occurrence already detached only.

        :return: The created or updated event, the one held when the component is stale, or None when the owner
            organizes it or removed its copy of that revision
        """
        result: tuple[CalendarSource, CalEvent] | None = self._find_own_copy(owner, event.require_uid)

        if result is not None:
            source, existing = result
            if not source.is_writable():
                raise RequestException(error=err.ERROR_CALENDAR_NOT_SUPPORTED)
            # Only the existing event's organizer may update it (the incoming organizer is untrusted).
            self._require_sender_is_organizer(existing, from_email)
            if self._organized_by_owner(owner=owner, event=existing, method=ImipMethod.REQUEST):
                return None
            # A REQUEST carrying RECURRENCE-ID updates one instance: it must land on the detached
            # occurrence, never on the master - its component has no RRULE and single-instance
            # dates, so applying it to the master would collapse the whole series.
            target: CalEvent = existing
            if event.recurrence_id is not None:
                occurrence: CalEvent | None = source.get_event_by_recurrence_id(
                    existing.require_uid, event.recurrence_id,
                )
                if occurrence is not None:
                    target = occurrence
            # Reject stale updates (RFC 5546 §3.2.2): ignore if the incoming SEQUENCE is lower
            if not (with_series and target is existing) and not target.accepts_revision(event.sequence):
                logger_calendar.info(
                    "Stale iMIP REQUEST for uid=%s (local seq=%d > incoming seq=%d) - ignored",
                    event.uid, target.sequence, event.sequence,
                )
                return target
            if event.recurrence_id is not None and target is existing:
                target = source.get_or_create_occurrence(existing, event.recurrence_id)
            held: list[CalAttendee] = list(target.attendees)
            same_revision: bool = event.sequence == target.sequence
            # Apply shared content only: each user keeps their own reminders, conference data and TRANSP
            target.apply_organizer_content(event)
            if same_revision:
                ImipProcessor._keep_answers(owner=owner, held=held, event=target)
            return source.update_event_or_fail(target, "processing iMIP request")

        # New invitation: the sender must be the organizer it claims in the payload.
        self._require_sender_is_organizer(event, from_email)
        if self._organized_by_owner(owner=owner, event=event, method=ImipMethod.REQUEST) or self._removed(owner, event):
            return None
        # Event not in the owner's calendars - insert into the default calendar
        default_source: CalendarSource | None = self._sources.get_default(owner.uid)
        if default_source is None:
            raise RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
        try:
            # Strip the reminders of the organizer before inserting its copy, which keeps its TRANSP until the
            # attendee changes it
            attendee_event: CalEvent = dataclasses.replace(
                event, reminders=[], calendar_key=default_source.calendar.key
            )
            return default_source.insert_event(attendee_event)
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception(
                "Unexpected error inserting iMIP REQUEST event uid=%s from=%s",
                event.uid, from_email,
            )
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_INSERT_FAILED) from exc

    def process_cancel(self, owner: User, ical_bytes: bytes, from_email: str) -> None:
        """Process an incoming iMIP CANCEL, removing the event from the owner's calendar.

        For a full cancellation (no RECURRENCE-ID), soft-deletes the event series.
        For a partial cancellation (RECURRENCE-ID present), adds the date to EXDATE on the
        master event rather than looking for a detached occurrence row that may not exist.
        Silently ignores CANCELs for events not found in the owner's calendars, or that the owner organizes.

        :param owner: The attendee (calendar owner) receiving the cancellation.
        :param ical_bytes: Raw iCalendar bytes from the iMIP email body.
        :param from_email: Sender (From: header); must match the event organizer or the message is rejected.
        """
        message: ImipMessage = self._parse_and_validate(ical_bytes, ImipMethod.CANCEL)
        result: tuple[CalendarSource, CalEvent] | None = self._find_own_copy(owner, message.event.require_uid)

        if result is None:
            logger_calendar.info(
                "iMIP CANCEL for unknown event uid=%s from=%s - ignored", message.event.uid, from_email
            )
            return

        source, master = result
        if not source.is_writable():
            raise RequestException(error=err.ERROR_CALENDAR_NOT_SUPPORTED)
        # Only the existing event's organizer may cancel it (the incoming organizer is untrusted).
        self._require_sender_is_organizer(master, from_email)
        if self._organized_by_owner(owner=owner, event=master, method=ImipMethod.CANCEL):
            return

        try:
            if message.event.recurrence_id is not None:
                # Partial cancel: mark the slot as an exception on the master RRULE
                if message.event.recurrence_id not in (master.recurrence_exceptions or []):
                    master.recurrence_exceptions = list(master.recurrence_exceptions or []) + [message.event.recurrence_id]
                    source.update_event(master)
            else:
                # The copy removed keeps the revision of the cancellation: an invitation of an older one, read after,
                # does not create it again (see _removed)
                if message.event.sequence > master.sequence:
                    master.sequence = message.event.sequence
                    source.update_event(master)
                source.delete_event(master.require_uid)
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception(
                "Unexpected error processing iMIP cancel for event uid=%s", message.event.uid,
            )
            raise RequestException(error=err.ERROR_UNKOWN) from exc

    def process_proposal_decline(self, owner: User, ical_bytes: bytes, from_email: str) -> CalEvent | None:
        """Process an incoming iMIP DECLINECOUNTER (RFC 5546 section 3.2.8): the organizer declines the time the owner
        proposed, removed from its copy, its answer kept. Ignored for an event not found in the owner's calendars, the
        ones shared with it holding the copies of other people (see _find_own_copy), or that the owner organizes.

        :param owner: The attendee (calendar owner) whose proposal is declined.
        :param ical_bytes: Raw iCalendar bytes from the iMIP email body.
        :param from_email: Sender (From: header); must match the event organizer or the message is rejected.
        :return: The event or occurrence updated, or None for an unknown event, one the owner organizes, or nothing to
            remove.
        """
        message: ImipMessage = self._parse_and_validate(ical_bytes, ImipMethod.DECLINECOUNTER)
        # The answer kept is written into the copies of the event, as the answers of the other attendees
        with CacheLock(self._cache, CALENDAR_EVENT_LOCK_PREFIX + message.event.require_uid):
            result: tuple[CalendarSource, CalEvent] | None = self._find_own_copy(owner, message.event.require_uid)
            if result is None:
                logger_calendar.info(
                    "iMIP DECLINECOUNTER for unknown event uid=%s from=%s - ignored", message.event.uid, from_email
                )
                return None
            source, event = result
            if not source.is_writable():
                raise RequestException(error=err.ERROR_CALENDAR_NOT_SUPPORTED)
            # Only the organizer of the copy declines a proposal (the incoming organizer is untrusted)
            self._require_sender_is_organizer(event, from_email)
            if self._organized_by_owner(owner=owner, event=event, method=ImipMethod.DECLINECOUNTER):
                return None
            return AttendanceEngine.drop_proposal(
                source=source,
                event=event,
                attendee_email=owner.mail,
                recurrence_id=message.event.recurrence_id,
                declined_at=message.event.dtstamp,
            )
