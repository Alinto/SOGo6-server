from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta
from enum import Enum
from typing import TYPE_CHECKING

from app.module.calendar.CalendarConst import MAX_EVENT_ICS_OCCURRENCES, REJECT_ATTENDEE_CONTENT_CHANGE
from app.module.calendar.model.CalAttendeeAnswer import CalAttendeeAnswer
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.rrule.RruleEngine import RruleEngine
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_calendar
from app.utils.maths.sogo_hash import generate_uuid
from app.utils.strings import same_address

if TYPE_CHECKING:
    from app.module.calendar.model.CalAttendee import CalAttendee
    from app.module.calendar.source.CalendarSource import CalendarSource


class EventAction(Enum):
    """Indicates what happened to an individual event row."""
    INSERT = "insert"
    UPDATE = "update"
    DELETE = "delete"


@dataclasses.dataclass
class ScopeResult:
    """Result of a recurrence scope operation.

    result is the primary CalEvent the caller should return to the client.
    touched is the exhaustive list of (CalEvent, EventAction) pairs that were
    applied on the organizer's calendar, ready for blind replication to attendees.
    """
    result: CalEvent
    touched: list[tuple[CalEvent, EventAction]]
    # When the master's date_start moved, attendee calendars must realign their
    # detached occurrences. Storing the old/new start avoids including realigned
    # events in touched (their recurrence_id has shifted and wouldn't match the
    # attendee's copy for an UPDATE lookup).
    realign_from: datetime | None = None
    realign_to: datetime | None = None
    # Whether only the slots of the detached occurrences move, their writer giving their times (see
    # CalendarSource.move_detached_slots)
    keep_occurrence_times: bool = False


