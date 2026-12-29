from __future__ import annotations

from datetime import datetime, timezone
from itertools import batched
from typing import TYPE_CHECKING, Any

from app.config.db import tables as tbl
from app.utils.datetime.DateTimeUtils import to_utc
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalEventSyncMeta import CalEventSyncMeta
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.serializer.CalEventDeserializerDict import CalEventDeserializerDict
from app.module.calendar.serializer.CalEventFileDeserializerDict import CalEventFileDeserializerDict
from app.module.calendar.serializer.CalEventSerializerDict import CalEventSerializerDict
from app.module.calendar.serializer.CalOrganizerDeserializerDict import CalOrganizerDeserializerDict
from app.utils import errors as err
from app.utils.db.Condition import (AndCondition, Condition, EqualCondition, FullTextCondition,
                                     GreaterOrEqualCondition, IsNotNullCondition, IsNullCondition,
                                     LessOrEqualCondition, NotEqualCondition, OrCondition)
from app.utils.db.FullTextValue import FullTextValue
from app.utils.exceptions import BugException, RequestException
from app.utils.logger.logger import logger_calendar
from app.utils.maths.sogo_hash import generate_uuid
from app.utils.strings import strip_accents

if TYPE_CHECKING:
    from app.manager.db.ClientSQL import ClientSQL


_ALL_COLS_NAME: tuple[str, ...] = tuple(col.name for col in tbl.ALL_EVT_COL)
_INSERT_COLS: tuple[str, ...] = tuple(col.name for col in tbl.ALL_EVT_COL if col.name != tbl.COL_ID.name)

_serializer = CalEventSerializerDict()
_deserializer = CalEventDeserializerDict()
_file_deserializer = CalEventFileDeserializerDict()
_organizer_deserializer = CalOrganizerDeserializerDict()

# A deleted row read without the date of its deletion, older than any other
_DELETED_AT_UNKNOWN: datetime = datetime.min.replace(tzinfo=timezone.utc)

