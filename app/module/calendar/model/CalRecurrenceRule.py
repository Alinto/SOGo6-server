from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.utils.datetime.DateTimeUtils import to_utc


@dataclass
class CalRecurrenceRule:  # pylint: disable=too-many-instance-attributes
    """Recurrence rule for a repeating calendar event (RFC 5545 §3.8.5.3 RRULE)."""
    # RFC 5545 §3.3.10 FREQ - base recurrence frequency (DAILY, WEEKLY...)
    frequency: RecurrenceFrequency
    # RFC 5545 §3.3.10 INTERVAL - multiplier for FREQ (e.g. INTERVAL=2 WEEKLY = every 2 weeks)
    interval: int = 1
    # RFC 5545 §3.3.10 UNTIL - UTC datetime at which the recurrence ends (inclusive).
    # Naive datetimes are coerced to UTC in __post_init__; tz-aware values are converted to UTC.
    until: datetime | None = None
    # RFC 5545 §3.3.10 COUNT - maximum number of occurrences; mutually exclusive with UNTIL
    count: int | None = None
    # RFC 5545 §3.3.10 BYDAY - day-of-week list, e.g. ["MO", "WE"] or ["1MO"] (first Monday)
    by_day: list[str] | None = None
    # RFC 5545 §3.3.10 BYMONTHDAY - day-of-month list, e.g. [1, 15] or [-1] (last day)
    by_month_day: list[int] | None = None
    # RFC 5545 §3.3.10 BYMONTH - month list (1-12)
    by_month: list[int] | None = None
    # RFC 5545 §3.3.10 BYYEARDAY - day-of-year list, e.g. [1, 365] or [-1]
    by_year_day: list[int] | None = None
    # RFC 5545 §3.3.10 BYWEEKNO - ISO week-number list (1-53 or negative)
    by_week_no: list[int] | None = None
    # RFC 5545 §3.3.10 BYSETPOS - selects the nth occurrence within the computed set
    by_set_pos: list[int] | None = None
    # RFC 5545 §3.3.10 BYHOUR - hour list (0-23)
    by_hour: list[int] | None = None
    # RFC 5545 §3.3.10 BYMINUTE - minute list (0-59)
    by_minute: list[int] | None = None
    # RFC 5545 §3.3.10 BYSECOND - second list (0-60)
    by_second: list[int] | None = None
    # RFC 5545 §3.3.10 WKST - week start day (default MO per RFC)
    week_start: str = "MO"
    # RFC 5545 §3.8.5.2 RDATE - additional explicit occurrence datetimes outside the rule
    additional_dates: list[datetime] = field(default_factory=list)

    def __post_init__(self) -> None:
        # RFC 5545 §3.3.10 - UNTIL must be in UTC when DTSTART is tz-aware. Coerce here so callers
        # cannot store a naive or non-UTC value that would silently break expansion.
        if self.until is not None:
            self.until = to_utc(self.until)
        self.additional_dates = [to_utc(d) for d in self.additional_dates]

    def only_shortens(self, previous: CalRecurrenceRule) -> bool:
        """True when this rule gives no instance the previous one did not give at the same time: the same rule, ended
        earlier by its UNTIL or its COUNT, with fewer additional dates. Such a change reschedules no instance (RFC 6638
        section 3.2.8). A COUNT turned into an UNTIL, or the reverse, is not compared and counts as a change."""
        bounds: dict[str, Any] = {"until": self.until, "count": self.count, "additional_dates": self.additional_dates}
        if replace(previous, **bounds) != self or not set(self.additional_dates) <= set(previous.additional_dates):
            return False
        if (self.until, self.count) == (previous.until, previous.count):
            return True
        if previous.until is None and previous.count is None:
            return True
        if self.count is not None and previous.count is not None:
            return self.count <= previous.count
        if self.until is not None and previous.until is not None:
            return self.until <= previous.until
        return False

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dict representation of this rule.

        Only non-None / non-empty optional fields are included.
        Datetimes are formatted as ISO 8601 UTC strings (e.g. 2026-12-31T00:00:00+00:00).
        The frequency enum is stored as its lowercase string value.
        """
        d: dict[str, Any] = {"frequency": self.frequency.value, "interval": self.interval}
        if self.until is not None:
            d["until"] = self.until.isoformat()
        if self.count is not None:
            d["count"] = self.count
        if self.by_day:
            d["by_day"] = self.by_day
        if self.by_month_day:
            d["by_month_day"] = self.by_month_day
        if self.by_month:
            d["by_month"] = self.by_month
        if self.by_year_day:
            d["by_year_day"] = self.by_year_day
        if self.by_week_no:
            d["by_week_no"] = self.by_week_no
        if self.by_set_pos:
            d["by_set_pos"] = self.by_set_pos
        if self.by_hour:
            d["by_hour"] = self.by_hour
        if self.by_minute:
            d["by_minute"] = self.by_minute
        if self.by_second:
            d["by_second"] = self.by_second
        if self.week_start != "MO":
            d["week_start"] = self.week_start
        return d
