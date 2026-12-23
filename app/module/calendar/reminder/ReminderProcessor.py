from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from app.module.calendar.CalendarConst import MAX_EVENT_FETCH_DAYS
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.CalEventReminder import CalEventReminder
from app.module.calendar.model.enums.ReminderMethod import ReminderMethod
from app.module.calendar.reminder.ReminderEngine import ReminderEngine
from app.module.calendar.repository.RepositoryReminder import RepositoryReminder
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.source.CalendarSources import CalendarSources

if TYPE_CHECKING:
    from app.manager.db.ClientSQL import ClientSQL


class ReminderProcessor:
    """The active reminders of the events, read for a user or for all of them."""

    def __init__(self, db: ClientSQL, sources: CalendarSources) -> None:
        self._db: ClientSQL = db
        self._sources: CalendarSources = sources

    def get_reminders(
        self,
        calendar_user: CalendarUser | None,
        method: ReminderMethod | None = None,
        lookahead_minutes: int = 0,
    ) -> list[CalEventReminder]:
        """Return currently active reminders.

        A reminder is active from trigger_at (= date_start - minutes_before) until event.date_end +
        lookahead_minutes. For recurring events, occurrences are expanded and each is checked
        independently. When ``calendar_user`` is None this sweeps every user's reminders (system mode,
        used by the periodic email-reminder job); each event is then loaded under its own owner.

        :param calendar_user: The acting user/owner, or None for the cross-user system sweep.
        :param method: Optional method filter (popup / email).
        :param lookahead_minutes: Extra minutes after event end before the reminder expires (default 0).
        """
        now: datetime = datetime.now(timezone.utc)
        repo_reminder: RepositoryReminder = RepositoryReminder(self._db)

        past_bound: datetime = now - timedelta(days=MAX_EVENT_FETCH_DAYS)
        owner_uid: str | None = calendar_user.owner.uid if calendar_user is not None else None
        reminders: list[CalEventReminder] = repo_reminder.find_pending(
            start=past_bound, end=now, user_uid=owner_uid, method=method,
        )

        # Batch-load full CalEvent objects to enrich reminders with title/location/timezone and to
        # provide RRULE expansion. In system mode each event is resolved under its own calendar owner. The reminder of
        # each running series being read every time, the events of an owner are read by calendar, in one query each.
        keys_by_owner: dict[str, set[str]] = {}
        for reminder in reminders:
            owner: str | None = owner_uid or reminder.user_uid
            if owner:
                keys_by_owner.setdefault(owner, set()).add(reminder.event_key)
        events_by_key: dict[str, CalEvent] = {}
        for owner, keys in keys_by_owner.items():
            for source in self._sources.get_all_owned(owner):
                events_by_key.update(
                    (event.require_key, event) for event in source.get_events_by_keys(sorted(keys - set(events_by_key)))
                )

        return ReminderEngine().compute_active(
            reminders=reminders,
            events_by_key=events_by_key,
            now=now,
            lookahead_minutes=lookahead_minutes,
        )
