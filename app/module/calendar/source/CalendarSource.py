from __future__ import annotations

import dataclasses
import unicodedata
from abc import ABC, abstractmethod
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from app.module.calendar.CalendarConst import MAX_EVENT_FETCH_DAYS, MAX_RRULE_EXPANSION_YEARS
from app.module.calendar.rrule.RecurrenceScopeProcessor import EventAction
from app.module.calendar.rrule.RruleEngine import RruleEngine
from app.utils import errors as err
from app.utils.datetime.DateTimeUtils import to_utc
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_calendar

if TYPE_CHECKING:
    from app.module.calendar.model.CalCalendar import CalCalendar
    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus

_DEFAULT_START: datetime = datetime(1970, 1, 1, tzinfo=timezone.utc)
_DEFAULT_END_SEARCH: datetime = datetime(9999, 12, 31, tzinfo=timezone.utc)

# A detached occurrence moved earlier than its slot by more than this is out of its series: the slot comes from the
# organizer, who would otherwise choose how far the series is expanded.
_MAX_SLOT_LEAD: timedelta = timedelta(days=365 * MAX_RRULE_EXPANSION_YEARS)
# The expansion truncates its last period (BYSETPOS of a week or a day, BYHOUR of the first of a month): it goes on
# for a week after the last slot compared.
_SLOT_MARGIN: timedelta = timedelta(days=7)
# Slices of a time range expanded at most to find the series having an instance in it, then the rest at once
_MAX_SLICES: int = 10
_SLICE_LENGTH: timedelta = timedelta(days=MAX_EVENT_FETCH_DAYS)
# A time range left open ends where a series stops being expanded
_EXPANSION_LENGTH: timedelta = timedelta(days=365 * MAX_RRULE_EXPANSION_YEARS)