class RecurrenceScopeProcessor:
    """Handles recurrence scope operations for recurring events.

    When a user modifies a recurring event, three scopes are possible:

    1. **This event only** (split_occurrence) - A single occurrence is overridden by
       inserting a detached occurrence row (RFC 5545 RECURRENCE-ID without RANGE).
       The master event is untouched; the RRULE expander prefers the detached row.

    2. **This and following events** (split_series) - The original series is truncated
       just before the target date, and a new independent master is optionally created
       from that date onward. Data is duplicated: the new master carries its own RRULE
       and uid_parent_split links back to the original series for traceability.

    3. **All events** - Standard update applied directly to the event.

    All methods are static. event_update is always a fully merged CalEvent produced by
    deserialize_with_update (origin + body changes). The processor uses it directly
    for construction - no field-level detection or sentinel logic needed.
    Propagation to attendees is handled by the caller (ModuleCalendar).
    """

    @staticmethod
    def process(
        source: CalendarSource, original: CalEvent, event_update: CalEvent, keep_occurrence_times: bool = False
    ) -> ScopeResult:
        """Dispatch a recurrence-scoped update to the appropriate handler.

        Returns a ScopeResult carrying the resulting CalEvent and the full list of
        touched (CalEvent, EventAction) pairs persisted on the organizer's calendar.
        With keep_occurrence_times, for a writer giving the times of the detached occurrences it keeps, written next,
        a series moved moves only their slots, their times and answers kept (see CalendarSource.move_detached_slots).
        """
        # Branch 1: "This and following events" - split the series at recurrence_id
        if RecurrenceScopeProcessor.splits_series(original, event_update):
            if original.recurrence_rule is None:
                raise RequestException(error=err.ERROR_CALENDAR_EVENT_NOT_RECURRING)
            return RecurrenceScopeProcessor._process_split_series(source, original, event_update)

        # Branch 2: "This event only" - create a detached occurrence override
        if not original.is_detached and event_update.recurrence_id is not None:
            if original.recurrence_rule is None:
                raise RequestException(error=err.ERROR_CALENDAR_EVENT_NOT_RECURRING)
            occurrence: CalEvent = RecurrenceScopeProcessor.split_occurrence(source, original, event_update)
            return ScopeResult(result=occurrence, touched=[(occurrence, EventAction.INSERT)])

        # Branch 3: "All events" (or standalone/detached event) - standard update
        event_update.normalize_all_day()
        event_update.keep_proposals_of(original)
        # Nothing changed but the SEQUENCE: no new revision, which would make the answers to the current one
        # obsolete
        unrevised: CalEvent = dataclasses.replace(event_update, sequence=original.sequence)
        if not original.has_content_changes(unrevised):
            return ScopeResult(result=original, touched=[])
        # The reminders and the TRANSP of the organizer, and the X- properties of its client, as an alarm it dismissed,
        # are written for it alone: no new revision, nothing for the attendees
        if not original.has_revision_changes(unrevised):
            source.update_event(unrevised)
            return ScopeResult(result=unrevised, touched=[])
        event_update.sequence = (original.sequence or 0) + 1
        # A reschedule by the organizer invalidates prior replies (RFC 5546 2.1.4): reset attendee
        # PARTSTAT so the re-sent REQUEST prompts a fresh confirmation. Same-entity comparison here,
        # so no false positive from the master/occurrence date offset.
        if original.has_scheduling_changes(event_update):
            event_update.reset_attendee_responses()
        source.update_event(event_update)
        touched: list[tuple[CalEvent, EventAction]] = [(event_update, EventAction.UPDATE)]

        # If the master's start time moved, realign all detached occurrences
        realign_from: datetime | None = None
        realign_to: datetime | None = None
        if (
            not original.is_detached
            and original.date_start is not None
            and event_update.date_start is not None
            and original.date_start != event_update.date_start
        ):
            if keep_occurrence_times:
                source.move_detached_slots(
                    uid=event_update.require_uid, old_start=original.date_start, new_start=event_update.date_start
                )
            else:
                source.realign_detached_occurrences(
                    uid=event_update.require_uid, old_start=original.date_start, new_start=event_update.date_start,
                )
            realign_from = original.date_start
            realign_to = event_update.date_start
        return ScopeResult(
            result=event_update,
            touched=touched,
            realign_from=realign_from,
            realign_to=realign_to,
            keep_occurrence_times=keep_occurrence_times,
        )

    @staticmethod
    def splits_series(original: CalEvent, event_update: CalEvent) -> bool:
        """Return whether an update targets "this and following events" of a series, which process splits."""
        return (
            not original.is_detached
            and event_update.recurrence_id is not None
            and event_update.recurrence_range == "THISANDFUTURE"
        )

    @staticmethod
    def process_delete(source: CalendarSource, event: CalEvent) -> ScopeResult:
        """Dispatch a recurrence-scoped deletion and return the touched row.

        A detached occurrence is removed alone (its slot is added to the master EXDATE by the
        source); any other event removes the whole series. Returns a ScopeResult with the deleted
        event ready for blind replication to attendees - the caller decides whether to propagate.
        """
        if event.recurrence_id is not None:
            source.delete_occurrence(event)
        else:
            source.delete_event(event.require_uid)
        return ScopeResult(result=event, touched=[(event, EventAction.DELETE)])

    @staticmethod
    def declined_occurrences(original: CalEvent, event_update: CalEvent) -> list[datetime]:
        """Return the occurrences an attendee declines by excluding them from the series on its copy (RFC 6638 section
        3.2.2.3), as a client deleting "this occurrence": the slots an edit of the series adds to its EXDATE that are
        occurrences of the series. Another slot added stays a change of the content of the organizer. Each one declined
        is written, then copied: more than MAX_EVENT_ICS_OCCURRENCES are refused, as the components of an object."""
        series: bool = original.recurrence_rule is not None and original.recurrence_id is None
        if not series or event_update.recurrence_id is not None:
            return []
        added: list[datetime] = [
            exdate for exdate in event_update.recurrence_exceptions if exdate not in original.recurrence_exceptions
        ]
        if len(added) > MAX_EVENT_ICS_OCCURRENCES:
            raise RequestException(error=err.ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED)
        engine: RruleEngine = RruleEngine()
        return [
            exdate
            for exdate in added
            if any(occurrence.recurrence_id == exdate for occurrence in engine.expand(original, exdate, exdate))
        ]

    @staticmethod
    def attendee_answers(
        original: CalEvent, event_update: CalEvent, edited: CalEvent, attendee_email: str
    ) -> list[CalAttendeeAnswer]:
        """Return the answers an attendee writes with an edit of its copy, to record in turn: its answer, with the
        start it proposes (iTIP COUNTER), when either changes on the copy edited (see process_attendee_edit), then the
        decline of each occurrence it excludes from the series (see declined_occurrences)."""
        answers: list[CalAttendeeAnswer] = []
        status: AttendeeStatus | None = event_update.attendance_status_for(attendee_email)
        proposed: datetime | None = event_update.proposed_start_for(attendee_email)
        if status is not None and (
            status != edited.attendance_status_for(attendee_email)
            or proposed != edited.proposed_start_for(attendee_email)
        ):
            answers.append(CalAttendeeAnswer(
                status=status,
                recurrence_id=event_update.recurrence_id if original.recurrence_id is None else None,
                proposed_date_start=proposed,
            ))
        answers.extend(
            CalAttendeeAnswer(status=AttendeeStatus.DECLINED, recurrence_id=slot)
            for slot in RecurrenceScopeProcessor.declined_occurrences(original=original, event_update=event_update)
        )
        return answers

    @staticmethod
    def process_attendee_edit(
        source: CalendarSource, original: CalEvent, event_update: CalEvent, attendee_email: str,
        keep_changes: bool = False,
    ) -> CalEvent:
        """Apply a non-organizer attendee's personal-field edit to the row being edited.

        The attendee never creates structure: the personal fields land on the row event_key points to
        (the master = whole series, or an existing detached occurrence). Any organizer-content change
        is rejected, but with keep_changes, for a client that keeps the changes of the attendee in its copy: the row
        then takes them (see CalEvent.apply_content_fields), without the organizer being told, and only the change of
        an occurrence not detached yet is still rejected. When the client scopes to an occurrence of a non-detached
        series, the row's date is projected onto that slot so the occurrence date is not mistaken for a content change,
        and compared without recurrence, which an occurrence does not have, whether the edit carries the one of the
        series or none. The SEQUENCE is not organizer content, nor the answer of attendee_email and the occurrences
        it excludes from the series, which it declines (see declined_occurrences), which the caller applies. The X-
        properties, which the client of the attendee writes in its copy as the state of its alarms, are kept when the
        edit targets the row itself: the ones of an occurrence do not replace the ones of its series. The SCHEDULE-AGENT
        of the organizer, which the attendee chooses on its copy (RFC 6638 section 3.2.2.2), is kept. The EMAIL
        parameter of the attendees and of the organizer, and whether the CUTYPE was written (RFC 7986 section 6.2), are
        the way a client writes them, which another client of the attendee or the REST API does not: compared as stored,
        they are never taken from the edit, as the start the attendees propose, applied with the answer.
        """
        baseline: CalEvent = original
        compared: CalEvent = event_update
        slot: datetime | None = event_update.recurrence_id if original.recurrence_id is None else None
        if slot is not None:
            duration: timedelta = original.require_date_end - original.require_date_start
            baseline = dataclasses.replace(
                original, date_start=slot, date_end=slot + duration,
                recurrence_rule=None, recurrence_exceptions=[],
            )
            compared = dataclasses.replace(event_update, recurrence_rule=None, recurrence_exceptions=[])
        stored_answer: AttendeeStatus | None = baseline.attendance_status_for(attendee_email)
        stored_attendees: dict[str, CalAttendee] = {attendee.email: attendee for attendee in baseline.attendees}
        declined: list[datetime] = RecurrenceScopeProcessor.declined_occurrences(
            original=original, event_update=event_update
        )
        exceptions: list[datetime] = [exdate for exdate in compared.recurrence_exceptions if exdate not in declined]
        compared = dataclasses.replace(
            compared,
            sequence=baseline.sequence,
            # The time zone the dates are written in, UTC for a series in iMIP, is no change of the organizer: an
            # invitation read in a mail and written back keeps the one of the copy
            timezone=baseline.timezone,
            # The other exceptions may come in another order
            recurrence_exceptions=(
                baseline.recurrence_exceptions if set(exceptions) == set(baseline.recurrence_exceptions) else exceptions
            ),
            extra_properties=baseline.extra_properties,
            attendees=[
                dataclasses.replace(
                    attendee,
                    status=(
                        stored_answer
                        if stored_answer is not None and same_address(attendee.email, attendee_email)
                        else attendee.status
                    ),
                    cutype_explicit=stored_attendees[attendee.email].cutype_explicit,
                    email_param=stored_attendees[attendee.email].email_param,
                    # The RSVP an invitation of a mail asks, which the client of the attendee writes back
                    rsvp=stored_attendees[attendee.email].rsvp,
                    # The revision and the date of the last answer are the server's: an answer to the series applies
                    # them to the occurrences in the same writing, before the client sends them
                    reply_sequence=stored_attendees[attendee.email].reply_sequence,
                    reply_dtstamp=stored_attendees[attendee.email].reply_dtstamp,
                    proposed_date_start=stored_attendees[attendee.email].proposed_date_start,
                )
                if attendee.email in stored_attendees
                else attendee
                for attendee in event_update.attendees
            ],
            organizer=(
                dataclasses.replace(
                    compared.organizer,
                    schedule_agent=baseline.organizer.schedule_agent,
                    email_param=baseline.organizer.email_param,
                )
                if compared.organizer is not None and baseline.organizer is not None
                else compared.organizer
            ),
        )
        if baseline.has_organizer_content_changes(compared):
            if keep_changes and slot is None:
                compared.validate()
                original.apply_content_fields(compared)
            elif REJECT_ATTENDEE_CONTENT_CHANGE:
                raise RequestException(error=err.ERROR_CALENDAR_NOT_ORGANIZER)
        original.apply_personal_fields(event_update)
        if slot is None:
            original.extra_properties = event_update.extra_properties
        if original.organizer is not None and event_update.organizer is not None:
            original.organizer = dataclasses.replace(
                original.organizer, schedule_agent=event_update.organizer.schedule_agent
            )
        return source.update_event_or_fail(original, "applying attendee personal update")

    @staticmethod
    def split_occurrence(source: CalendarSource, original: CalEvent, event_update: CalEvent) -> CalEvent:
        """Create a detached occurrence that overrides a single slot of a recurring series.

        RFC 5545 §3.8.4.4: a VEVENT with RECURRENCE-ID (no RANGE) replaces exactly the
        named occurrence. The master is never modified; the RRULE expander will prefer
        this detached row over the generated slot.
        """
        recurrence_id: datetime = event_update.require_recurrence_id
        duration: timedelta = original.require_date_end - original.require_date_start

        # Use dates from event_update if they differ from the original (body provided new dates,
        # e.g. drag & drop). Otherwise default to the recurrence_id slot.
        has_new_dates: bool = event_update.date_start != original.date_start
        start: datetime = event_update.require_date_start if has_new_dates else recurrence_id
        end: datetime = event_update.require_date_end if has_new_dates else recurrence_id + duration

        # The start an attendee proposes for the series is not the one of the occurrence
        occurrence: CalEvent = dataclasses.replace(
            event_update.without_proposals(),
            key=None,
            db_id=None,
            uid=original.uid,
            recurrence_id=recurrence_id,
            recurrence_rule=None,
            recurrence_range=None,
            date_start=start,
            date_end=end,
            # The override materializes an existing series, so it carries on from the series
            # revision instead of restarting at 0 - otherwise every reply to that instance would be
            # arbitrated against 0 and no stale one could ever be refused. The bump is unconditional,
            # like the series-update branch above: any override is a new revision of that instance.
            # The PARTSTAT reset below is narrower, firing only when the slot actually moved.
            sequence=(original.sequence or 0) + 1,
        )
        occurrence.normalize_all_day()
        # Moving this occurrence off its slot reschedules it: attendees must re-confirm. Detection is
        # against the slot (recurrence_id), not the master, to avoid flagging an unmoved occurrence
        # whose date naturally differs from the series start.
        if start != recurrence_id:
            occurrence.reset_attendee_responses()
        return source.insert_event(occurrence)

    @staticmethod
    def _process_split_series(source: CalendarSource, original: CalEvent, event_update: CalEvent) -> ScopeResult:
        """Build a ScopeResult for a THISANDFUTURE split, collecting all touched events."""
        from_dt: datetime = event_update.require_recurrence_id
        until: datetime = from_dt - timedelta(seconds=1)
        touched: list[tuple[CalEvent, EventAction]] = list(source.split_event(original.require_uid, until, from_dt))
        result: CalEvent = RecurrenceScopeProcessor.split_series(source, original, event_update)
        if result.uid != original.uid:
            touched.append((result, EventAction.INSERT))
        return ScopeResult(result=result, touched=touched)

    @staticmethod
    def split_series(source: CalendarSource, original: CalEvent, event_update: CalEvent) -> CalEvent:
        """Split a recurring series at event_update.recurrence_id.

        The original series is truncated just before the target date (UNTIL = target - 1s).
        COUNT is always converted to UNTIL on both the original and new series because
        the remaining occurrence count changes after the split (RFC 5545 §3.3.10).

        If event_update carries content changes (fields differ from original), a new
        independent master is created from the split point with uid_parent_split.
        If no content changes, the series is simply truncated ("delete this and following").
        """
        from_dt: datetime = event_update.require_recurrence_id

        if not original.has_content_changes(event_update):
            return source.get_master_event_by_uid(original.require_uid) or original

        duration: timedelta = original.require_date_end - original.require_date_start

        # Anchor the new series at the occurrence date the client provided. When the client omits it,
        # the merged date_start still equals the master's, so fall back to the split slot - the new
        # series must not jump to the master's start.
        client_date_provided: bool = event_update.date_start != original.date_start
        new_start: datetime = event_update.require_date_start if client_date_provided else from_dt
        new_end: datetime = event_update.require_date_end if client_date_provided else from_dt + duration

        # The start an attendee proposed for the series cut is not one for the new series
        new_master: CalEvent = dataclasses.replace(
            event_update.without_proposals(),
            key=None,
            db_id=None,
            uid=generate_uuid(),
            # A new UID is a new object, named after it when stored
            object_name=None,
            date_start=new_start,
            date_end=new_end,
            recurrence_id=None,
            recurrence_range=None,
            sequence=0,
            uid_parent_split=original.uid,
        )
        new_master.normalize_all_day()
        # A new series starts again at revision 0: the revision answered in the series cut would have an answer to the
        # new one refused as older
        for attendee in new_master.attendees:
            attendee.reply_sequence = None
            attendee.reply_dtstamp = None

        # A reschedule (moved off the split slot, or recurrence/timezone/all-day changed) invalidates
        # prior replies on the affected occurrences (RFC 5546 2.1.4).
        rescheduled: bool = (
            new_start != from_dt
            or event_update.all_day != original.all_day
            or event_update.timezone != original.timezone
            or event_update.recurrence_rule != original.recurrence_rule
            or event_update.recurrence_exceptions != original.recurrence_exceptions
        )
        if rescheduled:
            new_master.reset_attendee_responses()

        # Convert COUNT to UNTIL on the new series, on a rule of its own. The rule of the original series counts its
        # occurrences from its start: the new series keeps the ones left, moved with it. A new rule counts from the
        # split.
        if new_master.recurrence_rule is not None and new_master.recurrence_rule.count is not None:
            unchanged: bool = event_update.recurrence_rule == original.recurrence_rule
            max_date: datetime | None = RruleEngine().get_max_date(original if unchanged else new_master)
            new_master.recurrence_rule = dataclasses.replace(
                new_master.recurrence_rule,
                until=None if max_date is None else max_date + (new_start - from_dt if unchanged else timedelta(0)),
                count=None,
            )

        created: CalEvent = source.insert_event(new_master)
        logger_calendar.info("Split series uid=%s at %s -> new master uid=%s", original.uid, from_dt, created.uid)
        return created
