from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from app.module.calendar.model.CalEventReminder import CalEventReminder
from app.module.calendar.rrule.RruleEngine import RruleEngine
from app.utils.logger.logger import logger_calendar

if TYPE_CHECKING:
    from app.module.calendar.model.CalEvent import CalEvent


class ReminderEngine:
    """Computes which reminders are currently active.

    A reminder is active from trigger_at (= event.date_start - minutes_before)
    until event.date_end + lookahead. For recurring events, occurrences are
    expanded and each occurrence is checked independently.
    """

    def __init__(self) -> None:
        self._rrule_engine = RruleEngine()

    def compute_active(
        self,
        reminders: list[CalEventReminder],
        events_by_key: dict[str, CalEvent],
        now: datetime,
        lookahead_minutes: int = 0,
    ) -> list[CalEventReminder]:
        """Return reminders that are currently active.

        :param reminders: CalEventReminder objects from the repository (event context filled in here).
        :param events_by_key: Full CalEvent objects keyed by event_key (for context + RRULE expansion).
        :param now: Current UTC datetime.
        :param lookahead_minutes: Extra minutes added after event end before the reminder expires.
        """
        lookahead: timedelta = timedelta(minutes=lookahead_minutes)
        results: list[CalEventReminder] = []
        for reminder in reminders:
            event: CalEvent | None = events_by_key.get(reminder.event_key)
            if event is None:
                continue

            # An attendee who declined or has not yet responded must not be reminded.
            if reminder.user_uid and not event.is_attending(reminder.user_uid):
                continue

            # Fill the reminder with its event context (title/location/timezone for the popup or email).
            reminder.title = event.title
            reminder.location = event.location
            reminder.timezone = event.timezone
            reminder.calendar_timezone = event.calendar_timezone

            if event.recurrence_rule is not None:
                results.extend(self._expand_recurring(reminder, event, now, lookahead))
            else:
                if self._is_active(reminder.trigger_at, reminder.date_end, now, lookahead):
                    results.append(reminder)

        return results

    def _expand_recurring(
        self,
        reminder: CalEventReminder,
        master: CalEvent,
        now: datetime,
        lookahead: timedelta,
    ) -> list[CalEventReminder]:
        """Expand a recurring event and return active reminders for each occurrence: the ones overlapping the window
        where an occurrence may be active (see _is_active), from now less the lookahead, for an occurrence ending then,
        to now plus the minutes of the reminder, for an occurrence it reminds before its start. A reminder after the
        start (a negative number of minutes) keeps the occurrence running until its end."""
        expand_start: datetime = now - lookahead
        expand_end: datetime = now + timedelta(minutes=max(reminder.minutes_before, 0))

        try:
            occurrences: list[CalEvent] = self._rrule_engine.expand(master, expand_start, expand_end)
        except (OverflowError, ValueError) as ex:
            # A rule stored before its values were checked: the reminders of the other events are still computed
            logger_calendar.warning("Reminders of series %s skipped, expansion failed: %s", master.uid, ex)
            return []
        results: list[CalEventReminder] = []
        for occ in occurrences:
            occ_trigger: datetime = occ.require_date_start - timedelta(minutes=reminder.minutes_before)
            if self._is_active(occ_trigger, occ.date_end, now, lookahead):
                results.append(CalEventReminder(
                    event_key=reminder.event_key,
                    title=reminder.title,
                    location=reminder.location,
                    date_start=occ.date_start,
                    date_end=occ.date_end,
                    timezone=reminder.timezone,
                    calendar_timezone=reminder.calendar_timezone,
                    method=reminder.method,
                    minutes_before=reminder.minutes_before,
                    trigger_at=occ_trigger,
                    user_uid=reminder.user_uid,
                ))
        return results

    @staticmethod
    def _is_active(trigger_at: datetime, date_end: datetime | None, now: datetime, lookahead: timedelta) -> bool:
        """A reminder is active from trigger_at until event.date_end + lookahead."""
        if trigger_at > now:
            return False
        if date_end is not None and (date_end + lookahead) < now:
            return False
        return True