class CalendarSource(ABC):  # pylint: disable=too-many-public-methods
    """
    Abstract base class for a calendar event source.

    Subclasses implement _fetch_events() to return raw CalEvent objects.
    This base class handles date bound defaults, UTC normalization,
    RRULE expansion and filtering.
    """

    def __init__(self, calendar: CalCalendar) -> None:
        """Initialise the source with its associated calendar and the RRULE engine."""
        self._calendar = calendar
        self._rrule_engine: RruleEngine = RruleEngine()

    @property
    def calendar(self) -> CalCalendar:
        """The calendar associated with this source."""
        return self._calendar

    def get_all_events(
        self,
        start: datetime | None = None,
        end: datetime | None = None,
        search: str | None = None,
        expand: bool = True,
        object_names: list[str] | None = None,
    ) -> list[CalEvent]:
        """Return events overlapping [start, end], sorted by date_start ASC.

        With ``expand=True`` (default): resolve bounds -> fetch -> expand recurring -> filter.
        With ``expand=False`` (export): recurring masters keep their RRULE and are returned
        as-is - no expansion, no Python date filter (the SQL fetch already bounds the range)
        so the recipient calendar can rebuild the series. The upper bound also defaults to
        ``9999-12-31`` in that mode to capture future occurrences.

        start defaults to 1970-01-01 UTC. end defaults to now UTC for an expanded query
        without search, or to 9999-12-31 for a search / raw query. Naive datetimes are UTC.

        ``object_names`` restricts the rows read to the ones of these objects, the master and the detached
        occurrences of an object sharing its name.
        """
        return self._collect(self._fetch_events, start, end, search, expand, object_names)

    @abstractmethod
    def _fetch_events(
        self,
        start: datetime,
        end: datetime,
        search: str | None = None,
        object_names: list[str] | None = None,
    ) -> list[CalEvent]:
        """Return raw CalEvent objects for the given date range, of the given objects only.

        Receives non-None UTC-aware datetimes. DB-backed sources may push the search filter
        to SQL; other sources ignore it here and rely on the base class Python filter.
        """
        raise NotImplementedError

    def get_all_tasks(
        self,
        start: datetime | None = None,
        end: datetime | None = None,
        search: str | None = None,
        expand: bool = True,
        object_names: list[str] | None = None,
    ) -> list[CalEvent]:
        """Return tasks (VTODO) overlapping [start, end], sorted by date_start ASC.

        Same resolution and filtering pipeline as :meth:`get_all_events`, applied to VTODO
        components. ``expand`` and ``object_names`` have the same meaning.
        """
        return self._collect(self._fetch_tasks, start, end, search, expand, object_names)

    def _collect(
        self,
        fetch: Callable[[datetime, datetime, str | None, list[str] | None], list[CalEvent]],
        start: datetime | None,
        end: datetime | None,
        search: str | None,
        expand: bool,
        object_names: list[str] | None,
    ) -> list[CalEvent]:
        """Shared pipeline for the listing getters: resolve bounds, fetch, optionally expand, filter, sort."""
        resolved_start: datetime = start if start is not None else _DEFAULT_START
        if end is not None:
            resolved_end: datetime = end
        elif search is not None or not expand:
            resolved_end = _DEFAULT_END_SEARCH
        else:
            resolved_end = datetime.now(timezone.utc)

        resolved_start = to_utc(resolved_start)
        resolved_end = to_utc(resolved_end)

        raw: list[CalEvent] = fetch(resolved_start, resolved_end, search, object_names)
        if expand:
            raw = self._expand_recurring(raw, resolved_start, resolved_end, fetch)
            raw = self._filter(raw, resolved_start, resolved_end, search)
        raw.sort(key=lambda e: e.date_start or _DEFAULT_START)
        self._stamp_calendar_tz(raw)
        return raw

    def _fetch_tasks(
        self,
        start: datetime,
        end: datetime,
        search: str | None = None,
        object_names: list[str] | None = None,
    ) -> list[CalEvent]:
        """Return raw VTODO CalEvent objects. Override in DB-backed sources."""
        return []

    def get_all_events_overlapping(
        self, start: datetime | None, end: datetime | None, expand: bool, object_names: list[str] | None = None
    ) -> list[CalEvent]:
        """Return the events overlapping [start, end[ as CalEvent.overlaps reads it (RFC 4791 section 9.9), a bound
        None being open. With ``expand``, their instances in the range, both bounds given; without, all the rows of
        the events having one, a series selected by its occurrences. ``object_names`` restricts them to these
        events."""
        return self._collect_overlapping(self._fetch_events, start, end, expand, object_names)

    def get_all_tasks_overlapping(
        self, start: datetime | None, end: datetime | None, expand: bool, object_names: list[str] | None = None
    ) -> list[CalEvent]:
        """Return the tasks overlapping [start, end[, as get_all_events_overlapping."""
        return self._collect_overlapping(self._fetch_tasks, start, end, expand, object_names)

    def _collect_overlapping(
        self,
        fetch: Callable[[datetime, datetime, str | None, list[str] | None], list[CalEvent]],
        start: datetime | None,
        end: datetime | None,
        expand: bool,
        object_names: list[str] | None,
    ) -> list[CalEvent]:
        """Shared pipeline of the overlapping getters. The rows still running at start are read: a single event is
        selected by its row, a series starting before the end by its instances (see _series_with_instances). The
        events selected are then read again whole: the rows of an event ending before the range belong to it too, as
        the detached occurrences a series made non-recurring keeps."""
        if expand:
            return [
                instance
                for instance in self._collect(
                    fetch=fetch, start=start, end=end, search=None, expand=True, object_names=object_names
                )
                if instance.overlaps(start=start, end=end)
            ]
        rows: dict[str, list[CalEvent]] = {}
        for row in self._collect(
            fetch=fetch, start=start, end=None, search=None, expand=False, object_names=object_names
        ):
            rows.setdefault(row.require_object_name, []).append(row)
        selected: set[str] = {
            name
            for name, event_rows in rows.items()
            if any(row.recurrence_rule is None and row.overlaps(start=start, end=end) for row in event_rows)
        }
        series: dict[str, list[CalEvent]] = {
            name: event_rows
            for name, event_rows in rows.items()
            if name not in selected
            and any(
                row.recurrence_rule is not None and (end is None or row.require_date_start < end) for row in event_rows
            )
        }
        if series:
            selected |= self._series_with_instances(fetch=fetch, series=series, start=start, end=end)
        if start is None or not selected:
            return [row for name in selected for row in rows[name]]
        return self._collect(
            fetch=fetch, start=None, end=None, search=None, expand=False, object_names=sorted(selected)
        )

    def _series_with_instances(
        self,
        fetch: Callable[[datetime, datetime, str | None, list[str] | None], list[CalEvent]],
        series: dict[str, list[CalEvent]],
        start: datetime | None,
        end: datetime | None,
    ) -> set[str]:
        """Return the names of the series having an instance in [start, end[, all of them without time range. Their
        instances are expanded by slices of _SLICE_LENGTH, _MAX_SLICES at most, from the start of the range, or from
        the first start of the series when it is later or the range open: no instance starts before it. The series
        not found in them, sparse ones or whose occurrences are removed, are then expanded over the rest of the range
        at once. An open end stops where the series starting last stops being expanded."""
        names: set[str] = set(series)
        if start is None and end is None:
            return names
        starts: list[datetime] = [row.require_date_start for rows in series.values() for row in rows]
        read_start: datetime = min(starts) if start is None else max(start, min(starts))
        if end is None:
            last: datetime = max(read_start, *starts)
            end = last + min(_EXPANSION_LENGTH, _DEFAULT_END_SEARCH - last)
        found: set[str] = set()
        for _ in range(_MAX_SLICES):
            if read_start >= end or found == names:
                return found
            # Never past the end of the calendar
            slice_end: datetime = end if end - read_start <= _SLICE_LENGTH else read_start + _SLICE_LENGTH
            found.update(
                instance.require_object_name
                for instance in self._collect_overlapping(
                    fetch=fetch, start=read_start, end=slice_end, expand=True, object_names=sorted(names - found)
                )
            )
            read_start = slice_end
        if read_start < end:
            found.update(
                instance.require_object_name
                for instance in self._collect_overlapping(
                    fetch=fetch, start=read_start, end=end, expand=True, object_names=sorted(names - found)
                )
            )
        return found

    def _expand_recurring(
        self,
        events: list[CalEvent],
        start: datetime,
        end: datetime,
        fetch: Callable[[datetime, datetime, str | None, list[str] | None], list[CalEvent]],
    ) -> list[CalEvent]:
        """Expand recurring master events into individual occurrences.

        A detached occurrence that the expansion of its master does not generate, moved into the range from a slot
        outside it, is kept while its slot still belongs to the series: a series shortened or made non-recurring
        leaves its detached occurrences in the database. The masters not read with the range are read by the name of
        their object with ``fetch``. The detached occurrences without master (an invitation to some occurrences of a
        series only) are kept. The date filter that follows keeps the ones in the range.
        """
        singles: list[CalEvent] = []
        masters: list[CalEvent] = []
        overrides_by_uid: dict[str, list[CalEvent]] = {}

        for event in events:
            if event.recurrence_id is not None:
                overrides_by_uid.setdefault(event.require_uid, []).append(event)
            elif event.recurrence_rule is not None:
                masters.append(event)
            else:
                singles.append(event)

        result: list[CalEvent] = list(singles)
        for master in masters:
            overrides: list[CalEvent] = overrides_by_uid.pop(master.require_uid, [])
            try:
                occurrences: list[CalEvent] = self._rrule_engine.expand(master, start, end, overrides)
            except (OverflowError, ValueError) as ex:
                # A rule stored before its values were checked: the series is listed as stored, with the others
                logger_calendar.warning("Series %s listed unexpanded, expansion failed: %s", master.uid, ex)
                result.extend([master, *overrides])
                continue
            result.extend(occurrences)
            expanded: set[int] = {id(occurrence) for occurrence in occurrences}
            result.extend(self._in_series(master, [override for override in overrides if id(override) not in expanded]))
        result.extend(self._without_master_read(overrides_by_uid=overrides_by_uid, singles=singles, fetch=fetch))
        return result

    def _without_master_read(
        self,
        overrides_by_uid: dict[str, list[CalEvent]],
        singles: list[CalEvent],
        fetch: Callable[[datetime, datetime, str | None, list[str] | None], list[CalEvent]],
    ) -> list[CalEvent]:
        """Return the detached occurrences whose recurring master was not read with the range, reading the masters by
        the name of their object with ``fetch``: kept while their slot belongs to the series, or without master.

        A single event with detached occurrences is a series made non-recurring: it keeps none of them.
        """
        single_uids: set[str | None] = {single.uid for single in singles}
        unread: dict[str, list[CalEvent]] = {
            uid: overrides for uid, overrides in overrides_by_uid.items() if uid not in single_uids
        }
        if not unread:
            return []
        masters: dict[str, CalEvent] = {
            row.require_uid: row
            for row in fetch(
                _DEFAULT_START,
                _DEFAULT_END_SEARCH,
                None,
                sorted({override.require_object_name for overrides in unread.values() for override in overrides}),
            )
            if row.recurrence_id is None
        }
        kept: list[CalEvent] = []
        for uid, overrides in unread.items():
            master: CalEvent | None = masters.get(uid)
            kept.extend(overrides if master is None else self._in_series(master, overrides))
        return kept

    def _in_series(self, master: CalEvent, overrides: list[CalEvent]) -> list[CalEvent]:
        """Return the detached occurrences whose slot the recurrence of their master still generates, none for a
        master no longer recurring, whose expansion fails, or for a slot too far after its occurrence.

        Detaching an occurrence adds its slot to the EXDATE of the master: the series is expanded without them, once
        for all the slots.
        """
        near: list[CalEvent] = [
            override
            for override in overrides
            if to_utc(override.require_recurrence_id) - to_utc(override.require_date_start) <= _MAX_SLOT_LEAD
        ]
        if master.recurrence_rule is None or not near:
            return []
        series: CalEvent = dataclasses.replace(master, recurrence_exceptions=[])
        slots: list[datetime] = [to_utc(override.require_recurrence_id) for override in near]
        try:
            occurrences: list[CalEvent] = self._rrule_engine.expand(
                master=series, start=min(slots), end=max(slots) + _SLOT_MARGIN
            )
        except (OverflowError, ValueError) as ex:
            logger_calendar.warning("Detached occurrences of %s not listed, expansion failed: %s", master.uid, ex)
            return []
        generated: set[datetime] = {to_utc(occurrence.require_recurrence_id) for occurrence in occurrences}
        return [override for override, slot in zip(near, slots) if slot in generated]

    def _filter(
        self,
        events: list[CalEvent],
        start: datetime,
        end: datetime,
        search: str | None,
    ) -> list[CalEvent]:
        """Apply date-range then optional full-text search filters.

        These filters are applied after RRULE expansion. DB-backed sources already
        pre-filter at the series level (date_end_recurrence), but individual occurrences
        generated by expansion must still be checked against the exact bounds.
        For non-recurring events and search, the Python pass is redundant but harmless.
        """
        result: list[CalEvent] = self._filter_date_start(events, start)
        result = self._filter_date_end(result, end)
        if search:
            result = self.search(result, search)
        return result

    def _filter_date_start(self, events: list[CalEvent], start: datetime) -> list[CalEvent]:
        """Keep events that end at or after start (not already finished).

        A task with no due date has no end, so it never counts as finished and is kept.
        """
        return [e for e in events if e.date_end is None or e.date_end >= start]

    def _filter_date_end(self, events: list[CalEvent], end: datetime) -> list[CalEvent]:
        """Keep events that start at or before end (not in the future)."""
        return [e for e in events if e.require_date_start <= end]

    def search(self, events: list[CalEvent], query: str) -> list[CalEvent]:
        """Keep events matching query in title, description or location.

        Matching is case-insensitive and accent-insensitive: "etape" matches an accented "Etape".
        """
        needle: str = self._fold(query)
        return [
            e for e in events
            if needle in self._fold(e.title or "")
            or needle in self._fold(e.description or "")
            or needle in self._fold(e.location or "")
        ]

    @staticmethod
    def _fold(text: str) -> str:
        """Lowercase and strip diacritics for accent-insensitive matching."""
        return unicodedata.normalize("NFD", text).encode("ascii", "ignore").decode("ascii").lower()

    def _stamp_calendar_tz(self, events: list[CalEvent]) -> None:
        """Stamp calendar_key and calendar_timezone on each event from the associated calendar."""
        key = self._calendar.key
        tz = self._calendar.timezone
        for event in events:
            if key:
                event.calendar_key = key
            if tz:
                event.calendar_timezone = tz

    def is_writable(self) -> bool:
        """Return True if this source supports write operations."""
        return False

    def save_calendar(self, calendar: CalCalendar) -> CalCalendar:
        """Persist a new calendar. Raises NOT_SUPPORTED on read-only sources."""
        raise RequestException(error=err.ERROR_CALENDAR_NOT_SUPPORTED)

    def update_calendar(self, calendar: CalCalendar) -> None:
        """Update calendar metadata. Raises NOT_SUPPORTED on read-only sources."""
        raise RequestException(error=err.ERROR_CALENDAR_NOT_SUPPORTED)

    def delete_calendar(self) -> None:
        """Delete the calendar and all its events. Raises NOT_SUPPORTED on read-only sources."""
        raise RequestException(error=err.ERROR_CALENDAR_NOT_SUPPORTED)

    def get_event(self, event_key: str) -> CalEvent | None:
        """Return a single event by key, or None if not found or not supported by this source."""
        return None

    def get_master_event_by_uid(self, uid: str) -> CalEvent | None:
        """Return the master event (recurrence_id IS NULL) matching the given UID, or None if not found."""
        return None

    def get_event_by_recurrence_id(self, uid: str, recurrence_id: datetime) -> CalEvent | None:
        """Return the detached occurrence matching uid + recurrence_id, or None."""
        return None

    def get_events_by_keys(self, keys: list[str]) -> list[CalEvent]:
        """Return the events of this calendar of the given keys: none on a source without rows."""
        return []

    def get_removed(self, uid: str) -> CalEvent | None:
        """Return the copy of an event removed from this calendar of the highest revision, deleted last, or None:
        none on a source without rows."""
        return None

    def get_all_occurrences_by_uid(self, uid: str) -> list[CalEvent]:
        """Return the detached occurrences of the series of the given UID: none on a source without rows."""
        return []

    def get_sync_metadata(self, with_files: bool = False) -> list:
        """Return lightweight sync metadata for every event, with their files and organizer when asked for. Empty on
        sources without sync support."""
        return []

    @staticmethod
    def _compute_realigned_dates(
        occ: CalEvent, delta: timedelta,
    ) -> tuple[datetime, datetime, datetime | None]:
        """Compute the realigned recurrence_id, date_start and date_end for a detached occurrence.

        Shifts recurrence_id by the master delta while preserving the individual time offset
        the user may have applied to this occurrence. Returns (new_recurrence_id, new_start, new_end).
        A task occurrence with no due date keeps new_end at None.
        """
        occ_duration: timedelta = occ.duration
        new_recurrence_id: datetime = occ.require_recurrence_id + delta
        time_offset: timedelta = occ.require_date_start - occ.require_recurrence_id
        new_start: datetime = new_recurrence_id + time_offset
        new_end: datetime | None = new_start + occ_duration if occ.date_end is not None else None
        return new_recurrence_id, new_start, new_end

    def realign_detached_occurrences(self, uid: str, old_start: datetime, new_start: datetime) -> list[tuple[CalEvent, EventAction]]:
        """Realign detached occurrences to the new master time.

        No-op on read-only sources. Returns an empty list.
        """
        return []

    def move_detached_slots(self, uid: str, old_start: datetime, new_start: datetime) -> None:
        """Move the slots of the detached occurrences of a series moved, their times and answers kept.

        No-op on read-only sources.
        """

    def get_or_create_occurrence(self, master: CalEvent, recurrence_id: datetime) -> CalEvent:
        """Return the detached occurrence for recurrence_id, creating it if needed.

        Raises NOT_SUPPORTED on read-only sources.
        """
        raise RequestException(error=err.ERROR_CALENDAR_NOT_SUPPORTED)

    def insert_event(self, event: CalEvent) -> CalEvent:
        """Persist a new event. Raises NOT_SUPPORTED on read-only sources."""
        raise RequestException(error=err.ERROR_CALENDAR_NOT_SUPPORTED)

    def update_event(self, event: CalEvent) -> None:
        """Update an existing event. Raises NOT_SUPPORTED on read-only sources."""
        raise RequestException(error=err.ERROR_CALENDAR_NOT_SUPPORTED)

    def update_event_or_fail(self, event: CalEvent, context: str) -> CalEvent:
        """Persist an event update and return it, re-wrapping unexpected errors.

        `context` is a short present-participle phrase used in the failure log
        (e.g. "updating personal fields", "processing iMIP request").
        """
        try:
            self.update_event(event)
            return event
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Unexpected error %s for event %s", context, event.key)
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_UPDATE_FAILED) from exc

    def delete_event(self, uid: str) -> None:
        """Soft-delete an event by uid. Raises NOT_SUPPORTED on read-only sources."""
        raise RequestException(error=err.ERROR_CALENDAR_NOT_SUPPORTED)

    def delete_by_key(self, key: str) -> None:
        """Soft-delete a single event by its opaque key. Raises NOT_SUPPORTED on read-only sources."""
        raise RequestException(error=err.ERROR_CALENDAR_NOT_SUPPORTED)

    def delete_occurrence(self, occurrence: CalEvent) -> None:
        """Soft-delete a detached occurrence and add its recurrence_id to the master EXDATE.

        Called instead of delete_event when the event being deleted has recurrence_id set.
        Raises NOT_SUPPORTED on read-only sources.
        """
        raise RequestException(error=err.ERROR_CALENDAR_NOT_SUPPORTED)

    def split_event(self, uid: str, until: datetime, from_dt: datetime) -> list[tuple[CalEvent, EventAction]]:
        """Truncate a recurring series at `until` and soft-delete future detached occurrences.

        Called on the organizer's and each attendee's source as part of a THISANDFUTURE split.
        No-op on read-only sources - only DB-backed sources hold mutable recurring events.
        Returns a list of (CalEvent, EventAction) for every row touched.
        """
        return []

    def add_exdate(self, uid: str, dt: datetime) -> None:
        """Add dt to the master's EXDATE list to suppress a single occurrence slot.

        RFC 5545 §3.8.5.1: EXDATE excludes specific datetime instances from RRULE expansion.
        No-op on read-only sources.
        """

    def propagate_partstat_to_copies(self, event: CalEvent, attendee_email: str, status: AttendeeStatus) -> None:
        """Propagate an attendee's PARTSTAT change to all other local copies of the event.

        No-op on read-only sources. DB-backed sources mirror the status update to every
        other copy sharing the same UID (organizer + other local attendees).
        """
