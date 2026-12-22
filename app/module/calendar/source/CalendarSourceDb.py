from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from app.module.calendar.CalendarConst import CALENDAR_OBJECT_EXTENSION
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.repository.RepositoryCalendar import RepositoryCalendar
from app.module.calendar.repository.RepositoryEvent import RepositoryEvent
from app.module.calendar.repository.RepositoryReminder import RepositoryReminder
from app.module.calendar.rrule.RecurrenceScopeProcessor import EventAction
from app.module.calendar.rrule.RruleEngine import RruleEngine
from app.module.calendar.source.CalendarSource import CalendarSource
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_calendar

if TYPE_CHECKING:
    from app.manager.db.ClientSQL import ClientSQL
    from app.module.calendar.model.CalAttendee import CalAttendee
    from app.module.calendar.model.CalCalendar import CalCalendar
    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus


class CalendarSourceDb(CalendarSource):  # pylint: disable=too-many-public-methods
    """Calendar source backed by the local database (sogo_calendars + sogo_events)."""

    def __init__(self, db: ClientSQL, calendar: CalCalendar) -> None:
        super().__init__(calendar)
        self._db: ClientSQL = db
        self._repo_calendar = RepositoryCalendar(db)
        self._repo_event = RepositoryEvent(db)
        self._repo_reminder = RepositoryReminder(db)

    def is_writable(self) -> bool:
        return True

    def save_calendar(self, calendar: CalCalendar) -> CalCalendar:
        """Insert a new calendar row and return it with id and key populated.

        If is_default=True, all other calendars of the same user are cleared.
        """
        self._calendar = self._repo_calendar.insert(calendar)
        if self._calendar.is_default:
            self._repo_calendar.clear_default(self._calendar.user_uid, self._calendar.require_id)
        return self._calendar

    def update_calendar(self, calendar: CalCalendar) -> None:
        """Persist changes to an existing calendar row.

        If is_default=True, all other calendars of the same user are cleared.
        """
        if calendar.is_default:
            self._repo_calendar.clear_default(calendar.user_uid, calendar.require_id)
        self._repo_calendar.update(calendar)
        self._calendar = calendar

    def delete_calendar(self) -> None:
        """Soft-delete all events and their reminders, then hard-delete the calendar row."""
        event_keys: list[str] = self._repo_event.find_keys(self._calendar.require_key)
        for key in event_keys:
            self._repo_reminder.delete(key)
        self._repo_event.delete_all(self._calendar.require_key)
        self._repo_calendar.delete(self._calendar.require_id)

    def _fetch_events(
        self,
        start: datetime,
        end: datetime,
        search: str | None = None,
        object_names: list[str] | None = None,
    ) -> list[CalEvent]:
        """Query non-deleted VEVENT components overlapping [start, end], of the given objects only."""
        return self._repo_event.find_by_calendar(
            self._calendar.require_key, start, end, search, object_names=object_names
        )

    def _fetch_tasks(
        self,
        start: datetime,
        end: datetime,
        search: str | None = None,
        object_names: list[str] | None = None,
    ) -> list[CalEvent]:
        """Query non-deleted VTODO components overlapping [start, end], of the given objects only."""
        return self._repo_event.find_by_calendar(
            self._calendar.require_key,
            start,
            end,
            search,
            component_type=ComponentType.TASK,
            object_names=object_names,
        )

    def get_sync_metadata(self, with_files: bool = False) -> list:
        """Return lightweight CalEventSyncMeta for all non-deleted events (for sync diff), with their files and
        organizer when asked for."""
        return self._repo_event.find_sync_metadata(self._calendar.require_key, with_files=with_files)

    def get_event(self, event_key: str) -> CalEvent | None:
        """Return a single event by its opaque key, or None if not found."""
        event = self._repo_event.find_by_key(self._calendar.require_key, event_key)
        if event is not None and self._calendar.timezone:
            event.calendar_timezone = self._calendar.timezone
        return event

    def get_master_event_by_uid(self, uid: str) -> CalEvent | None:
        """Return the master event (recurrence_id IS NULL) matching the given UID within this calendar, or None."""
        event: CalEvent | None = self._repo_event.find_master_by_uid(self._calendar.require_key, uid)
        if event is not None and self._calendar.timezone:
            event.calendar_timezone = self._calendar.timezone
        return event

    def get_events_by_keys(self, keys: list[str]) -> list[CalEvent]:
        """Return the events of this calendar of the given keys, in one query."""
        events: list[CalEvent] = self._repo_event.find_by_keys(self._calendar.require_key, keys) if keys else []
        for event in events:
            event.calendar_timezone = self._calendar.timezone
        return events

    def get_removed(self, uid: str) -> CalEvent | None:
        """Return the row of an event deleted from this calendar of the highest SEQUENCE, deleted last, or None."""
        return self._repo_event.find_removed(self._calendar.require_key, uid)

    def get_all_occurrences_by_uid(self, uid: str) -> list[CalEvent]:
        """Return the detached occurrences of the series of the given UID within this calendar."""
        return self._repo_event.find_detached_occurrences(self._calendar.require_key, uid)

    def get_event_by_recurrence_id(self, uid: str, recurrence_id: datetime) -> CalEvent | None:
        """Return the detached occurrence matching uid + recurrence_id within this calendar, or None."""
        event: CalEvent | None = self._repo_event.find_by_recurrence_id(self._calendar.require_key, uid, recurrence_id)
        if event is not None and self._calendar.timezone:
            event.calendar_timezone = self._calendar.timezone
        return event

    def get_or_create_occurrence(self, master: CalEvent, recurrence_id: datetime) -> CalEvent:
        """Return the detached occurrence for recurrence_id, creating it if needed."""
        existing: CalEvent | None = self.get_event_by_recurrence_id(master.require_uid, recurrence_id)
        if existing is not None:
            return existing
        duration: timedelta = master.duration
        occurrence: CalEvent = dataclasses.replace(
            master,
            key=None,
            db_id=None,
            # Own copies, not the master's list: replace() is shallow and a later PARTSTAT write on
            # the occurrence would otherwise mutate the master's in-memory attendees through the
            # shared objects. The start an attendee proposes for the series is not the one of the occurrence.
            attendees=[dataclasses.replace(a, proposed_date_start=None) for a in master.attendees],
            recurrence_id=recurrence_id,
            recurrence_rule=None,
            recurrence_range=None,
            date_start=recurrence_id,
            date_end=recurrence_id + duration if master.date_end is not None else None,
            # Inherit the series revision: the occurrence materializes an existing component at its
            # current revision, it is not a new one. Starting it back at 0 would make every later
            # scheduling message look newer than the instance and bypass the staleness checks.
            sequence=master.sequence,
        )
        return self.insert_event(occurrence)

    @staticmethod
    def _date_end_recurrence(event: CalEvent) -> datetime | None:
        """Return the end datetime of the last occurrence, or None for an unbounded series."""
        if event.recurrence_rule is None:
            return None
        return RruleEngine().get_max_date(event)

    def _upsert_reminder_if_relevant(self, event: CalEvent) -> None:
        """Persist reminders only if the event still has an occurrence in the future.

        Past, non-recurring events (and fully-elapsed series) cannot trigger any reminder,
        so storing rows for them only inflates the table and slows down the active-reminder
        JOIN. When the event has shifted from future to past we still delete any leftover
        rows so the upsert remains idempotent.
        """
        if event.date_start is None:
            self._repo_reminder.delete(event.require_key)
            return
        now: datetime = datetime.now(timezone.utc)
        if event.recurrence_rule is None:
            # A task without due date ends at its start
            has_future: bool = (event.date_end or event.date_start) >= now
        else:
            max_end: datetime | None = RruleEngine().get_max_date(event)
            # Unbounded series (max_end is None) always have a future occurrence.
            has_future = max_end is None or max_end >= now
        if not has_future:
            self._repo_reminder.delete(event.require_key)
            return
        self._repo_reminder.upsert(event)

    def _bump_ctag(self) -> None:
        """Increment this calendar's ctag to signal that its event collection has changed.

        CalDAV clients use the CS:getctag extension to detect changes without fetching every event.
        Called automatically by all write operations (insert, update, delete).
        """
        self._repo_calendar.increment_ctag(self._calendar.require_key)

    def _bump_ctag_of(self, calendar_key: str) -> None:
        """Increment the ctag of another calendar, whose events this source wrote."""
        self._repo_calendar.increment_ctag(calendar_key)

    def _prepare_for_persistence(self, event: CalEvent) -> None:
        """Normalize the event and resolve calendar-default reminder offsets before any write.

        Single preparation chokepoint for every persisted event (create, update, task,
        attendee copies, recurrence splits): the all-day DTEND invariant and the reminder
        offsets are guaranteed here, so callers never have to remember to apply them.
        """
        event.normalize_all_day()
        event.resolve_reminder_offsets(self._calendar.default_alarm_duration_min)

    def insert_event(self, event: CalEvent) -> CalEvent:
        """Persist a new event row, bump ctag, and return the event with id and key populated.

        If the event has recurrence_id set, it is treated as a detached occurrence:
        the master event is located by uid to validate it exists and is recurring.
        An event without object name is named after its UID; a detached occurrence takes the one of its master.
        """
        self._prepare_for_persistence(event)
        if event.object_name is None:
            event.object_name = event.require_uid + CALENDAR_OBJECT_EXTENSION
        if event.recurrence_id is not None:
            created: CalEvent = self._insert_detached_occurrence(event)
        else:
            created = self._repo_event.insert(event, self._date_end_recurrence(event))
        if self._calendar.timezone:
            created.calendar_timezone = self._calendar.timezone
        self._upsert_reminder_if_relevant(created)
        self._bump_ctag()
        return created

    def _insert_detached_occurrence(self, event: CalEvent) -> CalEvent:
        """Validate and insert a detached occurrence, linking it to its master event.

        Adds the recurrence_id to the master's EXDATE list for RFC 5545 / CalDAV
        compatibility. The RruleEngine prioritizes overrides over EXDATE, so the
        detached occurrence will still appear in expansion.
        """
        master = self._repo_event.find_master_by_uid(self._calendar.require_key, event.require_uid)
        if master is None:
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_NOT_FOUND)
        if master.recurrence_rule is None:
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_NOT_RECURRING)
        # The rows of an object share its name
        event.object_name = master.object_name
        event.recurrence_rule = None
        created = self._repo_event.insert(event)
        if self._calendar.timezone:
            created.calendar_timezone = self._calendar.timezone
        if event.recurrence_id is not None and event.recurrence_id not in (master.recurrence_exceptions or []):
            master.recurrence_exceptions = list(master.recurrence_exceptions or []) + [event.recurrence_id]
            self._repo_event.update(master, self._date_end_recurrence(master))
        return created

    def update_event(self, event: CalEvent) -> None:
        """Persist changes to an existing event row and bump the calendar ctag."""
        self._prepare_for_persistence(event)
        self._repo_event.update(event, self._date_end_recurrence(event))
        self._upsert_reminder_if_relevant(event)
        self._bump_ctag()

    def realign_detached_occurrences(self, uid: str, old_start: datetime, new_start: datetime) -> list[tuple[CalEvent, EventAction]]:
        """Realign all detached occurrences to the new master time.

        Shifts the recurrence_id (slot marker) by the master delta while preserving
        any individual time offset the user applied to this occurrence. Content (title,
        color, etc.) is untouched, but since the occurrence is rescheduled its attendee
        PARTSTAT is reset so they re-confirm (RFC 5546 2.1.4).
        Returns a list of (CalEvent, EventAction.UPDATE) for each realigned occurrence.
        """
        delta: timedelta = new_start - old_start
        detached: list[CalEvent] = self._repo_event.find_detached_occurrences(self._calendar.require_key, uid)
        touched: list[tuple[CalEvent, EventAction]] = []
        for occ in detached:
            if occ.recurrence_id is not None:
                occ.recurrence_id, occ.date_start, occ.date_end = self._compute_realigned_dates(occ, delta)
                occ.reset_attendee_responses()
            try:
                self._repo_event.update(occ, None)
                touched.append((occ, EventAction.UPDATE))
            except RequestException:
                logger_calendar.warning("Could not realign detached occurrence key=%s (uid=%s)", occ.key, uid)
        return touched

    def move_detached_slots(self, uid: str, old_start: datetime, new_start: datetime) -> None:
        """Move the recurrence_id of each detached occurrence of a series by as much as its start moved, its dates and
        the answers of its attendees kept: the writer of the series gives the times of the occurrences it keeps, and
        each one written next is a new revision only if its time changes (see RecurrenceScopeProcessor.process)."""
        delta: timedelta = new_start - old_start
        for occ in self._repo_event.find_detached_occurrences(self._calendar.require_key, uid):
            if occ.recurrence_id is None:
                continue
            occ.recurrence_id = occ.recurrence_id + delta
            try:
                self._repo_event.update(occ, None)
            except RequestException:
                logger_calendar.warning("Could not move the slot of detached occurrence key=%s (uid=%s)", occ.key, uid)

    def propagate_partstat_to_copies(  # pylint: disable=too-many-locals
        self, event: CalEvent, attendee_email: str, status: AttendeeStatus
    ) -> None:
        """Mirror a single attendee's PARTSTAT change to the matching local copies of the event.

        Called after an attendee updates their status so the organizer and other local
        attendees see the updated status immediately, without waiting for an iMIP REPLY.
        Scope is respected via the recurrence_id: accepting a single occurrence only touches
        the matching detached occurrence on other calendars, never the master series. A calendar holding the
        series without this occurrence, the one of the organizer for instance, detaches it, as the calendar of
        the answer did, when its series gives this slot. An answer to the series is also the one of the detached
        occurrences the attendee has not answered apart, which kept the answer of the series.
        The ctag of every calendar whose copy is updated is incremented, as for a write on its own source.
        """
        # The rows of the UID in the other calendars, read once: the series, with the occurrence answered or, for an
        # answer to the series, all the detached occurrences. The rows inviting the attendee only: an event of someone
        # else given the same UID is not a copy
        rows: list[CalEvent] = [
            row
            for row in self._repo_event.find_all_rows_by_uid(
                event.require_uid, exclude_calendar_key=self._calendar.require_key, recurrence_id=event.recurrence_id
            )
            if row.attendance_status_for(attendee_email) is not None
        ]
        masters: list[CalEvent] = []
        if event.recurrence_id is not None:
            masters = [row for row in rows if row.recurrence_id is None]
        other_copies: list[CalEvent] = [row for row in rows if row.recurrence_id == event.recurrence_id]
        if event.recurrence_id is None:
            for copy in list(other_copies):
                previous: AttendeeStatus | None = copy.attendance_status_for(attendee_email)
                # The start proposed changed alone: the occurrences answered with the series keep their row
                if previous == status:
                    continue
                other_copies.extend(
                    row
                    for row in rows
                    if row.recurrence_id is not None
                    and row.calendar_key == copy.calendar_key
                    and row.attendance_status_for(attendee_email) == previous
                )
        holding: set[str] = {copy.require_calendar_key for copy in other_copies}
        for master in masters:
            # A slot the series of the other calendar gives, and did not cancel
            instances: list[CalEvent] = RruleEngine().expand(
                master, event.require_recurrence_id, event.require_recurrence_id
            )
            if master.require_calendar_key in holding or event.recurrence_id not in {
                instance.recurrence_id for instance in instances
            }:
                continue
            other: CalendarSourceDb | None = self._source_of(master.require_calendar_key)
            if other is None:
                continue
            try:
                other_copies.append(other.get_or_create_occurrence(master, event.require_recurrence_id))
            except RequestException:
                logger_calendar.warning(
                    "Could not detach the occurrence answered in calendar %s (uid=%s)", master.calendar_key, event.uid
                )
        # The reply-ordering couple travels with the status: without it, a copy updated through
        # propagation would accept a later out-of-order response the origin row already refused. The start the
        # attendee proposes goes to the rows of the same slot only: the occurrences keep theirs.
        origin: CalAttendee | None = event.attendee_for(attendee_email)
        updated_calendar_keys: set[str] = set()
        for copy in other_copies:
            held: CalAttendee | None = copy.attendee_for(attendee_email)
            answer_held: CalAttendee | None = dataclasses.replace(held) if held is not None else None
            copy.set_attendance(
                email=attendee_email, status=status,
                reply_sequence=origin.reply_sequence if origin else None,
                reply_dtstamp=origin.reply_dtstamp if origin else None,
                proposed_date_start=(
                    (origin.proposed_date_start if origin else None)
                    if copy.recurrence_id == event.recurrence_id
                    else copy.proposed_start_for(attendee_email)
                ),
            )
            # A copy already holding the answer is not written again: its tag would change for nothing
            if copy.attendee_for(attendee_email) == answer_held:
                continue
            try:
                self._repo_event.update(copy, self._date_end_recurrence(copy))
                updated_calendar_keys.add(copy.require_calendar_key)
            except RequestException:
                logger_calendar.warning(
                    "Could not propagate PARTSTAT to calendar %s (uid=%s)", copy.calendar_key, event.uid
                )
        for calendar_key in sorted(updated_calendar_keys):
            self._bump_ctag_of(calendar_key)

    def _source_of(self, calendar_key: str) -> CalendarSourceDb | None:
        """Return the source of another calendar of the database, or None for a calendar deleted since, or for a
        calendar subscribed to a feed, which is read only."""
        calendar: CalCalendar | None = self._repo_calendar.find_by_key_only(calendar_key)
        if calendar is None or calendar.source_type != CalendarSourceType.LOCAL:
            return None
        return CalendarSourceDb(self._db, calendar)

    def split_event(self, uid: str, until: datetime, from_dt: datetime) -> list[tuple[CalEvent, EventAction]]:
        """Truncate a recurring series within this calendar at `until` and soft-delete future detached occurrences.

        COUNT is replaced by UNTIL because after the split the number of occurrences
        remaining in the original series changes, making COUNT semantically wrong per
        RFC 5545 §3.3.10 (COUNT and UNTIL are mutually exclusive).

        Returns a list of (CalEvent, EventAction) for every row modified or deleted:
        the master (UPDATE) followed by each soft-deleted detached occurrence (DELETE).
        """
        master: CalEvent | None = self._repo_event.find_master_by_uid(self._calendar.require_key, uid)
        if master is None or master.recurrence_rule is None:
            return []
        master.recurrence_rule.until = until
        master.recurrence_rule.count = None
        # A new RRULE is a new revision (RFC 5545 section 3.8.7.4), announced to the attendees
        master.sequence = (master.sequence or 0) + 1
        self._repo_event.update(master, RruleEngine().get_max_date(master))
        self._upsert_reminder_if_relevant(master)
        touched: list[tuple[CalEvent, EventAction]] = [(master, EventAction.UPDATE)]

        detached: list[CalEvent] = self._repo_event.find_detached_occurrences(self._calendar.require_key, uid)
        for occ in detached:
            if occ.recurrence_id is not None and occ.recurrence_id >= from_dt:
                self._repo_event.delete_by_key(self._calendar.require_key, occ.require_key)
                self._repo_reminder.delete(occ.require_key)
                touched.append((occ, EventAction.DELETE))
        if len(touched) > 1:
            logger_calendar.debug("Soft-deleted %d future detached occurrence(s) for uid=%s", len(touched) - 1, uid)
        self._bump_ctag()
        return touched

    def add_exdate(self, uid: str, dt: datetime) -> None:
        """Add dt to the master's EXDATE within this calendar to suppress a single occurrence.

        Called on the organizer's calendar directly and on each local attendee's calendar
        when an occurrence is cancelled.
        RFC 5545 §3.8.5.1: EXDATE lists datetime values excluded from RRULE expansion.
        """
        master: CalEvent | None = self._repo_event.find_master_by_uid(self._calendar.require_key, uid)
        if master is None:
            return
        if dt not in (master.recurrence_exceptions or []):
            master.recurrence_exceptions = list(master.recurrence_exceptions or []) + [dt]
            self._repo_event.update(master, self._date_end_recurrence(master))
        self._bump_ctag()

    def delete_event(self, uid: str) -> None:
        """Soft-delete an event by UID within this calendar only and bump ctag.

        Used when an attendee removes their own copy (local operation only).
        Reminders are not cleaned up here because soft-deleted events are filtered
        out by find_pending callers. Hard-delete via purge_deleted handles full cleanup.
        """
        self._repo_event.delete(self._calendar.require_key, uid)
        self._bump_ctag()


    def delete_by_key(self, key: str) -> None:
        """Soft-delete a single event row by its opaque key and bump ctag."""
        self._repo_event.delete_by_key(self._calendar.require_key, key)
        self._repo_reminder.delete(key)
        self._bump_ctag()

    def delete_occurrence(self, occurrence: CalEvent) -> None:
        """Soft-delete a detached occurrence, add its recurrence_id to the master EXDATE, and bump ctag.

        Adding to EXDATE prevents the original slot from reappearing in RRULE expansion
        after the detached row is gone.
        """
        master: CalEvent | None = self._repo_event.find_master_by_uid(self._calendar.require_key, occurrence.require_uid)
        if master is not None and occurrence.require_recurrence_id not in (master.recurrence_exceptions or []):
            master.recurrence_exceptions = list(master.recurrence_exceptions or []) + [occurrence.require_recurrence_id]
            self._repo_event.update(master, self._date_end_recurrence(master))
        self._repo_event.delete_by_key(self._calendar.require_key, occurrence.require_key)
        self._repo_reminder.delete(occurrence.require_key)
        self._bump_ctag()
