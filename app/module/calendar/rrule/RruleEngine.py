from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from calendar import isleap as _isleap  # pylint: disable=no-name-in-module
from calendar import monthrange as _monthrange  # pylint: disable=no-name-in-module
from datetime import date as _date
from datetime import MAXYEAR, datetime, timedelta, timezone
from typing import TYPE_CHECKING

from app.module.calendar.CalendarConst import MAX_RRULE_EXPANSION_YEARS
from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.utils.datetime.DateTimeUtils import to_tz, to_utc
from app.utils.logger.logger import logger_calendar

if TYPE_CHECKING:
    from collections.abc import Iterable

    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule

# Cap to avoid runaway expansion (daily occurrences over the maximum expansion window)
_MAX_OCCURRENCES: int = 365 * MAX_RRULE_EXPANSION_YEARS
# Work a series may take, matching or not, counted in the values of its BY parts walked for each period and in the
# dates it examines (see _walk and _cost): an hourly series over the maximum expansion window. A filter that never
# matches would otherwise walk the whole window, or to the end of the calendar under a far UNTIL
_MAX_WORK: int = 24 * _MAX_OCCURRENCES
# A series stops at the end of the last day of the calendar, the 31/12/9999 at 23:59:59 (see CalEvent.normalize_all_day)
_LAST_DATE: datetime = datetime(MAXYEAR, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
# The span of the calendar: a period longer than it has no second one, and would overflow
_CALENDAR_SECONDS: int = int((datetime.max - datetime.min).total_seconds())
# The seconds of a period of the frequencies of a fixed length, an INTERVAL of 1
_PERIOD_SECONDS: dict[RecurrenceFrequency, int] = {
    RecurrenceFrequency.SECONDLY: 1,
    RecurrenceFrequency.MINUTELY: 60,
    RecurrenceFrequency.HOURLY: 3600,
    RecurrenceFrequency.DAILY: 86400,
    RecurrenceFrequency.WEEKLY: 7 * 86400,
}
_MONTHS: range = range(1, 13)


@dataclass
class _WorkBudget:
    """The work a series may still take (see _MAX_WORK), and whether it ran out: the series then stopped early."""

    left: int = _MAX_WORK
    exhausted: bool = False

    def spend(self, work: int) -> bool:
        """Take work from the budget, or tell it ran out."""
        if work > self.left:
            self.exhausted = True
            return False
        self.left -= work
        return True

_WEEKDAY_MAP: dict[str, int] = {
    "MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6,
}
_WEEKDAY_COUNT = len(_WEEKDAY_MAP.keys())


class RruleEngine:
    """
    Expands a recurring CalEvent into individual occurrences within a UTC date range.

    The dates given and returned are in UTC. A series at a time is computed in the time zone of its event, as RFC 5545
    section 3.3.10 requires: an occurrence keeps the time of day and the weekday of the start, whatever the offset of
    the zone at its date.

    Supports all FREQ values, INTERVAL, UNTIL, COUNT, BYDAY (with positional prefixes),
    BYMONTHDAY, BYMONTH, BYYEARDAY, BYWEEKNO, BYSETPOS, BYHOUR, BYMINUTE, BYSECOND,
    EXDATE, RDATE and RECURRENCE-ID overrides.

    RFC 5545 §3.3.10 - Recurrence Rule
    """

    # Public interface

    def expand(
        self,
        master: CalEvent,
        start: datetime,
        end: datetime,
        overrides: list[CalEvent] | None = None,
    ) -> list[CalEvent]:
        """Expand master into occurrences overlapping [start, end].

        RFC 5545 §3.3.10 (expansion algorithm), §3.8.4.4 (RECURRENCE-ID overrides),
        §3.8.5.1 (EXDATE filtering).

        Returns [master] unchanged if it has no recurrence_rule.
        Each generated occurrence is a copy of master with updated start/end
        and recurrence_id set to the occurrence start.
        """
        if master.recurrence_rule is None:
            return [master]

        duration: timedelta = master.duration
        budget: _WorkBudget = _WorkBudget()

        override_map: dict[datetime, CalEvent] = {}
        if overrides:
            for ov in overrides:
                if ov.recurrence_id is not None:
                    override_map[self._normalize_dt(ov.recurrence_id)] = ov
        excluded: set[datetime] = {self._normalize_dt(exdate) for exdate in master.recurrence_exceptions}

        # Two local times may give one instant, as the hour skipped in spring and the next one: it is kept once
        # (RFC 5545 section 3.8.5.3). The periods ending before the range are not computed (see _periods_before)
        occurrence_starts: list[datetime] = list(dict.fromkeys(
            self._normalize_dt(occ)
            for occ in self._generate_dates(
                rule=master.recurrence_rule, dtstart=self._local_start(master), limit=end,
                since=self._advance(start, -duration), budget=budget,
            )
        ))
        if budget.exhausted:
            logger_calendar.info("Series %s stopped early, at the bound of its work", master.uid)

        result: list[CalEvent] = []
        for occ_start in occurrence_starts:
            # A task with no due date has no end, so every occurrence stays open-ended.
            occ_end: datetime | None = (
                (self._advance(occ_start, duration) or _LAST_DATE) if master.date_end is not None else None
            )

            if occ_end is not None and occ_end < start:
                continue

            if occ_start in override_map:
                # RFC 5545 §3.8.4.4: a RECURRENCE-ID override replaces the slot,
                # even if the slot is also listed in EXDATE.
                override_event: CalEvent = override_map[occ_start]
                # A task override with no due date has no end, so it always overlaps the lower bound.
                if (
                    override_event.date_end is None or override_event.date_end >= start
                ) and override_event.require_date_start <= end:
                    result.append(override_event)
            elif occ_start in excluded:
                continue
            else:
                result.append(self._make_occurrence(master, occ_start, occ_end))

        return result

    def get_min_date(self, master: CalEvent) -> datetime:
        """Return the start of the first occurrence - always dtstart.

        RFC 5545 §3.3.10 - The recurrence set starts at DTSTART.
        """
        return master.require_date_start

    def get_max_date(self, master: CalEvent) -> datetime | None:
        """Return the end of the last occurrence, or None for an unbounded series.

        RFC 5545 §3.3.10 - UNTIL and COUNT bound the series.
        Returns None when neither is set (the recurrence extends indefinitely).
        For non-recurring events, returns date_end directly.

        Note: this method computes the actual last occurrence, not just UNTIL.
        For example, WEEKLY;BYDAY=MO;UNTIL=Thursday will return the Monday before
        Thursday, not Thursday itself.
        """
        rule: CalRecurrenceRule | None = master.recurrence_rule
        if rule is None:
            return master.date_end
        if rule.until is None and rule.count is None:
            return None
        # A series of a COUNT alone is computed from its start up to its COUNT, the bounds of the occurrences and of the
        # work stopping it as its expansion; the last occurrence before an UNTIL is looked for over the year before it,
        # a series started long before not computed from its start
        since: datetime | None = self._advance(rule.until, -timedelta(days=366)) if rule.until else None
        budget: _WorkBudget = _WorkBudget()
        dates: list[datetime] = self._generate_dates(
            rule=rule, dtstart=self._local_start(master), limit=rule.until or _LAST_DATE, since=since, budget=budget
        )
        skipped: bool = since is not None and since > master.require_date_start
        # Without an occurrence in that year, or stopped by a bound, the series ends at UNTIL at the latest
        if rule.until is not None and (budget.exhausted or len(dates) >= _MAX_OCCURRENCES or (skipped and not dates)):
            return self._advance(rule.until, master.duration) or _LAST_DATE
        if not dates:
            return master.date_end
        return self._advance(self._normalize_dt(dates[-1]), master.duration) or _LAST_DATE

    # Date generation

    def _generate_dates(
        self,
        rule: CalRecurrenceRule,
        dtstart: datetime,
        limit: datetime,
        since: datetime | None = None,
        budget: _WorkBudget | None = None,
    ) -> list[datetime]:
        """Generate the candidate occurrence datetimes up to min(UNTIL, limit), at most _MAX_OCCURRENCES of them, from
        dtstart, or from the period before ``since`` for a series without COUNT (see _periods_before), within the work
        of ``budget``.

        RFC 5545 §3.3.10 - FREQ dispatch, UNTIL, COUNT, INTERVAL;
        §3.8.5.2 - RDATE: additional dates appended after FREQ expansion.
        """
        until: datetime = rule.until if rule.until and rule.until < limit else limit
        skip: int = 0
        if since is not None and rule.count is None:
            skip = self._periods_before(rule=rule, dtstart=dtstart, since=since)
        spent: _WorkBudget = budget or _WorkBudget()

        freq: RecurrenceFrequency = rule.frequency
        if freq in (RecurrenceFrequency.SECONDLY, RecurrenceFrequency.MINUTELY, RecurrenceFrequency.HOURLY):
            dates: list[datetime] = self._gen_sub_daily(
                rule=rule, dtstart=dtstart, until=until, step=self._period(rule), skip=skip, budget=spent
            )
        elif freq == RecurrenceFrequency.DAILY:
            dates = self._gen_daily(rule=rule, dtstart=dtstart, until=until, skip=skip, budget=spent)
        elif freq == RecurrenceFrequency.WEEKLY:
            dates = self._gen_weekly(rule=rule, dtstart=dtstart, until=until, skip=skip, budget=spent)
        elif freq == RecurrenceFrequency.MONTHLY:
            dates = self._gen_monthly(rule=rule, dtstart=dtstart, until=until, skip=skip, budget=spent)
        elif freq == RecurrenceFrequency.YEARLY:
            dates = self._gen_yearly(rule=rule, dtstart=dtstart, until=until, skip=skip, budget=spent)
        else:
            logger_calendar.warning("RruleEngine: unknown FREQ=%s - expansion skipped", freq)
            dates = []

        # RFC 5545 §3.8.5.2 - RDATE
        known: set[datetime] = set(dates)
        for rdate in rule.additional_dates:
            rdate_utc: datetime = self._normalize_dt(rdate)
            if dtstart <= rdate_utc <= limit and rdate_utc not in known:
                known.add(rdate_utc)
                dates.append(rdate_utc)

        dates.sort()
        return dates[:_MAX_OCCURRENCES]

    def _periods_before(self, rule: CalRecurrenceRule, dtstart: datetime, since: datetime) -> int:
        """Return the whole periods of a series from its start to a date, but the last one: the ones before are not
        computed, so that a series started long ago keeps its occurrences, beyond the bound of the occurrences counted
        from its start. A period begins where the generator of its frequency begins its first one, INTERVAL apart."""
        try:
            local: datetime = since.astimezone(dtstart.tzinfo)
        except OverflowError:
            # Past the last day of the calendar in the time zone of the series: no period is skipped
            return 0
        if rule.frequency == RecurrenceFrequency.MONTHLY:
            periods: int = ((local.year - dtstart.year) * 12 + local.month - dtstart.month) // rule.interval
        elif rule.frequency == RecurrenceFrequency.YEARLY:
            periods = (local.year - dtstart.year) // rule.interval
        else:
            periods = (local - dtstart) // self._period(rule)
        return max(0, periods - 1)

    def _gen_sub_daily(
        self,
        rule: CalRecurrenceRule,
        dtstart: datetime,
        until: datetime,
        step: timedelta,
        skip: int,
        budget: _WorkBudget,
    ) -> list[datetime]:
        """Common generator for SECONDLY, MINUTELY and HOURLY - applies BY* as filters.

        RFC 5545 §3.3.10 - SECONDLY, MINUTELY, HOURLY frequencies.
        BY* rules (BYDAY, BYMONTH, BYMONTHDAY, BYYEARDAY, BYWEEKNO,
        BYHOUR, BYMINUTE, BYSECOND) act as filters on the generated set.
        Every candidate is examined, so a filter that never matches would walk the whole window second by second:
        the work is bounded (_MAX_WORK), a minutely or secondly series stopping earlier.
        """
        dates: list[datetime] = []
        current: datetime | None = self._advance(dtstart, step * skip)
        target_days: set[int] | None = self._parse_byday_names(rule.by_day) if rule.by_day else None
        walk: int = self._walk(rule)

        while current is not None and current <= until and len(dates) < _MAX_OCCURRENCES and budget.spend(walk):
            passes: bool = True
            if target_days is not None and current.weekday() not in target_days:
                passes = False
            if rule.by_month and current.month not in rule.by_month:
                passes = False
            if rule.by_month_day and not self._matches_bymonthday(current, rule.by_month_day):
                passes = False
            if rule.by_year_day and not self._matches_byyearday(current, rule.by_year_day):
                passes = False
            if rule.by_week_no and not self._matches_byweekno(current, rule.by_week_no):
                passes = False
            if rule.by_hour and current.hour not in rule.by_hour:
                passes = False
            if rule.by_minute and current.minute not in rule.by_minute:
                passes = False
            if rule.by_second and current.second not in rule.by_second:
                passes = False
            if passes:
                dates.append(current)
                if len(dates) >= self._wanted(rule):
                    break
            current = self._advance(current, step)

        return dates

    def _gen_daily(  # pylint: disable=too-many-branches,too-many-locals
        self,
        rule: CalRecurrenceRule,
        dtstart: datetime,
        until: datetime,
        skip: int,
        budget: _WorkBudget,
    ) -> list[datetime]:
        """RFC 5545 §3.3.10 - DAILY frequency.

        BYHOUR/BYMINUTE/BYSECOND expand each day into multiple occurrences.
        BYSETPOS selects within the day's set of matches.
        Other BY* rules (BYDAY, BYMONTH, BYMONTHDAY, BYYEARDAY, BYWEEKNO) act as filters.
        """
        dates: list[datetime] = []
        hours: list[int] = rule.by_hour or [dtstart.hour]
        minutes: list[int] = rule.by_minute or [dtstart.minute]
        seconds: list[int] = rule.by_second or [dtstart.second]
        target_days: set[int] | None = self._parse_byday_names(rule.by_day) if rule.by_day else None
        per_day: int = self._walk(rule) + self._cost(rule)

        # Anchor to midnight so time expansion can generate times earlier than dtstart's time
        current: datetime | None = self._advance(
            dtstart.replace(hour=0, minute=0, second=0, microsecond=0), self._period(rule) * skip
        )

        while current is not None and current <= until and len(dates) < _MAX_OCCURRENCES and budget.spend(per_day):
            day_matches: list[datetime] = []
            for h in hours:
                for m in minutes:
                    for s in seconds:
                        c: datetime = current.replace(hour=h, minute=m, second=s)
                        if target_days is not None and c.weekday() not in target_days:
                            continue
                        if rule.by_month and c.month not in rule.by_month:
                            continue
                        if rule.by_month_day and not self._matches_bymonthday(c, rule.by_month_day):
                            continue
                        if rule.by_year_day and not self._matches_byyearday(c, rule.by_year_day):
                            continue
                        if rule.by_week_no and not self._matches_byweekno(c, rule.by_week_no):
                            continue
                        day_matches.append(c)

            # A day given twice is one occurrence, counted once by COUNT and BYSETPOS (RFC 5545 section 3.8.5.3)
            day_matches = sorted(set(day_matches))
            if rule.by_set_pos and day_matches:
                day_matches = self._apply_bysetpos(day_matches, rule.by_set_pos)

            # BYSETPOS chooses among the whole period, before its bounds
            for c in sorted(day_matches):
                if c < dtstart or c > until:
                    continue
                dates.append(c)
                if len(dates) >= self._wanted(rule):
                    return dates

            current = self._advance(current, self._period(rule))

        return dates

    def _gen_weekly(  # pylint: disable=too-many-branches,too-many-locals,too-many-nested-blocks
        self,
        rule: CalRecurrenceRule,
        dtstart: datetime,
        until: datetime,
        skip: int,
        budget: _WorkBudget,
    ) -> list[datetime]:
        """RFC 5545 §3.3.10 - WEEKLY frequency.

        BYDAY specifies which weekdays recur within the week.
        WKST defines the first day of the week (default MO), which determines
        week boundaries when INTERVAL > 1.
        BYSETPOS selects within the week's set of matches.
        """
        dates: list[datetime] = []
        hours: list[int] = rule.by_hour or [dtstart.hour]
        minutes: list[int] = rule.by_minute or [dtstart.minute]
        seconds: list[int] = rule.by_second or [dtstart.second]

        if not rule.by_day:
            per_week: int = self._walk(rule) + self._cost(rule)
            current: datetime | None = self._advance(
                dtstart.replace(hour=0, minute=0, second=0, microsecond=0), self._period(rule) * skip
            )
            while current is not None and current <= until and len(dates) < _MAX_OCCURRENCES and budget.spend(per_week):
                week_matches: list[datetime] = []
                for h in hours:
                    for m in minutes:
                        for s in seconds:
                            c: datetime = current.replace(hour=h, minute=m, second=s)
                            if rule.by_month and c.month not in rule.by_month:
                                continue
                            if rule.by_year_day and not self._matches_byyearday(c, rule.by_year_day):
                                continue
                            week_matches.append(c)
                week_matches = sorted(set(week_matches))
                if rule.by_set_pos and week_matches:
                    week_matches = self._apply_bysetpos(week_matches, rule.by_set_pos)
                for c in sorted(week_matches):
                    if c < dtstart or c > until:
                        continue
                    dates.append(c)
                    if len(dates) >= self._wanted(rule):
                        return dates
                current = self._advance(current, self._period(rule))
            return dates

        target_days: set[int] = self._parse_byday_names(rule.by_day)
        wk_start_wd: int = _WEEKDAY_MAP.get(rule.week_start, 0)
        days_back: int = (dtstart.weekday() - wk_start_wd) % _WEEKDAY_COUNT
        week_cursor: datetime | None = self._advance(
            (dtstart - timedelta(days=days_back)).replace(hour=0, minute=0, second=0, microsecond=0),
            self._period(rule) * skip,
        )
        per_week = self._walk(rule) + len(target_days) * self._cost(rule)

        while (
            week_cursor is not None and week_cursor <= until and len(dates) < _MAX_OCCURRENCES
            and budget.spend(per_week)
        ):
            week_matches = []
            for day_off in range(_WEEKDAY_COUNT):
                day_base: datetime | None = self._advance(week_cursor, timedelta(days=day_off))
                if day_base is None:
                    break
                if day_base.weekday() not in target_days:
                    continue
                for h in hours:
                    for m in minutes:
                        for s in seconds:
                            c = day_base.replace(hour=h, minute=m, second=s)
                            if rule.by_month and c.month not in rule.by_month:
                                continue
                            if rule.by_year_day and not self._matches_byyearday(c, rule.by_year_day):
                                continue
                            week_matches.append(c)

            week_matches = sorted(set(week_matches))
            if rule.by_set_pos and week_matches:
                week_matches = self._apply_bysetpos(week_matches, rule.by_set_pos)

            for c in sorted(week_matches):
                if c < dtstart or c > until:
                    continue
                dates.append(c)
                if len(dates) >= self._wanted(rule):
                    return dates

            week_cursor = self._advance(week_cursor, self._period(rule))

        return dates

    def _gen_monthly(
        self,
        rule: CalRecurrenceRule,
        dtstart: datetime,
        until: datetime,
        skip: int,
        budget: _WorkBudget,
    ) -> list[datetime]:
        """RFC 5545 §3.3.10 - MONTHLY frequency.

        BYMONTHDAY and BYDAY (with optional positional prefix) determine which
        days of the month match. BYHOUR/BYMINUTE/BYSECOND further expand by time.
        BYSETPOS selects within the month's set of matches.
        """
        dates: list[datetime] = []
        month_cursor: datetime | None = self._add_months(dtstart.replace(day=1), rule.interval * skip)
        walk: int = self._month_walk(rule)
        cost: int = self._cost(rule)

        while (
            month_cursor is not None and month_cursor <= until and len(dates) < _MAX_OCCURRENCES and budget.spend(walk)
        ):
            if not rule.by_month or month_cursor.month in rule.by_month:
                matches: list[datetime] = self._month_matches(rule=rule, month_base=month_cursor, dtstart=dtstart)
                if not budget.spend(len(matches) * cost):
                    break
                matches = sorted(set(self._expand_by_time(matches=matches, rule=rule, dtstart=dtstart)))
                if rule.by_set_pos and matches:
                    matches = self._apply_bysetpos(matches, rule.by_set_pos)
                for c in sorted(matches):
                    if c < dtstart or c > until:
                        continue
                    if rule.by_year_day and not self._matches_byyearday(c, rule.by_year_day):
                        continue
                    dates.append(c)
                    if len(dates) >= self._wanted(rule):
                        return dates
            month_cursor = self._add_months(month_cursor, rule.interval)

        return dates

    def _month_matches(
        self,
        rule: CalRecurrenceRule,
        month_base: datetime,
        dtstart: datetime,
    ) -> list[datetime]:
        """Datetimes within month_base's month that match BYMONTHDAY or BYDAY.

        RFC 5545 §3.3.10 - BYMONTHDAY (positive and negative values),
        BYDAY with and without positional prefix.
        """
        year: int = month_base.year
        month: int = month_base.month
        days_in_month: int = _monthrange(year, month)[1]

        if rule.by_month_day:
            matches: list[datetime] = []
            for mday in rule.by_month_day:
                actual: int = mday if mday > 0 else days_in_month + mday + 1
                if 1 <= actual <= days_in_month:
                    try:
                        matches.append(month_base.replace(day=actual))
                    except ValueError:
                        pass
            if not rule.by_day:
                return matches
            # BYDAY limits the days of BYMONTHDAY, a rank counted in the month: its days are computed once
            named: set[int] = {
                day.day for day in self._month_weekdays(rule=rule, month_base=month_base, dtstart=dtstart)
            }
            return [match for match in matches if match.day in named]

        if rule.by_day:
            return self._month_weekdays(rule=rule, month_base=month_base, dtstart=dtstart)

        if dtstart.day <= days_in_month:
            return [month_base.replace(day=dtstart.day)]
        return []

    def _month_weekdays(self, rule: CalRecurrenceRule, month_base: datetime, dtstart: datetime) -> list[datetime]:
        """Return the days of month_base's month its BYDAY names, at the time of dtstart, a rank counted in the month.

        RFC 5545 §3.3.10 - BYDAY with and without positional prefix.
        """
        matches: list[datetime] = []
        for day_str in rule.by_day or []:
            position: int | None
            wd: int | None
            position, wd = self._parse_byday_entry(day_str)
            if wd is None:
                continue
            if position is not None:
                c: datetime | None = self._nth_weekday_in_month(month_base, wd, position, dtstart)
                if c is not None:
                    matches.append(c)
            else:
                matches.extend(self._all_weekdays_in_month(month_base, wd, dtstart))
        return matches

    def _gen_yearly(
        self,
        rule: CalRecurrenceRule,
        dtstart: datetime,
        until: datetime,
        skip: int,
        budget: _WorkBudget,
    ) -> list[datetime]:
        """RFC 5545 §3.3.10 - YEARLY frequency.

        Matching priority: BYWEEKNO > BYYEARDAY > default (BYMONTH + BYMONTHDAY/BYDAY).
        BYHOUR/BYMINUTE/BYSECOND expand matches by time after day-level selection.
        BYSETPOS selects within the year's set of matches.
        """
        dates: list[datetime] = []
        year: int = dtstart.year + rule.interval * skip
        # The local year of the limit may be the next one, east of UTC: the dates after it are filtered below
        last_year: int = min(until.year + 1, MAXYEAR)
        walk: int = self._month_walk(rule) * len(rule.by_month or _MONTHS)
        cost: int = self._cost(rule)

        while year <= last_year and len(dates) < _MAX_OCCURRENCES and budget.spend(walk):
            if rule.by_week_no:
                year_matches: list[datetime] = self._year_matches_byweekno(rule, year, dtstart)
            elif rule.by_year_day:
                year_matches = self._year_matches_byyearday(rule, year, dtstart)
            else:
                year_matches = self._year_matches_default(rule, year, dtstart)

            if not budget.spend(len(year_matches) * cost):
                break
            year_matches = sorted(set(self._expand_by_time(matches=year_matches, rule=rule, dtstart=dtstart)))
            if rule.by_set_pos and year_matches:
                year_matches = self._apply_bysetpos(year_matches, rule.by_set_pos)

            for c in sorted(year_matches):
                if c < dtstart or c > until:
                    continue
                dates.append(c)
                if len(dates) >= self._wanted(rule):
                    return dates

            year += rule.interval

        return dates

    def _year_matches_byweekno(
        self,
        rule: CalRecurrenceRule,
        year: int,
        dtstart: datetime,
    ) -> list[datetime]:
        """Datetimes matching BYWEEKNO + optional BYDAY for a given year.

        RFC 5545 §3.3.10 - BYWEEKNO: ordinal week numbers per ISO 8601
        (week starting Monday, week 1 contains the first Thursday of the year).
        """
        target_weekdays: set[int] = self._parse_byday_names(rule.by_day) if rule.by_day else {dtstart.weekday()}
        matches: list[datetime] = []
        assert rule.by_week_no is not None
        weeks: int = RruleEngine._weeks_in_year(year)
        for week_no in rule.by_week_no:
            for wd in target_weekdays:
                iso_day: int = wd + 1  # ISO: 1=Mon ... 7=Sun
                try:
                    # A negative week counts from the last one of the year
                    d: _date = _date.fromisocalendar(year, week_no if week_no > 0 else weeks + week_no + 1, iso_day)
                    matches.append(datetime(
                        d.year, d.month, d.day,
                        dtstart.hour, dtstart.minute, dtstart.second,
                        tzinfo=dtstart.tzinfo,
                    ))
                except (ValueError, OverflowError):
                    pass  # week_no does not exist in this year (e.g. week 53)
        return matches

    def _year_matches_byyearday(
        self,
        rule: CalRecurrenceRule,
        year: int,
        dtstart: datetime,
    ) -> list[datetime]:
        """Datetimes matching BYYEARDAY + optional BYDAY / BYMONTH filters for a given year.

        RFC 5545 §3.3.10 - BYYEARDAY: valid values +1..+366 and -366..-1;
        negative values count from the last day of the year.
        """
        target_weekdays: set[int] | None = self._parse_byday_names(rule.by_day) if rule.by_day else None
        n: int = self._days_in_year(year)
        matches: list[datetime] = []
        assert rule.by_year_day is not None
        for yd in rule.by_year_day:
            actual: int = yd if yd > 0 else n + yd + 1
            if not 1 <= actual <= n:
                continue
            try:
                d: _date = _date(year, 1, 1) + timedelta(days=actual - 1)
                match: datetime = datetime(
                    d.year, d.month, d.day,
                    dtstart.hour, dtstart.minute, dtstart.second,
                    tzinfo=dtstart.tzinfo,
                )
            except ValueError:
                continue
            if target_weekdays is not None and match.weekday() not in target_weekdays:
                continue
            if rule.by_month and match.month not in rule.by_month:
                continue
            matches.append(match)
        return matches

    def _year_matches_default(
        self,
        rule: CalRecurrenceRule,
        year: int,
        dtstart: datetime,
    ) -> list[datetime]:
        """Datetimes matching BYMONTH + BYMONTHDAY / BYDAY for a given year, or same date as dtstart.

        RFC 5545 §3.3.10 - YEARLY with BYMONTH, BYMONTHDAY, BYDAY;
        falls back to the same month/day as dtstart when no BY* rules are set.
        BYMONTHDAY without BYMONTH gives its days in every month; BYDAY alone, the days of the year it names.
        """
        if rule.by_day and not rule.by_month and not rule.by_month_day:
            return self._year_weekdays(rule, year, dtstart)
        target_months: Iterable[int] = rule.by_month or (_MONTHS if rule.by_month_day else [dtstart.month])
        matches: list[datetime] = []
        for month in target_months:
            try:
                month_base: datetime = dtstart.replace(year=year, month=month, day=1)
            except (ValueError, OverflowError):
                continue
            if rule.by_month_day or rule.by_day:
                matches.extend(self._month_matches(rule=rule, month_base=month_base, dtstart=dtstart))
            else:
                try:
                    matches.append(dtstart.replace(year=year, month=month))
                except ValueError:
                    pass
        return matches

    @staticmethod
    def _year_weekdays(rule: CalRecurrenceRule, year: int, dtstart: datetime) -> list[datetime]:
        """Return the days of a year its BYDAY names, at the time of dtstart, a rank counted in the year: a yearly
        series without BYMONTH nor BYMONTHDAY (RFC 5545 section 3.3.10)."""
        first: _date = _date(year, 1, 1)
        days: list[_date] = [first + timedelta(days=offset) for offset in range(RruleEngine._days_in_year(year))]
        matches: list[datetime] = []
        for entry in rule.by_day or []:
            position: int | None
            weekday: int | None
            position, weekday = RruleEngine._parse_byday_entry(entry)
            named: list[_date] = [day for day in days if day.weekday() == weekday]
            if position is not None:
                named = [named[position - 1 if position > 0 else position]] if 0 < abs(position) <= len(named) else []
            matches.extend(
                datetime(day.year, day.month, day.day, dtstart.hour, dtstart.minute, dtstart.second,
                         tzinfo=dtstart.tzinfo)
                for day in named
            )
        return matches

    # Helpers

    @staticmethod
    def _local_start(master: CalEvent) -> datetime:
        """Return the start of a series in the time zone of its event, where its occurrences are computed. An all-day
        series stays in UTC, where its days are stored at midnight."""
        if master.all_day:
            return master.require_date_start
        return to_tz(master.require_date_start, master.timezone)

    @staticmethod
    def _normalize_dt(dt: datetime) -> datetime:
        # RFC 5545 §3.3.5 - DATE-TIME: all comparisons use UTC-aware datetimes
        return to_utc(dt)

    @staticmethod
    def _make_occurrence(master: CalEvent, start: datetime, end: datetime | None) -> CalEvent:
        # RFC 5545 §3.8.4.4 - RECURRENCE-ID: each generated occurrence carries the
        # original occurrence datetime as its recurrence identifier
        return dataclasses.replace(
            master,
            date_start=start,
            date_end=end,
            recurrence_id=start,
            recurrence_exceptions=[],
        )

    @staticmethod
    def _advance(dt: datetime, step: timedelta) -> datetime | None:
        """Return the date a step after another, or None past the last date of the calendar (see _LAST_DATE)."""
        try:
            return dt + step
        except OverflowError:
            return None

    @staticmethod
    def _add_months(dt: datetime, n: int) -> datetime | None:
        """Advance by n months, clamping day to last valid day of the target month, or None past the year 9999.

        RFC 5545 §3.3.10 - MONTHLY frequency: when the day exceeds the month length,
        it is clamped to the last day of the month.
        """
        total: int = (dt.year * 12 + dt.month - 1) + n
        year: int
        month_idx: int
        year, month_idx = divmod(total, 12)
        if year > MAXYEAR:
            return None
        month: int = month_idx + 1
        max_day: int = _monthrange(year, month)[1]
        return dt.replace(year=year, month=month, day=min(dt.day, max_day))

    @staticmethod
    def _days_in_year(year: int) -> int:
        # RFC 5545 §3.3.10 - BYYEARDAY: leap year has 366 days
        return 366 if _isleap(year) else 365

    @staticmethod
    def _day_of_year(dt: datetime) -> int:
        # RFC 5545 §3.3.10 - BYYEARDAY: 1-based day-of-year index
        return dt.timetuple().tm_yday

    @staticmethod
    def _matches_bymonthday(dt: datetime, by_month_day: list[int]) -> bool:
        # RFC 5545 §3.3.10 - BYMONTHDAY: valid values +1..+31 and -31..-1
        # Negative values count backwards from the last day of the month
        days_in_month: int = _monthrange(dt.year, dt.month)[1]
        for mday in by_month_day:
            actual: int = mday if mday > 0 else days_in_month + mday + 1
            if dt.day == actual:
                return True
        return False

    @staticmethod
    def _matches_byyearday(dt: datetime, by_year_day: list[int]) -> bool:
        # RFC 5545 §3.3.10 - BYYEARDAY: valid values +1..+366 and -366..-1
        # Negative values count backwards from the last day of the year
        doy: int = RruleEngine._day_of_year(dt)
        n: int = RruleEngine._days_in_year(dt.year)
        for yd in by_year_day:
            actual: int = yd if yd > 0 else n + yd + 1
            if doy == actual:
                return True
        return False

    @staticmethod
    def _matches_byweekno(dt: datetime, by_week_no: list[int]) -> bool:
        # RFC 5545 §3.3.10 - BYWEEKNO: week numbering per ISO 8601, a negative week counting from the last one
        year, week, _ = dt.isocalendar()
        return week in by_week_no or week - RruleEngine._weeks_in_year(year) - 1 in by_week_no

    @staticmethod
    def _weeks_in_year(year: int) -> int:
        """Return the ISO weeks of a year, 52 or 53: the week of December 28 is always its last one."""
        return _date(year, 12, 28).isocalendar()[1]

    @staticmethod
    def _parse_byday_entry(s: str) -> tuple[int | None, int | None]:
        """Parse a BYDAY entry like 'MO', '1MO' or '-1FR' into (position, weekday_int).

        RFC 5545 §3.3.10 - BYDAY: an optional signed integer prefix specifies the
        nth occurrence of that weekday within the month (MONTHLY) or year (YEARLY).
        """
        day_name: str = s[-2:].upper()
        wd: int | None = _WEEKDAY_MAP.get(day_name)
        if wd is None:
            return None, None
        prefix: str = s[:-2]
        # A sign with no rank, which the parser of the iCalendar text lets through, names the weekday alone
        position: int | None = int(prefix) if prefix.strip("+-") else None
        return position, wd

    @staticmethod
    def _parse_byday_names(by_day: list[str]) -> set[int]:
        """Extract weekday integers from BYDAY entries, ignoring positional prefixes.

        RFC 5545 §3.3.10 - BYDAY
        """
        result: set[int] = set()
        for s in by_day:
            _, wd = RruleEngine._parse_byday_entry(s)
            if wd is not None:
                result.add(wd)
        return result

    @staticmethod
    def _nth_weekday_in_month(base: datetime, weekday: int, n: int, dtstart: datetime) -> datetime | None:
        """Return the nth occurrence (1=first, -1=last) of weekday in base's month, or None if out of range.

        RFC 5545 §3.3.10 - BYDAY with positional prefix in MONTHLY context
        """
        year: int = base.year
        month: int = base.month
        all_days: list[datetime] = []
        for day in range(1, _monthrange(year, month)[1] + 1):
            try:
                c: datetime = datetime(
                    year, month, day,
                    dtstart.hour, dtstart.minute, dtstart.second,
                    tzinfo=dtstart.tzinfo,
                )
            except ValueError:
                continue
            if c.weekday() == weekday:
                all_days.append(c)
        if not all_days:
            return None
        if 0 < n <= len(all_days):
            return all_days[n - 1]
        if n < 0 and abs(n) <= len(all_days):
            return all_days[n]
        return None

    @staticmethod
    def _all_weekdays_in_month(base: datetime, weekday: int, dtstart: datetime) -> list[datetime]:
        """Return all occurrences of weekday in base's month, preserving dtstart's time.

        RFC 5545 §3.3.10 - BYDAY without positional prefix in MONTHLY context
        """
        year: int = base.year
        month: int = base.month
        result: list[datetime] = []
        for day in range(1, _monthrange(year, month)[1] + 1):
            try:
                c: datetime = datetime(
                    year, month, day,
                    dtstart.hour, dtstart.minute, dtstart.second,
                    tzinfo=dtstart.tzinfo,
                )
            except ValueError:
                continue
            if c.weekday() == weekday:
                result.append(c)
        return result

    @staticmethod
    def _period(rule: CalRecurrenceRule) -> timedelta:
        """Return the length of a period of a series of a fixed one, from SECONDLY to WEEKLY: an INTERVAL longer than
        the calendar is bounded to it, the series having no second period either."""
        return timedelta(seconds=min(rule.interval * _PERIOD_SECONDS[rule.frequency], _CALENDAR_SECONDS))

    @staticmethod
    def _wanted(rule: CalRecurrenceRule) -> int:
        """Return the occurrences a series computes at most: its COUNT, within the bound of the occurrences."""
        return min(rule.count or _MAX_OCCURRENCES, _MAX_OCCURRENCES)

    @staticmethod
    def _walk(rule: CalRecurrenceRule) -> int:
        """Return the work a date of a sub-daily series, or a period of another one before any date, takes against
        _MAX_WORK: the values of the BY parts it walks once. BYDAY is read into a set beforehand."""
        parts: list[list[int] | None] = [
            rule.by_month_day, rule.by_month, rule.by_year_day, rule.by_week_no, rule.by_set_pos,
            rule.by_hour, rule.by_minute, rule.by_second,
        ]
        return 1 + sum(len(values) for values in parts if values)

    @staticmethod
    def _month_walk(rule: CalRecurrenceRule) -> int:
        """Return the work a month of a monthly or yearly series takes before any date, against _MAX_WORK: _walk, and
        the days of the month each BYDAY value walks."""
        return RruleEngine._walk(rule) + 31 * len(rule.by_day or [])

    @staticmethod
    def _cost(rule: CalRecurrenceRule) -> int:
        """Return the work a date a series examines takes, counted against _MAX_WORK: each time of day BYHOUR,
        BYMINUTE and BYSECOND give it, compared to the values of the parts that filter it."""
        times: int = len(rule.by_hour or [0]) * len(rule.by_minute or [0]) * len(rule.by_second or [0])
        filters: list[list[int] | None] = [rule.by_month, rule.by_month_day, rule.by_year_day, rule.by_week_no]
        return times * (1 + sum(len(values) for values in filters if values))

    @staticmethod
    def _expand_by_time(matches: list[datetime], rule: CalRecurrenceRule, dtstart: datetime) -> list[datetime]:
        """Expand each match by BYHOURxBYMINUTExBYSECOND when any of these are set.

        RFC 5545 §3.3.10 - BYHOUR, BYMINUTE, BYSECOND: for frequencies coarser than
        the component (e.g. DAILY+BYHOUR), each period generates one occurrence per
        combination of the specified values.
        """
        if not rule.by_hour and not rule.by_minute and not rule.by_second:
            return matches
        hours: list[int] = rule.by_hour or [dtstart.hour]
        minutes: list[int] = rule.by_minute or [dtstart.minute]
        seconds: list[int] = rule.by_second or [dtstart.second]
        result: list[datetime] = []
        for dt in matches:
            for h in hours:
                for m in minutes:
                    for s in seconds:
                        result.append(dt.replace(hour=h, minute=m, second=s))
        return result

    @staticmethod
    def _apply_bysetpos(matches: list[datetime], by_set_pos: list[int]) -> list[datetime]:
        """Select specific positions from a set of matches.

        RFC 5545 §3.3.10 - BYSETPOS: applies to the complete set of recurrence
        instances generated by the BY* rules for a given recurrence period.
        Positive values count from the start, negative from the end.
        """
        n: int = len(matches)
        result: list[datetime] = []
        for pos in by_set_pos:
            if 1 <= pos <= n:
                result.append(matches[pos - 1])
            elif -n <= pos <= -1:
                result.append(matches[pos])
        return result
