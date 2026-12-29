from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from app.config.db import tables as tbl
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.module.calendar.model.enums.EventVisibility import EventVisibility
from app.utils import errors as err
from app.utils.db.Condition import AndCondition, EqualCondition, NotEqualCondition, OrCondition
from app.utils.db.RowCounter import RowCounter
from app.utils.exceptions import BugException, RequestException
from app.utils.logger.logger import logger_calendar

if TYPE_CHECKING:
    from app.manager.db.ClientSQL import ClientSQL
    from app.utils.db.Table import Table, Column


# All column names in ALL_CAL_COL order - used for SELECT and row mapping
_ALL_COLS_NAME: tuple[str, ...] = tuple(col.name for col in tbl.ALL_CAL_COL)

# Columns for INSERT - id is serial, omitted
_INSERT_COLS: tuple[str, ...] = tuple(col.name for col in tbl.ALL_CAL_COL if col.name != tbl.COL_ID.name)


class RepositoryCalendar:
    """Handles all DB reads and writes for sogo_calendar_calendars."""

    def __init__(self, db: ClientSQL) -> None:
        self._db = db

    @staticmethod
    def _row_to_calendar(row: tuple) -> CalCalendar:
        """Map a DB row (ordered per ALL_CAL_COL) to a CalCalendar."""
        d = dict(zip(_ALL_COLS_NAME, row))
        prefs: dict = d["preferences"] or {}
        default_type_raw = prefs.get("default_type")
        return CalCalendar(
            id=d["id"],
            key=d["key"],
            user_uid=d["user_uid"],
            is_default=bool(d["is_default"]),
            source_type=CalendarSourceType(d["source_type"]),
            name=d["name"],
            color=d["color"],
            description=d["description"],
            timezone=d["timezone"],
            share_token=d["share_token"],
            ctag=d["ctag"],
            sync_config=d["sync_config"],
            include_in_freebusy=bool(d["include_in_freebusy"]),
            default_event_duration_min=prefs.get("default_event_duration_min"),
            default_alarm_duration_min=prefs.get("default_alarm_duration_min"),
            default_type=EventVisibility(default_type_raw) if default_type_raw else None,
            display_order=prefs.get("display_order"),
            is_resource=bool(prefs.get("is_resource", False)),
            created_at=d["created_at"],
            updated_at=d["updated_at"],
        )

    @staticmethod
    def _pack_preferences(cal: CalCalendar) -> dict | None:
        """Group the calendar's new-event UI defaults, its position among the calendars of its owner and the
        resource flag into the preferences JSON column, or None when all unset."""
        prefs: dict[str, object] = {}
        if cal.default_event_duration_min is not None:
            prefs["default_event_duration_min"] = cal.default_event_duration_min
        if cal.default_alarm_duration_min is not None:
            prefs["default_alarm_duration_min"] = cal.default_alarm_duration_min
        if cal.default_type is not None:
            prefs["default_type"] = cal.default_type.value
        if cal.display_order is not None:
            prefs["display_order"] = cal.display_order
        if cal.is_resource:
            prefs["is_resource"] = True
        return prefs or None

    def insert(self, cal: CalCalendar) -> CalCalendar:
        """Persist a new calendar and return it with id populated."""
        now = datetime.now(timezone.utc)
        cal.created_at = now
        cal.updated_at = now
        values = [[
            cal.key,
            cal.user_uid,
            cal.is_default,
            cal.source_type.value,
            cal.name,
            cal.color,
            cal.description,
            cal.timezone,
            cal.share_token,
            cal.ctag,
            cal.sync_config,
            cal.include_in_freebusy,
            self._pack_preferences(cal),
            cal.created_at,
            cal.updated_at,
        ]]

        try:
            inserted = self._db.insert_in_table(
                table_name=tbl.TABLE_CALENDAR.name,
                column_tuple=_INSERT_COLS,
                values_tuple=values,
            )
        except BugException as exc:
            logger_calendar.error("Unique violation inserting calendar key=%s user=%s: %s", cal.key, cal.user_uid, exc)
            raise RequestException(error=err.ERROR_CALENDAR_DUPLICATE) from exc

        if inserted != 1:
            logger_calendar.error("Calendar insert affected %s rows instead of 1 (key=%s)", inserted, cal.key)
            raise BugException("Calendar insert did not affect exactly 1 row")

        fetched = self.find_by_key(cal.user_uid, cal.require_key)
        if fetched is None:
            raise BugException(f"Calendar key={cal.key} was inserted but could not be fetched back")
        return fetched

    def find_by_key(self, user_uid: str, key: str) -> CalCalendar | None:
        """Return the calendar matching (user_uid, key), or None if not found."""
        condition = AndCondition(
            EqualCondition(tbl.COL_CAL_USER_UID.name, user_uid),
            EqualCondition(tbl.COL_CAL_KEY.name, key),
        )
        # pylint: disable=duplicate-code
        rows = list(self._db.select_from_table(
            table=tbl.TABLE_CALENDAR,
            columns=tbl.TABLE_CALENDAR.columns,
            condition=condition,
            limit=1,
        ))
        # pylint: enable=duplicate-code

        if not rows:
            return None
        return self._row_to_calendar(rows[0])

    def find_by_key_only(self, key: str) -> CalCalendar | None:
        """Return the calendar matching key, regardless of owner.

        Unlike find_by_key, not scoped to a user_uid: used by the sharing feature, where the
        caller (a prospective sharee, or the share management module) does not necessarily own
        the calendar. The key itself (an opaque generated uuid) is the lookup capability.
        """
        rows = list(self._db.select_from_table(
            table=tbl.TABLE_CALENDAR,
            columns=tbl.TABLE_CALENDAR.columns,
            condition=EqualCondition(tbl.COL_CAL_KEY.name, key),
            limit=1,
        ))
        if not rows:
            return None
        return self._row_to_calendar(rows[0])

    def find_by_share_token(self, share_token: str) -> CalCalendar | None:
        """Return the calendar matching the public subscription token, or None.

        Not scoped to a user: the token itself is the capability granting read access to the
        public .ics feed, so the lookup is intentionally global.
        """
        condition = EqualCondition(tbl.COL_CAL_SHARE_TOKEN.name, share_token)
        rows = list(self._db.select_from_table(
            table=tbl.TABLE_CALENDAR,
            columns=tbl.TABLE_CALENDAR.columns,
            condition=condition,
            limit=1,
        ))
        if not rows:
            return None
        return self._row_to_calendar(rows[0])

    def get_default_calendar_for_user(self, user_uid: str) -> CalCalendar | None:
        """Return the default calendar for user_uid, or None if not found."""
        condition = AndCondition(
            EqualCondition(tbl.COL_CAL_USER_UID.name, user_uid),
            EqualCondition(tbl.COL_CAL_IS_DEFAULT.name, True),
        )
        rows = list(self._db.select_from_table(
            table=tbl.TABLE_CALENDAR,
            columns=tbl.TABLE_CALENDAR.columns,
            condition=condition,
            limit=1,
        ))
        if not rows:
            return None
        return self._row_to_calendar(rows[0])

    def find_default_calendars(self, user_uids: list[str], chunk: int = 500) -> dict[str, CalCalendar]:
        """Return the default calendar of each of user_uids that has one, by uid: one query per chunk uids."""
        found: dict[str, CalCalendar] = {}
        for start in range(0, len(user_uids), chunk):
            uid_conds = [EqualCondition(tbl.COL_CAL_USER_UID.name, uid) for uid in user_uids[start:start + chunk]]
            rows = self._db.select_from_table(
                table=tbl.TABLE_CALENDAR,
                columns=tbl.TABLE_CALENDAR.columns,
                condition=AndCondition(
                    uid_conds[0] if len(uid_conds) == 1 else OrCondition(*uid_conds),
                    EqualCondition(tbl.COL_CAL_IS_DEFAULT.name, True),
                ),
            )
            for row in rows:
                calendar: CalCalendar = self._row_to_calendar(row)
                found.setdefault(calendar.user_uid, calendar)
        return found

    def find_all(self, user_uid: str) -> list[CalCalendar]:
        """Return all calendars for the given user, ordered by id."""
        condition = EqualCondition(tbl.COL_CAL_USER_UID.name, user_uid)
        rows = self._db.select_from_table(
            table=tbl.TABLE_CALENDAR,
            columns=tbl.TABLE_CALENDAR.columns,
            condition=condition,
            sort_by=tbl.COL_ID.name,
        )
        return [self._row_to_calendar(row) for row in rows]

    def find_all_external(self) -> list[CalCalendar]:
        """Return every external ICS calendar across all users, ordered by id.

        System-wide (no user filter): used by the periodic auto-sync sweep, which has no user context.
        """
        rows = self._db.select_from_table(
            table=tbl.TABLE_CALENDAR,
            columns=tbl.TABLE_CALENDAR.columns,
            condition=EqualCondition(tbl.COL_CAL_SOURCE_TYPE.name, CalendarSourceType.ICS.value),
            sort_by=tbl.COL_ID.name,
        )
        return [self._row_to_calendar(row) for row in rows]

    def update(self, cal: CalCalendar) -> None:
        """Update all mutable columns of an existing calendar, but its ctag (see increment_ctag). cal.id must be set."""
        if cal.id is None:
            raise BugException("RepositoryCalendar.update called with cal.id=None")

        cal.updated_at = datetime.now(timezone.utc)
        update_cols = (
            tbl.COL_CAL_NAME.name,
            tbl.COL_CAL_COLOR.name,
            tbl.COL_CAL_DESCRIPTION.name,
            tbl.COL_CAL_TIMEZONE.name,
            tbl.COL_CAL_IS_DEFAULT.name,
            tbl.COL_CAL_SYNC_CONFIG.name,
            tbl.COL_CAL_SHARE_TOKEN.name,
            tbl.COL_CAL_INCLUDE_IN_FB.name,
            tbl.COL_CAL_PREFERENCES.name,
            tbl.COL_CAL_UPDATED_AT.name,
        )
        values = [
            cal.name,
            cal.color,
            cal.description,
            cal.timezone,
            cal.is_default,
            cal.sync_config,
            cal.share_token,
            cal.include_in_freebusy,
            self._pack_preferences(cal),
            cal.updated_at,
        ]

        updated = self._db.update_in_table(
            table_name=tbl.TABLE_CALENDAR.name,
            column_tuple=update_cols,
            values_list=values,
            condition=EqualCondition(tbl.COL_ID.name, cal.id),
        )

        if updated == 0:
            logger_calendar.error("Calendar id=%s not found on update", cal.id)
            raise RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)

    def increment_ctag(self, calendar_key: str) -> None:
        """Increment the ctag of a calendar whose events were written, with its date of update only (see RowCounter):
        two writes never give the same ctag. A calendar updated from a copy read earlier never writes it back (see
        update)."""
        RowCounter.increment(
            self._db,
            table=tbl.TABLE_CALENDAR,
            key_column=tbl.COL_CAL_KEY,
            key=calendar_key,
            counter_column=tbl.COL_CAL_CTAG,
            updated_column=tbl.COL_CAL_UPDATED_AT,
        )

    def clear_default(self, user_uid: str, exclude_id: int) -> None:
        """Set is_default=False on every calendar of user_uid except exclude_id."""
        condition = AndCondition(
            EqualCondition(tbl.COL_CAL_USER_UID.name, user_uid),
            NotEqualCondition(tbl.COL_ID.name, exclude_id),
        )
        self._db.update_in_table(
            table_name=tbl.TABLE_CALENDAR.name,
            column_tuple=(tbl.COL_CAL_IS_DEFAULT.name,),
            values_list=[False],
            condition=condition,
        )

    def delete(self, cal_id: int) -> None:
        """Physically delete a calendar row. The caller must delete its events first."""
        deleted = self._db.delete_row_in_table(
            table_name=tbl.TABLE_CALENDAR.name,
            condition=EqualCondition(tbl.COL_ID.name, cal_id),
            expected_row=1,
        )

        if deleted == 0:
            logger_calendar.error("Calendar id=%s not found on delete", cal_id)
            raise RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