class RepositoryEvent:
    """Handles all DB reads and writes for sogo_events."""

    # Names of objects read by one query: a report naming many objects never builds one huge query
    _VALUES_PER_READ: int = 200

    def __init__(self, db: ClientSQL) -> None:
        self._db = db

    @staticmethod
    def _build_search_vector(event: CalEvent) -> str:
        """Build a plain-text, accent-insensitive search index from title, description and location.

        The same normalization (strip_accents) is applied to the stored search vector and to the
        query, so the match works regardless of the PostgreSQL text-search config or the MariaDB
        collation.
        """
        parts = [event.title or ""]
        if event.description:
            parts.append(event.description)
        if event.location:
            parts.append(event.location)
        return strip_accents(" ".join(parts))

    @staticmethod
    def _row_to_event(row: tuple) -> CalEvent:
        """Map a DB row (ordered per ALL_EVT_COL) to a CalEvent."""
        d = dict(zip(_ALL_COLS_NAME, row))
        blob = d[tbl.COL_EVT_CAL_EVENT.name]
        event = _deserializer.deserialize(blob)

        event.db_id = d[tbl.COL_ID.name]
        event.key = d[tbl.COL_EVT_KEY.name]
        event.object_name = d[tbl.COL_EVT_OBJECT_NAME.name]
        event.calendar_key = d[tbl.COL_EVT_CALENDAR_KEY.name]
        event.uid = d[tbl.COL_EVT_UID.name]
        event.component_type = ComponentType(d[tbl.COL_EVT_COMPONENT_TYPE.name])
        event.date_start = to_utc(d[tbl.COL_EVT_DATE_START.name])
        event.date_end = to_utc(d[tbl.COL_EVT_DATE_END.name]) if d[tbl.COL_EVT_DATE_END.name] is not None else None
        event.sequence = d[tbl.COL_EVT_SEQUENCE.name]
        event.recurrence_id = to_utc(d[tbl.COL_EVT_RECURRENCE_ID.name]) if d[tbl.COL_EVT_RECURRENCE_ID.name] is not None else None
        event.created_at = to_utc(d[tbl.COL_EVT_CREATED_AT.name]) if d[tbl.COL_EVT_CREATED_AT.name] is not None else None
        event.updated_at = to_utc(d[tbl.COL_EVT_UPDATED_AT.name]) if d[tbl.COL_EVT_UPDATED_AT.name] is not None else None
        return event

    def find_by_calendar(
        self,
        calendar_key: str,
        start: datetime,
        end: datetime,
        search: str | None = None,
        component_type: ComponentType = ComponentType.EVENT,
        object_names: list[str] | None = None,
    ) -> list[CalEvent]:
        """Return all non-deleted components of the given type for a calendar overlapping [start, end].

        Non-recurring: date_start <= end AND date_end >= start.
        Recurring: date_start <= end AND (date_end_recurrence IS NULL OR date_end_recurrence >= start).
        When search is provided, a full-text filter is applied against the search_vector column
        (word/token match via the database full-text index, not a substring match), and results
        are ordered by relevance first, then by date_start as a tiebreaker.
        When object_names is provided, only the rows of these objects are returned, none for an empty list. More
        than _VALUES_PER_READ names are read by batches of names, each sorted on its own.
        """
        if object_names == []:
            return []
        if object_names is not None and len(object_names) > RepositoryEvent._VALUES_PER_READ:
            return [
                event
                for batch in batched(object_names, RepositoryEvent._VALUES_PER_READ)
                for event in self.find_by_calendar(
                    calendar_key, start, end, search, component_type=component_type, object_names=list(batch)
                )
            ]
        non_recurring = AndCondition(
            EqualCondition(tbl.COL_EVT_IS_RECURRING.name, False),
            AndCondition(
                LessOrEqualCondition(tbl.COL_EVT_DATE_START.name, end),
                OrCondition(
                    IsNullCondition(tbl.COL_EVT_DATE_END.name),
                    GreaterOrEqualCondition(tbl.COL_EVT_DATE_END.name, start),
                ),
            ),
        )
        recurring = AndCondition(
            EqualCondition(tbl.COL_EVT_IS_RECURRING.name, True),
            AndCondition(
                LessOrEqualCondition(tbl.COL_EVT_DATE_START.name, end),
                OrCondition(
                    IsNullCondition(tbl.COL_EVT_DATE_END_RECUR.name),
                    GreaterOrEqualCondition(tbl.COL_EVT_DATE_END_RECUR.name, start),
                ),
            ),
        )
        condition = AndCondition(
            AndCondition(
                AndCondition(
                    EqualCondition(tbl.COL_EVT_CALENDAR_KEY.name, calendar_key),
                    EqualCondition(tbl.COL_EVT_IS_DELETED.name, False),
                ),
                EqualCondition(tbl.COL_EVT_COMPONENT_TYPE.name, component_type.value),
            ),
            OrCondition(non_recurring, recurring),
        )
        if object_names is not None:
            condition = AndCondition(condition, OrCondition.any_of(tbl.COL_EVT_OBJECT_NAME.name, object_names))
        search_condition = (
            FullTextCondition(tbl.COL_EVT_SEARCH_VECTOR.name, strip_accents(search))
            if search else None
        )
        if search_condition is not None:
            condition = AndCondition(condition, search_condition)
        rows = self._db.select_from_table(
            table=tbl.TABLE_EVENT,
            columns=tbl.TABLE_EVENT.columns,
            condition=condition,
            sort_by=tbl.COL_EVT_DATE_START.name,
            rank_by=search_condition,
        )
        return [self._row_to_event(row) for row in rows]

    def find_rows_for_admin(
        self, calendar_key: str, start: datetime, end: datetime, include_deleted: bool,
    ) -> list[tuple[CalEvent, bool]]:
        """Return the stored rows of a calendar (events and tasks, masters and detached occurrences)
        overlapping [start, end], with their soft-delete flag, for the administration.

        Rows are not expanded: a series is its master row (date_start is its first occurrence) plus its
        detached occurrences. A series is kept when it started before end, whatever its last occurrence.
        """
        in_range = AndCondition(
            LessOrEqualCondition(tbl.COL_EVT_DATE_START.name, end),
            OrCondition(
                EqualCondition(tbl.COL_EVT_IS_RECURRING.name, True),
                OrCondition(
                    IsNullCondition(tbl.COL_EVT_DATE_END.name),
                    GreaterOrEqualCondition(tbl.COL_EVT_DATE_END.name, start),
                ),
            ),
        )
        condition = AndCondition(EqualCondition(tbl.COL_EVT_CALENDAR_KEY.name, calendar_key), in_range)
        if not include_deleted:
            condition = AndCondition(condition, EqualCondition(tbl.COL_EVT_IS_DELETED.name, False))
        rows = self._db.select_from_table(
            table=tbl.TABLE_EVENT,
            columns=tbl.TABLE_EVENT.columns,
            condition=condition,
            sort_by=tbl.COL_EVT_DATE_START.name,
        )
        is_deleted_index: int = _ALL_COLS_NAME.index(tbl.COL_EVT_IS_DELETED.name)
        return [(self._row_to_event(row), bool(row[is_deleted_index])) for row in rows]

    def find_by_key(self, calendar_key: str, key: str) -> CalEvent | None:
        """Return a single event by key within the given calendar, or None."""
        condition = AndCondition(
            AndCondition(
                EqualCondition(tbl.COL_EVT_KEY.name, key),
                EqualCondition(tbl.COL_EVT_CALENDAR_KEY.name, calendar_key),
            ),
            EqualCondition(tbl.COL_EVT_IS_DELETED.name, False),
        )
        # pylint: disable=duplicate-code
        rows = list(self._db.select_from_table(
            table=tbl.TABLE_EVENT,
            columns=tbl.TABLE_EVENT.columns,
            condition=condition,
            limit=1,
        ))
        # pylint: enable=duplicate-code
        if not rows:
            return None
        return self._row_to_event(rows[0])

    def insert(self, event: CalEvent, date_end_recurrence: datetime | None = None) -> CalEvent:
        """Persist a new event and return it with id and key populated."""
        now = datetime.now(timezone.utc)
        event.key = generate_uuid()
        event.created_at = now
        event.updated_at = now

        blob = _serializer.serialize(event)
        CalEvent.strip_unpersisted_fields(blob)

        values = [[
            event.key,
            event.object_name,
            event.calendar_key,
            event.uid,
            event.component_type.value,
            event.date_start,
            event.date_end,
            event.show_as.value,
            event.recurrence_rule is not None,
            date_end_recurrence,
            event.recurrence_id,
            False,
            event.sequence,
            FullTextValue(RepositoryEvent._build_search_vector(event)),
            blob,
            event.created_at,
            event.updated_at,
        ]]

        try:
            inserted = self._db.insert_in_table(
                table_name=tbl.TABLE_EVENT.name,
                column_tuple=_INSERT_COLS,
                values_tuple=values,
            )
        except BugException as exc:
            logger_calendar.error("Unique violation inserting event uid=%s calendar=%s: %s", event.uid, event.calendar_key, exc)
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_DUPLICATE) from exc

        if inserted != 1:
            logger_calendar.error("Event insert affected %s rows instead of 1 (uid=%s)", inserted, event.uid)
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_INSERT_FAILED)

        fetched = self.find_by_key(event.require_calendar_key, event.require_key)
        if fetched is None:
            logger_calendar.error("Event key=%s was inserted but could not be fetched back", event.key)
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_INSERT_FAILED)

        return fetched

    def update(self, event: CalEvent, date_end_recurrence: datetime | None = None) -> None:
        """Update an existing event. event.db_id must be set."""
        if event.db_id is None:
            raise BugException("RepositoryEvent.update called with event.db_id=None")

        now = datetime.now(timezone.utc)
        event.updated_at = now
        blob = _serializer.serialize(event)
        CalEvent.strip_unpersisted_fields(blob)

        update_cols = (
            tbl.COL_EVT_OBJECT_NAME.name,
            tbl.COL_EVT_UID.name,
            tbl.COL_EVT_COMPONENT_TYPE.name,
            tbl.COL_EVT_DATE_START.name,
            tbl.COL_EVT_DATE_END.name,
            tbl.COL_EVT_SHOW_AS.name,
            tbl.COL_EVT_IS_RECURRING.name,
            tbl.COL_EVT_DATE_END_RECUR.name,
            tbl.COL_EVT_RECURRENCE_ID.name,
            tbl.COL_EVT_SEQUENCE.name,
            tbl.COL_EVT_SEARCH_VECTOR.name,
            tbl.COL_EVT_CAL_EVENT.name,
            tbl.COL_EVT_UPDATED_AT.name,
        )
        values = [
            event.object_name,
            event.uid,
            event.component_type.value,
            event.date_start,
            event.date_end,
            event.show_as.value,
            event.recurrence_rule is not None,
            date_end_recurrence,
            event.recurrence_id,
            event.sequence,
            FullTextValue(RepositoryEvent._build_search_vector(event)),
            blob,
            event.updated_at,
        ]

        updated = self._db.update_in_table(
            table_name=tbl.TABLE_EVENT.name,
            column_tuple=update_cols,
            values_list=values,
            condition=EqualCondition(tbl.COL_ID.name, event.db_id),
        )

        if updated == 0:
            logger_calendar.error("Event db_id=%s not found on update", event.db_id)
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_NOT_FOUND)

    def find_by_keys(self, calendar_key: str, keys: list[str]) -> list[CalEvent]:
        """Return the events of a calendar of the given keys, read by batches of _VALUES_PER_READ keys."""
        rows: list[tuple[Any, ...]] = [
            row
            for batch in batched(keys, RepositoryEvent._VALUES_PER_READ)
            for row in self._db.select_from_table(
                table=tbl.TABLE_EVENT,
                columns=tbl.TABLE_EVENT.columns,
                condition=AndCondition(
                    EqualCondition(tbl.COL_EVT_CALENDAR_KEY.name, calendar_key),
                    EqualCondition(tbl.COL_EVT_IS_DELETED.name, False),
                    OrCondition.any_of(tbl.COL_EVT_KEY.name, list(batch)),
                ),
            )
        ]
        return [self._row_to_event(row) for row in rows]

    def find_master_by_uid(self, calendar_key: str, uid: str) -> CalEvent | None:
        """Return the master event (recurrence_id IS NULL) for the given UID, or None."""
        condition = AndCondition(
            AndCondition(
                EqualCondition(tbl.COL_EVT_CALENDAR_KEY.name, calendar_key),
                EqualCondition(tbl.COL_EVT_UID.name, uid),
            ),
            AndCondition(
                IsNullCondition(tbl.COL_EVT_RECURRENCE_ID.name),
                EqualCondition(tbl.COL_EVT_IS_DELETED.name, False),
            ),
        )
        # pylint: disable=duplicate-code
        rows = list(self._db.select_from_table(
            table=tbl.TABLE_EVENT,
            columns=tbl.TABLE_EVENT.columns,
            condition=condition,
            limit=1,
        ))
        # pylint: enable=duplicate-code
        if not rows:
            return None
        return self._row_to_event(rows[0])

    def find_by_recurrence_id(self, calendar_key: str, uid: str, recurrence_id: datetime) -> CalEvent | None:
        """Return the detached occurrence matching uid + recurrence_id, or None."""
        condition = AndCondition(
            AndCondition(
                EqualCondition(tbl.COL_EVT_CALENDAR_KEY.name, calendar_key),
                EqualCondition(tbl.COL_EVT_UID.name, uid),
            ),
            AndCondition(
                EqualCondition(tbl.COL_EVT_RECURRENCE_ID.name, recurrence_id),
                EqualCondition(tbl.COL_EVT_IS_DELETED.name, False),
            ),
        )
        # pylint: disable=duplicate-code
        rows = list(self._db.select_from_table(
            table=tbl.TABLE_EVENT,
            columns=tbl.TABLE_EVENT.columns,
            condition=condition,
            limit=1,
        ))
        # pylint: enable=duplicate-code
        if not rows:
            return None
        return self._row_to_event(rows[0])

    def delete_by_key(self, calendar_key: str, key: str, hard_delete: bool = False) -> None:
        """Soft-delete (or hard-delete) a single event row by its opaque key.

        Does not affect other rows sharing the same uid.
        """
        condition = AndCondition(
            EqualCondition(tbl.COL_EVT_KEY.name, key),
            EqualCondition(tbl.COL_EVT_CALENDAR_KEY.name, calendar_key),
        )
        if hard_delete:
            self._db.delete_row_in_table(table_name=tbl.TABLE_EVENT.name, condition=condition)
        else:
            now: datetime = datetime.now(timezone.utc)
            self._db.update_in_table(
                table_name=tbl.TABLE_EVENT.name,
                column_tuple=(tbl.COL_EVT_IS_DELETED.name, tbl.COL_EVT_UPDATED_AT.name),
                values_list=[True, now],
                condition=condition,
            )

    def find_detached_occurrences(self, calendar_key: str, uid: str) -> list[CalEvent]:
        """Return all non-deleted detached occurrences (recurrence_id IS NOT NULL) for a master UID."""
        condition = AndCondition(
            AndCondition(
                EqualCondition(tbl.COL_EVT_CALENDAR_KEY.name, calendar_key),
                EqualCondition(tbl.COL_EVT_UID.name, uid),
            ),
            AndCondition(
                IsNotNullCondition(tbl.COL_EVT_RECURRENCE_ID.name),
                EqualCondition(tbl.COL_EVT_IS_DELETED.name, False),
            ),
        )
        rows = self._db.select_from_table(
            table=tbl.TABLE_EVENT,
            columns=tbl.TABLE_EVENT.columns,
            condition=condition,
            sort_by=tbl.COL_EVT_RECURRENCE_ID.name,
        )
        return [self._row_to_event(row) for row in rows]

    def delete(self, calendar_key: str, uid: str, hard_delete: bool = False) -> None:
        """Soft-delete (or hard-delete) an event by uid within a calendar.

        When hard_delete=True the row is permanently removed from the table.
        """
        condition = AndCondition(
            EqualCondition(tbl.COL_EVT_CALENDAR_KEY.name, calendar_key),
            EqualCondition(tbl.COL_EVT_UID.name, uid),
        )
        if hard_delete:
            self._db.delete_row_in_table(table_name=tbl.TABLE_EVENT.name, condition=condition)
        else:
            now: datetime = datetime.now(timezone.utc)
            self._db.update_in_table(
                table_name=tbl.TABLE_EVENT.name,
                column_tuple=(tbl.COL_EVT_IS_DELETED.name, tbl.COL_EVT_UPDATED_AT.name),
                values_list=[True, now],
                condition=condition,
            )

    def find_calendar_key(self, key: str) -> str | None:
        """Return the key of the calendar holding a live event, found by its key in whatever calendar, or None."""
        condition = AndCondition(
            EqualCondition(tbl.COL_EVT_KEY.name, key),
            EqualCondition(tbl.COL_EVT_IS_DELETED.name, False),
        )
        rows: list = list(self._db.select_from_table(
            table=tbl.TABLE_EVENT,
            columns=[tbl.COL_EVT_CALENDAR_KEY],
            condition=condition,
            limit=1,
        ))
        return rows[0][0] if rows else None

    def find_keys(self, calendar_key: str) -> list[str]:
        """Return all non-deleted event keys for a calendar."""
        condition = AndCondition(
            EqualCondition(tbl.COL_EVT_CALENDAR_KEY.name, calendar_key),
            EqualCondition(tbl.COL_EVT_IS_DELETED.name, False),
        )
        rows = self._db.select_from_table(
            table=tbl.TABLE_EVENT,
            columns=[tbl.COL_EVT_KEY],
            condition=condition,
        )
        return [row[0] for row in rows]

    def find_sync_metadata(self, calendar_key: str, with_files: bool = False) -> list[CalEventSyncMeta]:
        """Return lightweight metadata for all non-deleted events in a calendar.

        Avoids loading full event blobs for large calendars, but with_files: their blob is then read once, in the same
        query, for the files of each event and its organizer.
        """
        cols = [tbl.COL_ID, tbl.COL_EVT_KEY, tbl.COL_EVT_UID,
                tbl.COL_EVT_RECURRENCE_ID, tbl.COL_EVT_SEQUENCE, tbl.COL_EVT_UPDATED_AT, tbl.COL_EVT_OBJECT_NAME]
        if with_files:
            cols.append(tbl.COL_EVT_CAL_EVENT)
        condition = AndCondition(
            EqualCondition(tbl.COL_EVT_CALENDAR_KEY.name, calendar_key),
            EqualCondition(tbl.COL_EVT_IS_DELETED.name, False),
        )
        rows = list(self._db.select_from_table(
            table=tbl.TABLE_EVENT,
            columns=cols,
            condition=condition,
        ))
        metas: list[CalEventSyncMeta] = []
        for r in rows:
            meta: CalEventSyncMeta = CalEventSyncMeta(
                db_id=r[0], key=r[1], uid=r[2],
                recurrence_id=to_utc(r[3]) if r[3] is not None else None,
                sequence=r[4],
                updated_at=to_utc(r[5]) if r[5] is not None else None,
                object_name=r[6],
            )
            if with_files:
                blob: dict = r[7] or {}
                meta.files = [_file_deserializer.deserialize(file) for file in blob.get("files", [])]
                organizer_raw: dict | None = blob.get("organizer")
                meta.organizer = _organizer_deserializer.deserialize(organizer_raw) if organizer_raw else None
            metas.append(meta)
        return metas

    def delete_all(self, calendar_key: str, hard_delete: bool = False) -> None:
        """Soft-delete (or hard-delete) all events belonging to a calendar."""
        condition = EqualCondition(tbl.COL_EVT_CALENDAR_KEY.name, calendar_key)
        if hard_delete:
            self._db.delete_row_in_table(table_name=tbl.TABLE_EVENT.name, condition=condition)
        else:
            now: datetime = datetime.now(timezone.utc)
            self._db.update_in_table(
                table_name=tbl.TABLE_EVENT.name,
                column_tuple=(tbl.COL_EVT_IS_DELETED.name, tbl.COL_EVT_UPDATED_AT.name),
                values_list=[True, now],
                condition=condition,
            )

    def find_all_rows_by_uid(
        self, uid: str, exclude_calendar_key: str, recurrence_id: datetime | None = None
    ) -> list[CalEvent]:
        """Return the non-deleted rows of the UID in every calendar but ``exclude_calendar_key``: the series or single
        events with all their detached occurrences, or, given a ``recurrence_id``, with the occurrence of that date
        only."""
        conditions: list[Condition] = [
            EqualCondition(tbl.COL_EVT_UID.name, uid),
            EqualCondition(tbl.COL_EVT_IS_DELETED.name, False),
            NotEqualCondition(tbl.COL_EVT_CALENDAR_KEY.name, exclude_calendar_key),
        ]
        if recurrence_id is not None:
            conditions.append(OrCondition(
                IsNullCondition(tbl.COL_EVT_RECURRENCE_ID.name),
                EqualCondition(tbl.COL_EVT_RECURRENCE_ID.name, recurrence_id),
            ))
        rows = self._db.select_from_table(
            table=tbl.TABLE_EVENT,
            columns=tbl.TABLE_EVENT.columns,
            condition=AndCondition(*conditions),
        )
        return [self._row_to_event(row) for row in rows]

    def find_removed(self, calendar_key: str, uid: str) -> CalEvent | None:
        """Return the deleted row of a UID in a calendar of the highest SEQUENCE, deleted last among them (its
        updated_at), or None when none was deleted."""
        removed: list[CalEvent] = [
            self._row_to_event(row)
            for row in self._db.select_from_table(
                table=tbl.TABLE_EVENT,
                columns=tbl.TABLE_EVENT.columns,
                condition=AndCondition(
                    EqualCondition(tbl.COL_EVT_CALENDAR_KEY.name, calendar_key),
                    EqualCondition(tbl.COL_EVT_UID.name, uid),
                    EqualCondition(tbl.COL_EVT_IS_DELETED.name, True),
                ),
            )
        ]
        return max(removed, key=lambda event: (event.sequence, event.updated_at or _DELETED_AT_UNKNOWN), default=None)

    def purge_deleted(self, calendar_key: str) -> int:
        """Physically remove all soft-deleted event rows for a calendar.

        Returns the number of rows deleted. Call this after delete_calendar() to reclaim
        DB space once the soft-deleted rows are no longer needed for CalDAV sync reports.
        """
        return self._db.delete_row_in_table(
            table_name=tbl.TABLE_EVENT.name,
            condition=AndCondition(
                EqualCondition(tbl.COL_EVT_CALENDAR_KEY.name, calendar_key),
                EqualCondition(tbl.COL_EVT_IS_DELETED.name, True),
            ),
        )
