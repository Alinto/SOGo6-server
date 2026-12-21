from __future__ import annotations

from datetime import datetime, timedelta, timezone
from collections import OrderedDict
from typing import TYPE_CHECKING, Any

from app.config.db import tables as tbl
from app.module.calendar.model.CalEventReminder import CalEventReminder
from app.module.calendar.model.enums.ReminderMethod import ReminderMethod
from app.utils.datetime.DateTimeUtils import to_utc
from app.utils.db.Condition import (AndCondition, Condition, EqualCondition, GreaterOrEqualCondition, IsNullCondition,
                                     JoinClause, LessOrEqualCondition, OrCondition)

if TYPE_CHECKING:
    from app.manager.db.ClientSQL import ClientSQL
    from app.module.calendar.model.CalEvent import CalEvent
    from app.utils.db.Table import Column

_INSERT_COLS: tuple[str, ...] = tuple(col.name for col in tbl.ALL_REM_COL if col.name != tbl.COL_ID.name)


class RepositoryReminder:
    """Handles all DB reads and writes for sogo_calendar_reminders."""

    def __init__(self, db: ClientSQL) -> None:
        self._db = db

    def upsert(self, event: CalEvent) -> None:
        """Delete existing reminders for this event then insert fresh rows from event.reminders."""
        self.delete(event.require_key)
        if not event.reminders or event.date_start is None:
            return
        now: datetime = datetime.now(timezone.utc)
        for reminder in event.reminders:
            # An alarm that never fires (ACTION:NONE) has no reminder to send
            if reminder.method == ReminderMethod.NONE:
                continue
            trigger_at: datetime = event.date_start - timedelta(minutes=reminder.require_minutes_before)
            self._db.insert_in_table(
                table_name=tbl.TABLE_REMINDER.name,
                column_tuple=_INSERT_COLS,
                values_tuple=[[
                    event.key,
                    reminder.method.value,
                    reminder.require_minutes_before,
                    trigger_at,
                    False,
                    now,
                    now,
                ]],
            )

    def delete(self, event_key: str) -> None:
        """Soft-delete all reminder rows for a given event key."""
        self._db.update_in_table(
            table_name=tbl.TABLE_REMINDER.name,
            column_tuple=(tbl.COL_REM_IS_DELETED.name, tbl.COL_REM_UPDATED_AT.name),
            values_list=[True, datetime.now(timezone.utc)],
            condition=EqualCondition(tbl.COL_REM_EVENT_KEY.name, event_key),
        )

    def purge_deleted(self, event_key: str | None = None) -> int:
        """Physically remove soft-deleted reminder rows."""
        condition: Condition = EqualCondition(tbl.COL_REM_IS_DELETED.name, True)
        if event_key is not None:
            condition = AndCondition(condition, EqualCondition(tbl.COL_REM_EVENT_KEY.name, event_key))
        return self._db.delete_row_in_table(
            table_name=tbl.TABLE_REMINDER.name,
            condition=condition,
        )

    def find_pending(
        self,
        start: datetime,
        end: datetime,
        user_uid: str | None = None,
        method: ReminderMethod | None = None,
    ) -> list[CalEventReminder]:
        """Return non-deleted reminders with trigger_at in [start, end], and the ones of the series running at start
        whose first trigger is before end, sorted by trigger.

        Two queries, each one served by an index: the reminders of the window (idx_rem_trigger) and the ones of the
        running series (idx_evt_recurring); one condition holding both would read every past reminder. A reminder of
        a series in the window is returned once.
        Returned CalEventReminder objects have title, location, timezone and
        calendar_timezone set to None - the caller enriches them from the full CalEvent.
        """
        q_trigger: str = f"{tbl.TABLE_REMINDER.name}.{tbl.COL_REM_TRIGGER_AT.name}"
        window: list[tuple[Any, ...]] = self._select_pending(
            condition=AndCondition(GreaterOrEqualCondition(q_trigger, start), LessOrEqualCondition(q_trigger, end)),
            user_uid=user_uid,
            method=method,
        )
        in_window: set[tuple[Any, ...]] = set(window)
        # The series reminded before the window, sorted before it
        earlier: list[tuple[Any, ...]] = [
            row
            for row in self._select_pending(
                condition=self._running_series(start, end), user_uid=user_uid, method=method
            )
            if row not in in_window
        ]
        return [self._row_to_model(row) for row in earlier + window]

    def _select_pending(
        self, condition: Condition, user_uid: str | None, method: ReminderMethod | None
    ) -> list[tuple[Any, ...]]:
        """Return the rows of the non-deleted reminders of non-deleted events holding the condition, of the user and the
        method when given, sorted by trigger: INNER JOIN on sogo_events and sogo_calendars."""
        rem: str = tbl.TABLE_REMINDER.name
        evt: str = tbl.TABLE_EVENT.name
        cal: str = tbl.TABLE_CALENDAR.name
        query: Condition = AndCondition(
            condition,
            EqualCondition(f"{rem}.{tbl.COL_REM_IS_DELETED.name}", False),
            EqualCondition(f"{evt}.{tbl.COL_EVT_IS_DELETED.name}", False),
        )
        if user_uid is not None:
            query = AndCondition(query, EqualCondition(f"{cal}.{tbl.COL_CAL_USER_UID.name}", user_uid))
        if method is not None:
            query = AndCondition(query, EqualCondition(f"{rem}.{tbl.COL_REM_METHOD.name}", method.value))

        find_cols: OrderedDict[str, list[Column]] = OrderedDict({
            rem: [tbl.COL_REM_EVENT_KEY, tbl.COL_REM_METHOD, tbl.COL_REM_MINUTES, tbl.COL_REM_TRIGGER_AT],
            evt: [tbl.COL_EVT_DATE_START, tbl.COL_EVT_DATE_END, tbl.COL_EVT_IS_RECURRING],
            cal: [tbl.COL_CAL_USER_UID]
        })
        joins: list[JoinClause] = [
            JoinClause(table=evt, left_col=f"{rem}.{tbl.COL_REM_EVENT_KEY.name}", right_col=f"{evt}.{tbl.COL_EVT_KEY.name}"),
            JoinClause(table=cal, left_col=f"{evt}.{tbl.COL_EVT_CALENDAR_KEY.name}", right_col=f"{cal}.{tbl.COL_CAL_KEY.name}"),
        ]
        return list(self._db.select_from_several_table(
            table=tbl.TABLE_REMINDER,
            joins=joins,
            columns_dict=find_cols,
            condition=query,
            sort_by=f"{rem}.{tbl.COL_REM_TRIGGER_AT.name}",
        ))

    @staticmethod
    def _running_series(start: datetime, end: datetime) -> Condition:
        """Return the condition of the reminders of the series running at start, their first trigger before end: the
        reminder of a series is the one of its first occurrence, read as long as the series runs, its occurrences found
        by expansion (see ReminderEngine)."""
        evt: str = tbl.TABLE_EVENT.name
        series_end: str = f"{evt}.{tbl.COL_EVT_DATE_END_RECUR.name}"
        return AndCondition(
            EqualCondition(f"{evt}.{tbl.COL_EVT_IS_RECURRING.name}", True),
            LessOrEqualCondition(f"{tbl.TABLE_REMINDER.name}.{tbl.COL_REM_TRIGGER_AT.name}", end),
            OrCondition(IsNullCondition(series_end), GreaterOrEqualCondition(series_end, start)),
        )

    @staticmethod
    def _row_to_model(row: tuple) -> CalEventReminder:
        return CalEventReminder(
            event_key=row[0],
            title=None,
            location=None,
            date_start=to_utc(row[4]) if row[4] is not None else None,
            date_end=to_utc(row[5]) if row[5] is not None else None,
            timezone=None,
            calendar_timezone=None,
            method=ReminderMethod(row[1]),
            minutes_before=row[2],
            trigger_at=to_utc(row[3]),
            user_uid=row[7],
        )
