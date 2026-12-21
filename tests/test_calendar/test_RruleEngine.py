"""
Unit tests for RruleEngine.

Covers: no RRULE, DAILY, WEEKLY+BYDAY, MONTHLY, YEARLY,
UNTIL, COUNT, EXDATE, RECURRENCE-ID override, RDATE,
SECONDLY, HOURLY, BYYEARDAY, BYWEEKNO.
All datetimes are UTC.
"""
from datetime import datetime, timedelta, timezone

import pytest

from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.module.calendar.rrule.RruleEngine import RruleEngine

_UTC = timezone.utc


def _dt(year, month, day, hour=9):
    return datetime(year, month, day, hour, tzinfo=_UTC)


def _master(dtstart, dtend, rule=None, exceptions=None):
    return CalEvent(
        uid="series@test",
        title="Recurring",
        date_start=dtstart,
        date_end=dtend,
        recurrence_rule=rule,
        recurrence_exceptions=exceptions or [],
    )


def _rule(freq, **kwargs):
    return CalRecurrenceRule(frequency=freq, **kwargs)


@pytest.fixture
def engine():
    return RruleEngine()


def test_no_rrule(engine):
    master = _master(_dt(2026, 1, 5), _dt(2026, 1, 5, 10))
    assert engine.expand(master, _dt(2026, 1, 1), _dt(2026, 1, 31)) == [master]


# DAILY

def test_daily_basic(engine):
    master = _master(_dt(2026, 1, 5), _dt(2026, 1, 5, 10), rule=_rule(RecurrenceFrequency.DAILY))
    result = engine.expand(master, _dt(2026, 1, 5), _dt(2026, 1, 9))
    starts = [e.date_start for e in result]
    assert len(result) == 5
    assert _dt(2026, 1, 5) in starts
    assert _dt(2026, 1, 9) in starts


def test_daily_mid_series_window(engine):
    # Series starts Jan 1; window opens Jan 5 - occurrences Jan 1-4 must be absent.
    master = _master(_dt(2026, 1, 1), _dt(2026, 1, 1, 10), rule=_rule(RecurrenceFrequency.DAILY))
    result = engine.expand(master, _dt(2026, 1, 5), _dt(2026, 1, 7))
    starts = [e.date_start for e in result]
    assert _dt(2026, 1, 4) not in starts
    assert _dt(2026, 1, 5) in starts
    assert _dt(2026, 1, 7) in starts
    assert len(result) == 3


def test_daily_until(engine):
    until = _dt(2026, 1, 7)
    master = _master(
        _dt(2026, 1, 5), _dt(2026, 1, 5, 10),
        rule=_rule(RecurrenceFrequency.DAILY, until=until),
    )
    result = engine.expand(master, _dt(2026, 1, 1), _dt(2026, 1, 31))
    assert all(e.date_start <= until for e in result)
    assert len(result) == 3  # Jan 5, 6, 7


def test_daily_count(engine):
    master = _master(
        _dt(2026, 1, 5), _dt(2026, 1, 5, 10),
        rule=_rule(RecurrenceFrequency.DAILY, count=3),
    )
    assert len(engine.expand(master, _dt(2026, 1, 1), _dt(2026, 12, 31))) == 3


def test_out_of_range_empty(engine):
    master = _master(
        _dt(2026, 1, 5), _dt(2026, 1, 5, 10),
        rule=_rule(RecurrenceFrequency.DAILY, count=3),
    )
    assert engine.expand(master, _dt(2026, 3, 1), _dt(2026, 3, 31)) == []


# WEEKLY

def test_weekly_byday(engine):
    # Jan 5 2026 = Monday. MO: Jan 5, 12 - WE: Jan 7, 14
    master = _master(
        _dt(2026, 1, 5), _dt(2026, 1, 5, 10),
        rule=_rule(RecurrenceFrequency.WEEKLY, by_day=["MO", "WE"]),
    )
    result = engine.expand(master, _dt(2026, 1, 5), _dt(2026, 1, 14))
    starts = [e.date_start for e in result]
    assert _dt(2026, 1, 5) in starts
    assert _dt(2026, 1, 7) in starts
    assert _dt(2026, 1, 12) in starts
    assert _dt(2026, 1, 14) in starts
    assert len(result) == 4


def test_weekly_no_byday(engine):
    # Jan 5 = Mon; should repeat every Monday.
    master = _master(
        _dt(2026, 1, 5), _dt(2026, 1, 5, 10),
        rule=_rule(RecurrenceFrequency.WEEKLY),
    )
    result = engine.expand(master, _dt(2026, 1, 1), _dt(2026, 1, 26))
    starts = [e.date_start for e in result]
    assert _dt(2026, 1, 5) in starts
    assert _dt(2026, 1, 12) in starts
    assert _dt(2026, 1, 19) in starts
    assert _dt(2026, 1, 26) in starts
    assert len(result) == 4


# MONTHLY

def test_monthly_same_day(engine):
    master = _master(
        _dt(2026, 1, 15), _dt(2026, 1, 15, 10),
        rule=_rule(RecurrenceFrequency.MONTHLY),
    )
    result = engine.expand(master, _dt(2026, 1, 1), _dt(2026, 4, 30))
    assert all(e.date_start.day == 15 for e in result)
    assert len(result) == 4


def test_monthly_bymonthday(engine):
    master = _master(
        _dt(2026, 1, 1), _dt(2026, 1, 1, 10),
        rule=_rule(RecurrenceFrequency.MONTHLY, by_month_day=[10]),
    )
    result = engine.expand(master, _dt(2026, 1, 1), _dt(2026, 3, 31))
    starts = [e.date_start for e in result]
    assert all(e.date_start.day == 10 for e in result)
    assert _dt(2026, 1, 10) in starts
    assert _dt(2026, 2, 10) in starts
    assert _dt(2026, 3, 10) in starts


def test_monthly_byday_positional(engine):
    # FREQ=MONTHLY;BYDAY=1MO -> first Monday of each month.
    # First Monday Jan 2026 = Jan 5; Feb = Feb 2; Mar = Mar 2
    master = _master(
        _dt(2026, 1, 1), _dt(2026, 1, 1, 10),
        rule=_rule(RecurrenceFrequency.MONTHLY, by_day=["1MO"]),
    )
    result = engine.expand(master, _dt(2026, 1, 1), _dt(2026, 3, 31))
    starts = [e.date_start for e in result]
    assert all(e.date_start.weekday() == 0 for e in result)  # all Mondays
    assert _dt(2026, 1, 5) in starts
    assert _dt(2026, 2, 2) in starts
    assert _dt(2026, 3, 2) in starts


# YEARLY

def test_yearly_basic(engine):
    master = _master(
        _dt(2026, 3, 15), _dt(2026, 3, 15, 10),
        rule=_rule(RecurrenceFrequency.YEARLY),
    )
    result = engine.expand(master, _dt(2026, 1, 1), _dt(2028, 12, 31))
    starts = [e.date_start for e in result]
    assert _dt(2026, 3, 15) in starts
    assert _dt(2027, 3, 15) in starts
    assert _dt(2028, 3, 15) in starts
    assert len(result) == 3


# EXDATE

def test_exdate(engine):
    exc = _dt(2026, 1, 6)
    master = _master(
        _dt(2026, 1, 5), _dt(2026, 1, 5, 10),
        rule=_rule(RecurrenceFrequency.DAILY),
        exceptions=[exc],
    )
    result = engine.expand(master, _dt(2026, 1, 5), _dt(2026, 1, 7))
    starts = [e.date_start for e in result]
    assert _dt(2026, 1, 6) not in starts
    assert _dt(2026, 1, 5) in starts
    assert _dt(2026, 1, 7) in starts


def test_override_takes_priority_over_exdate(engine):
    """An override for a slot must appear even if that slot is also in EXDATE (RFC 5545 §3.8.4.4)."""
    exc_date = _dt(2026, 1, 6)
    master = _master(
        _dt(2026, 1, 5), _dt(2026, 1, 5, 10),
        rule=_rule(RecurrenceFrequency.DAILY),
        exceptions=[exc_date],
    )
    override = CalEvent(
        uid="series@test", title="Overridden",
        date_start=_dt(2026, 1, 6, 14), date_end=_dt(2026, 1, 6, 15),
        recurrence_id=_dt(2026, 1, 6),
    )
    result = engine.expand(master, _dt(2026, 1, 5), _dt(2026, 1, 7), overrides=[override])
    jan6 = [e for e in result if e.date_start.day == 6]
    assert len(jan6) == 1
    assert jan6[0].title == "Overridden"


# RECURRENCE-ID override

def test_recurrence_id_override(engine):
    master = _master(
        _dt(2026, 1, 5), _dt(2026, 1, 5, 10),
        rule=_rule(RecurrenceFrequency.DAILY),
    )
    # Jan 6 occurrence is moved to 14:00
    override = CalEvent(
        uid="series@test",
        title="Modified Jan 6",
        date_start=_dt(2026, 1, 6, 14),
        date_end=_dt(2026, 1, 6, 15),
        recurrence_id=_dt(2026, 1, 6),
    )
    result = engine.expand(master, _dt(2026, 1, 5), _dt(2026, 1, 7), overrides=[override])
    jan6 = [e for e in result if e.date_start.date() == _dt(2026, 1, 6).date()]
    assert len(jan6) == 1
    assert jan6[0].title == "Modified Jan 6"
    assert jan6[0].date_start.hour == 14


# RDATE

def test_rdate(engine):
    rule = _rule(RecurrenceFrequency.DAILY, count=3)
    rule.additional_dates = [_dt(2026, 1, 20)]
    master = _master(_dt(2026, 1, 5), _dt(2026, 1, 5, 10), rule=rule)
    result = engine.expand(master, _dt(2026, 1, 1), _dt(2026, 1, 31))
    starts = [e.date_start for e in result]
    assert _dt(2026, 1, 20) in starts
    assert _dt(2026, 1, 5) in starts
    assert len(result) == 4  # 3 from COUNT + 1 RDATE


# Occurrence copy contract

def test_occurrence_copy_fields(engine):
    master = _master(
        _dt(2026, 1, 5), _dt(2026, 1, 5, 10),
        rule=_rule(RecurrenceFrequency.DAILY, count=2),
    )
    result = engine.expand(master, _dt(2026, 1, 1), _dt(2026, 1, 31))
    for occ in result:
        assert occ.recurrence_id == occ.date_start
        assert occ.recurrence_rule is not None


def test_occurrence_preserves_recurrence_rule(engine):
    """Each generated occurrence must carry the master's recurrence_rule so clients can display it."""
    rule = _rule(RecurrenceFrequency.WEEKLY, count=3)
    rule.by_day = ["MO", "WE"]
    master = _master(_dt(2026, 1, 5), _dt(2026, 1, 5, 10), rule=rule)
    result = engine.expand(master, _dt(2026, 1, 1), _dt(2026, 1, 31))
    for occ in result:
        assert occ.recurrence_rule is not None
        assert occ.recurrence_rule.frequency == RecurrenceFrequency.WEEKLY
        assert occ.recurrence_rule.by_day == ["MO", "WE"]
        assert occ.recurrence_rule.count == 3


def test_occurrence_inherits_master_fields(engine):
    master = CalEvent(
        uid="series@test",
        title="Team Standup",
        description="Daily sync",
        date_start=_dt(2026, 1, 5),
        date_end=_dt(2026, 1, 5, 10),
        recurrence_rule=_rule(RecurrenceFrequency.DAILY, count=1),
    )
    result = engine.expand(master, _dt(2026, 1, 1), _dt(2026, 1, 31))
    assert result[0].title == "Team Standup"
    assert result[0].description == "Daily sync"


# SECONDLY / MINUTELY / HOURLY

def test_secondly(engine):
    dtstart = datetime(2026, 1, 5, 9, 0, 0, tzinfo=_UTC)
    master = CalEvent(
        uid="s@test", title="T",
        date_start=dtstart,
        date_end=datetime(2026, 1, 5, 9, 0, 10, tzinfo=_UTC),
        recurrence_rule=CalRecurrenceRule(
            frequency=RecurrenceFrequency.SECONDLY, interval=30, count=3
        ),
    )
    result = engine.expand(master, datetime(2026, 1, 1, tzinfo=_UTC), datetime(2026, 12, 31, tzinfo=_UTC))
    assert len(result) == 3
    assert result[0].date_start == datetime(2026, 1, 5, 9, 0, 0, tzinfo=_UTC)
    assert result[1].date_start == datetime(2026, 1, 5, 9, 0, 30, tzinfo=_UTC)
    assert result[2].date_start == datetime(2026, 1, 5, 9, 1, 0, tzinfo=_UTC)


def test_hourly(engine):
    master = _master(
        _dt(2026, 1, 5, 9), _dt(2026, 1, 5, 10),
        rule=_rule(RecurrenceFrequency.HOURLY, count=4),
    )
    result = engine.expand(master, _dt(2026, 1, 1), _dt(2026, 12, 31))
    assert len(result) == 4
    assert result[0].date_start == _dt(2026, 1, 5, 9)
    assert result[1].date_start == _dt(2026, 1, 5, 10)
    assert result[2].date_start == _dt(2026, 1, 5, 11)
    assert result[3].date_start == _dt(2026, 1, 5, 12)


def test_secondly_candidates_bounded(engine):
    # Once an hour, but every second is a candidate: no more candidates than an hourly series over the window
    dtstart = datetime(2026, 1, 5, 0, 0, 0, tzinfo=_UTC)
    master = _master(
        dtstart, dtstart + timedelta(minutes=10),
        rule=_rule(RecurrenceFrequency.SECONDLY, by_minute=[0], by_second=[0]),
    )
    result = engine.expand(master, dtstart, dtstart + timedelta(days=3))
    assert result[-1].date_start < dtstart + timedelta(days=2)


def test_hourly_large_interval(engine):
    master = _master(
        _dt(2026, 1, 5, 9), _dt(2026, 1, 5, 10),
        rule=_rule(RecurrenceFrequency.HOURLY, interval=300000),
    )
    result = engine.expand(master, _dt(2026, 1, 1), _dt(2026, 12, 31))
    assert [occurrence.date_start for occurrence in result] == [_dt(2026, 1, 5, 9)]


_ALL_DAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]


@pytest.mark.parametrize("freq, extra", [
    (RecurrenceFrequency.DAILY, {}),
    (RecurrenceFrequency.WEEKLY, {"by_day": _ALL_DAYS}),
    (RecurrenceFrequency.MONTHLY, {"by_day": _ALL_DAYS}),
])
def test_candidates_bounded(engine, freq, extra):
    # 1440 candidates a day, matching on the 100th day of the year only: the series stops before
    dtstart = datetime(2027, 1, 1, 0, 0, 0, tzinfo=_UTC)
    rule = _rule(freq, by_hour=list(range(24)), by_minute=list(range(60)), by_year_day=[100], **extra)
    master = _master(dtstart, dtstart + timedelta(minutes=1), rule=rule)
    assert engine.expand(master, dtstart, datetime(2027, 5, 1, tzinfo=_UTC)) == []


def test_yearly_candidates_bounded(engine):
    # Every minute of the year: its candidates outnumber the bound, the year is not computed
    dtstart = datetime(2027, 1, 1, 0, 0, 0, tzinfo=_UTC)
    rule = _rule(
        RecurrenceFrequency.YEARLY, by_month=list(range(1, 13)), by_day=_ALL_DAYS,
        by_hour=list(range(24)), by_minute=list(range(60)),
    )
    master = _master(dtstart, dtstart + timedelta(minutes=1), rule=rule)
    assert engine.expand(master, dtstart, datetime(2027, 2, 1, tzinfo=_UTC)) == []


def test_monthly_byday_walk_bounded(engine):
    # Each weekday of a month walked for every BYDAY value: thousands of them outweigh the bound before any month
    dtstart = datetime(2027, 1, 1, 9, 0, 0, tzinfo=_UTC)
    rule = _rule(RecurrenceFrequency.MONTHLY, by_day=_ALL_DAYS * 500)
    master = _master(dtstart, dtstart + timedelta(hours=1), rule=rule)
    assert engine.expand(master, dtstart, datetime(2027, 2, 1, tzinfo=_UTC)) == []


def test_hourly_filtered_horizon(engine):
    # Working hours on weekdays: still computed ten months after the start
    dtstart = datetime(2027, 1, 4, 9, 0, 0, tzinfo=_UTC)
    rule = _rule(RecurrenceFrequency.HOURLY, by_day=_ALL_DAYS[:5], by_hour=list(range(9, 18)))
    master = _master(dtstart, dtstart + timedelta(minutes=30), rule=rule)
    assert engine.expand(master, datetime(2027, 11, 1, tzinfo=_UTC), datetime(2027, 11, 2, tzinfo=_UTC))


@pytest.mark.parametrize("by_day", [["+MO"], ["-MO"]])
def test_byday_sign_without_rank(engine, by_day):
    # A sign with no rank names the weekday alone
    master = _master(_dt(2027, 1, 4), _dt(2027, 1, 4, 10), rule=_rule(RecurrenceFrequency.MONTHLY, by_day=by_day))
    result = engine.expand(master, _dt(2027, 1, 1), _dt(2027, 1, 31))
    assert [occurrence.date_start.day for occurrence in result] == [4, 11, 18, 25]


# BYYEARDAY

def test_byyearday_positive(engine):
    # BYYEARDAY=100: Jan(31)+Feb(28)+Mar(31)+10 = 100 -> April 10 in non-leap years.
    master = _master(
        _dt(2026, 1, 1), _dt(2026, 1, 1, 10),
        rule=_rule(RecurrenceFrequency.YEARLY, by_year_day=[100]),
    )
    result = engine.expand(master, _dt(2026, 1, 1), _dt(2027, 12, 31))
    starts = [e.date_start for e in result]
    assert _dt(2026, 4, 10) in starts
    assert _dt(2027, 4, 10) in starts
    assert len(result) == 2


def test_byyearday_negative(engine):
    # BYYEARDAY=-1 -> last day of year (Dec 31).
    master = _master(
        _dt(2026, 1, 1), _dt(2026, 1, 1, 10),
        rule=_rule(RecurrenceFrequency.YEARLY, by_year_day=[-1]),
    )
    result = engine.expand(master, _dt(2026, 1, 1), _dt(2027, 12, 31))
    assert all(e.date_start.month == 12 and e.date_start.day == 31 for e in result)
    assert len(result) == 2


# BYWEEKNO

def test_byweekno(engine):
    # FREQ=YEARLY;BYWEEKNO=2 with dtstart on a Monday.
    # ISO week 2 of 2026 starts Jan 5 (Mon); week 2 of 2027 starts Jan 11 (Mon).
    master = _master(
        _dt(2026, 1, 5), _dt(2026, 1, 5, 10),
        rule=_rule(RecurrenceFrequency.YEARLY, by_week_no=[2]),
    )
    result = engine.expand(master, _dt(2026, 1, 1), _dt(2027, 12, 31))
    starts = [e.date_start for e in result]
    assert _dt(2026, 1, 5) in starts
    assert datetime(2027, 1, 11, 9, tzinfo=_UTC) in starts
    assert len(result) == 2


# BYHOUR / BYMINUTE / BYSECOND

def test_daily_byhour_expands_multiple_times_per_day(engine):
    # FREQ=DAILY;BYHOUR=9,14 -> 2 occurrences per day at 09:00 and 14:00.
    master = _master(
        datetime(2026, 1, 5, 9, 0, 0, tzinfo=_UTC),
        datetime(2026, 1, 5, 10, 0, 0, tzinfo=_UTC),
        rule=_rule(RecurrenceFrequency.DAILY, by_hour=[9, 14], count=4),
    )
    result = engine.expand(master, datetime(2026, 1, 1, tzinfo=_UTC), datetime(2026, 12, 31, tzinfo=_UTC))
    starts = [e.date_start for e in result]
    assert len(result) == 4
    assert datetime(2026, 1, 5, 9, 0, 0, tzinfo=_UTC) in starts
    assert datetime(2026, 1, 5, 14, 0, 0, tzinfo=_UTC) in starts
    assert datetime(2026, 1, 6, 9, 0, 0, tzinfo=_UTC) in starts
    assert datetime(2026, 1, 6, 14, 0, 0, tzinfo=_UTC) in starts


def test_hourly_byminute_filters_minutes(engine):
    # FREQ=HOURLY;BYMINUTE=0;COUNT=3 -> only at :00 of each hour.
    master = _master(
        datetime(2026, 1, 5, 9, 0, 0, tzinfo=_UTC),
        datetime(2026, 1, 5, 9, 30, 0, tzinfo=_UTC),
        rule=_rule(RecurrenceFrequency.HOURLY, by_minute=[0], count=3),
    )
    result = engine.expand(master, datetime(2026, 1, 1, tzinfo=_UTC), datetime(2026, 12, 31, tzinfo=_UTC))
    assert len(result) == 3
    assert all(e.date_start.minute == 0 for e in result)
    assert result[1].date_start == datetime(2026, 1, 5, 10, 0, 0, tzinfo=_UTC)


# BYSETPOS in DAILY / WEEKLY

def test_daily_byhour_bysetpos_selects_last_per_day(engine):
    # FREQ=DAILY;BYHOUR=9,12,17;BYSETPOS=-1 -> only 17:00 each day.
    master = _master(
        datetime(2026, 1, 5, 9, 0, 0, tzinfo=_UTC),
        datetime(2026, 1, 5, 10, 0, 0, tzinfo=_UTC),
        rule=_rule(RecurrenceFrequency.DAILY, by_hour=[9, 12, 17], by_set_pos=[-1], count=3),
    )
    result = engine.expand(master, datetime(2026, 1, 1, tzinfo=_UTC), datetime(2026, 12, 31, tzinfo=_UTC))
    assert len(result) == 3
    assert all(e.date_start.hour == 17 for e in result)


def test_weekly_byday_bysetpos_selects_first_per_week(engine):
    # FREQ=WEEKLY;BYDAY=MO,WE,FR;BYSETPOS=1 -> only Monday each week.
    # Jan 5 2026 = Monday.
    master = _master(
        _dt(2026, 1, 5), _dt(2026, 1, 5, 10),
        rule=_rule(RecurrenceFrequency.WEEKLY, by_day=["MO", "WE", "FR"], by_set_pos=[1]),
    )
    result = engine.expand(master, _dt(2026, 1, 5), _dt(2026, 1, 26))
    assert all(e.date_start.weekday() == 0 for e in result)  # all Mondays
    assert len(result) == 4


# ========== Tests for get_min_date / get_max_date ==========


def test_get_min_date_returns_date_start(engine):
    master = _master(_dt(2026, 3, 10), _dt(2026, 3, 10, 10))
    assert engine.get_min_date(master) == master.date_start


def test_get_max_date_no_rrule(engine):
    master = _master(_dt(2026, 3, 10), _dt(2026, 3, 10, 10))
    assert engine.get_max_date(master) == master.date_end


def test_get_max_date_infinite(engine):
    # No UNTIL, no COUNT -> unbounded series.
    master = _master(
        _dt(2026, 3, 10), _dt(2026, 3, 10, 10),
        rule=_rule(RecurrenceFrequency.WEEKLY),
    )
    assert engine.get_max_date(master) is None


def test_get_max_date_count(engine):
    # FREQ=DAILY;COUNT=3 starting March 10 -> last occurrence March 12.
    master = _master(
        _dt(2026, 3, 10), _dt(2026, 3, 10, 10),
        rule=_rule(RecurrenceFrequency.DAILY, count=3),
    )
    assert engine.get_max_date(master) == _dt(2026, 3, 12, 10)


def test_get_max_date_until_last_occurrence_before_until(engine):
    # FREQ=WEEKLY;BYDAY=MO;UNTIL=2026-03-26 (a Thursday).
    # Mar 9 = Monday. Mondays: Mar 9, 16, 23 -> last start = Mar 23, last end = Mar 23 10:00.
    until = datetime(2026, 3, 26, 23, 59, 59, tzinfo=_UTC)
    master = _master(
        _dt(2026, 3, 9), _dt(2026, 3, 9, 10),
        rule=_rule(RecurrenceFrequency.WEEKLY, by_day=["MO"], until=until),
    )
    assert engine.get_max_date(master) == _dt(2026, 3, 23, 10)


# ========== Tests for the time zone of the series ==========


def _zoned(dtstart, dtend, tz, rule, exceptions=None, all_day=False):
    return CalEvent(
        uid="zoned@test",
        title="Zoned",
        date_start=dtstart,
        date_end=dtend,
        timezone=tz,
        all_day=all_day,
        recurrence_rule=rule,
        recurrence_exceptions=exceptions or [],
    )


def test_zoned_keeps_local_time_over_dst(engine):
    # Mondays at 10:00 in Paris: 09:00Z in winter, 08:00Z in summer (RFC 5545 section 3.3.10)
    master = _zoned(_dt(2026, 11, 2, 9), _dt(2026, 11, 2, 10), "Europe/Paris", _rule(RecurrenceFrequency.WEEKLY))
    starts = [e.date_start for e in engine.expand(master, _dt(2027, 4, 1, 0), _dt(2027, 4, 13, 0))]
    assert starts == [_dt(2027, 4, 5, 8), _dt(2027, 4, 12, 8)]


def test_zoned_byday_on_local_day(engine):
    # Mondays at 21:00 in New York: already Tuesday in UTC
    master = _zoned(
        _dt(2026, 11, 3, 2), _dt(2026, 11, 3, 3), "America/New_York", _rule(RecurrenceFrequency.WEEKLY, by_day=["MO"])
    )
    starts = [e.date_start for e in engine.expand(master, _dt(2026, 11, 1, 0), _dt(2026, 11, 12, 0))]
    assert starts == [_dt(2026, 11, 3, 2), _dt(2026, 11, 10, 2)]


def test_zoned_exdate_in_summer(engine):
    # A client excludes the summer occurrence at its local time, 08:00Z
    master = _zoned(
        _dt(2026, 11, 2, 9),
        _dt(2026, 11, 2, 10),
        "Europe/Paris",
        _rule(RecurrenceFrequency.WEEKLY),
        exceptions=[_dt(2027, 4, 5, 8)],
    )
    starts = [e.date_start for e in engine.expand(master, _dt(2027, 4, 1, 0), _dt(2027, 4, 13, 0))]
    assert starts == [_dt(2027, 4, 12, 8)]


def test_zoned_max_date_over_dst(engine):
    master = _zoned(
        _dt(2027, 3, 22, 9), _dt(2027, 3, 22, 10), "Europe/Paris", _rule(RecurrenceFrequency.WEEKLY, count=2)
    )
    assert engine.get_max_date(master) == _dt(2027, 3, 29, 9)


def test_zoned_all_day_stays_on_its_days(engine):
    # An all-day series is stored at midnight UTC, whatever its time zone
    master = _zoned(
        _dt(2026, 11, 2, 0), _dt(2026, 11, 3, 0), "Europe/Paris", _rule(RecurrenceFrequency.WEEKLY), all_day=True
    )
    starts = [e.date_start for e in engine.expand(master, _dt(2027, 4, 1, 0), _dt(2027, 4, 13, 0))]
    assert starts == [_dt(2027, 4, 5, 0), _dt(2027, 4, 12, 0)]


def test_zoned_yearly_on_new_year_east_of_utc(engine):
    # January 1st at 00:30 in Paris is still December 31st in UTC
    master = _zoned(
        datetime(2025, 12, 31, 23, 30, tzinfo=_UTC),
        datetime(2026, 1, 1, 0, 30, tzinfo=_UTC),
        "Europe/Paris",
        _rule(RecurrenceFrequency.YEARLY),
    )
    end = datetime(2026, 12, 31, 23, 59, tzinfo=_UTC)
    starts = [e.date_start for e in engine.expand(master, _dt(2026, 12, 1, 0), end)]
    assert starts == [datetime(2026, 12, 31, 23, 30, tzinfo=_UTC)]


def test_zoned_nonexistent_time_kept(engine):
    # 02:30 does not exist in Paris on March 29th, 2037: the occurrence is at 03:30 with the offset before the gap
    # (RFC 5545 section 3.3.5), and counted, as Thunderbird does
    master = _zoned(
        datetime(2037, 3, 27, 1, 30, tzinfo=_UTC),
        datetime(2037, 3, 27, 2, tzinfo=_UTC),
        "Europe/Paris",
        _rule(RecurrenceFrequency.DAILY, count=4),
    )
    starts = [e.date_start for e in engine.expand(master, _dt(2037, 3, 26, 0), _dt(2037, 4, 2, 0))]
    assert starts == [
        datetime(2037, 3, 27, 1, 30, tzinfo=_UTC),
        datetime(2037, 3, 28, 1, 30, tzinfo=_UTC),
        datetime(2037, 3, 29, 1, 30, tzinfo=_UTC),
        datetime(2037, 3, 30, 0, 30, tzinfo=_UTC),
    ]


def test_zoned_hourly_over_spring_gap(engine):
    # 02:00 does not exist in Paris on March 29th, 2037: it gives the instant of 03:00, kept once, and counted, as
    # Thunderbird does
    master = _zoned(
        datetime(2037, 3, 29, 0, tzinfo=_UTC),
        datetime(2037, 3, 29, 0, 30, tzinfo=_UTC),
        "Europe/Paris",
        _rule(RecurrenceFrequency.HOURLY, count=4),
    )
    occurrences = engine.expand(master, _dt(2037, 3, 28, 0), _dt(2037, 3, 30, 0))
    assert [e.recurrence_id for e in occurrences] == [
        datetime(2037, 3, 29, 0, tzinfo=_UTC),
        datetime(2037, 3, 29, 1, tzinfo=_UTC),
        datetime(2037, 3, 29, 2, tzinfo=_UTC),
    ]


# ========== Tests for the end of the calendar ==========

_LAST = datetime(9999, 12, 31, 23, 59, 59, tzinfo=_UTC)


@pytest.mark.parametrize(
    "rule, interval",
    [
        (_rule(RecurrenceFrequency.WEEKLY, interval=200), timedelta(weeks=200)),
        (_rule(RecurrenceFrequency.WEEKLY, interval=2000, by_day=["MO", "FR"]), timedelta(weeks=2000)),
        (_rule(RecurrenceFrequency.MONTHLY, interval=60), timedelta(days=31 * 60)),
        (_rule(RecurrenceFrequency.DAILY, interval=1000), timedelta(days=1000)),
        (_rule(RecurrenceFrequency.HOURLY, interval=50000), timedelta(hours=50000)),
    ],
)
def test_expand_stops_at_the_last_date(engine, rule, interval):
    master = _master(_dt(2026, 1, 5), _dt(2026, 1, 5, 10), rule=rule)
    occurrences = engine.expand(master, _dt(2026, 1, 1, 0), datetime(9999, 12, 31, tzinfo=_UTC))
    assert occurrences[0].date_start == _dt(2026, 1, 5)
    # The series goes on up to its last interval before the end of the calendar
    assert occurrences[-1].date_start > datetime(9999, 12, 31, tzinfo=_UTC) - interval


def test_expand_by_day_in_the_last_week(engine):
    # The last week of the calendar, from Monday 27/12/9999, has no Sunday
    start = datetime(9999, 12, 6, 9, tzinfo=_UTC)
    master = _master(start, start + timedelta(hours=1), rule=_rule(RecurrenceFrequency.WEEKLY, by_day=["MO", "FR"]))
    occurrences = engine.expand(master, datetime(9999, 12, 1, tzinfo=_UTC), _LAST)
    assert [occurrence.date_start.day for occurrence in occurrences] == [6, 10, 13, 17, 20, 24, 27, 31]


def test_expand_occurrence_on_the_last_day(engine):
    # A weekly series from midnight to midnight whose fifth occurrence is on the last day of the calendar: it ends at
    # the end of this day
    start = datetime(9999, 12, 3, tzinfo=_UTC)
    master = _master(start, start + timedelta(days=1), rule=_rule(RecurrenceFrequency.WEEKLY))
    occurrences = engine.expand(master, datetime(9999, 12, 1, tzinfo=_UTC), datetime(9999, 12, 31, tzinfo=_UTC))
    assert [occurrence.date_start.day for occurrence in occurrences] == [3, 10, 17, 24, 31]
    assert occurrences[-1].date_end == _LAST


@pytest.mark.parametrize(
    "rule, last_end",
    [
        (_rule(RecurrenceFrequency.DAILY, until=_dt(9995, 6, 10)), _dt(9995, 6, 10, 10)),
        (_rule(RecurrenceFrequency.DAILY, count=3), _dt(9995, 6, 3, 10)),
    ],
)
def test_get_max_date_near_the_last_year(engine, rule, last_end):
    assert engine.get_max_date(_master(_dt(9995, 6, 1), _dt(9995, 6, 1, 10), rule=rule)) == last_end


# ========== Tests for the expansion of BYDAY and BYMONTHDAY ==========

def _starts(engine, master, start, end):
    return [occurrence.date_start for occurrence in engine.expand(master, start, end)]


def test_monthly_byday_limits_bymonthday(engine):
    # Friday the 13th (RFC 5545 section 3.3.10): BYDAY limits the days of BYMONTHDAY
    rule = _rule(RecurrenceFrequency.MONTHLY, by_day=["FR"], by_month_day=[13])
    master = _master(_dt(2026, 1, 1), _dt(2026, 1, 1, 10), rule=rule)
    assert _starts(engine, master, _dt(2026, 1, 1), _dt(2026, 12, 31)) == [
        _dt(2026, 2, 13), _dt(2026, 3, 13), _dt(2026, 11, 13),
    ]


def test_yearly_byday_over_the_year(engine):
    master = _master(_dt(2026, 1, 5), _dt(2026, 1, 5, 10), rule=_rule(RecurrenceFrequency.YEARLY, by_day=["MO"]))
    starts = _starts(engine, master, _dt(2026, 1, 1), _dt(2026, 12, 31))
    assert (len(starts), starts[19]) == (52, _dt(2026, 5, 18))


def test_yearly_byday_rank_in_the_year(engine):
    master = _master(_dt(2026, 1, 5), _dt(2026, 1, 5, 10), rule=_rule(RecurrenceFrequency.YEARLY, by_day=["20MO"]))
    assert _starts(engine, master, _dt(2026, 1, 1), _dt(2026, 12, 31)) == [_dt(2026, 5, 18)]


def test_yearly_bymonthday_in_every_month(engine):
    master = _master(_dt(2026, 1, 1), _dt(2026, 1, 1, 10), rule=_rule(RecurrenceFrequency.YEARLY, by_month_day=[1]))
    starts = _starts(engine, master, _dt(2026, 1, 1), _dt(2026, 12, 31))
    assert starts == [_dt(2026, month, 1) for month in range(1, 13)]


def test_yearly_bymonth_byday_bymonthday(engine):
    # The first Tuesday after a Monday in November (RFC 5545 section 3.3.10)
    rule = _rule(RecurrenceFrequency.YEARLY, by_month=[11], by_day=["TU"], by_month_day=[2, 3, 4, 5, 6, 7, 8])
    master = _master(_dt(2026, 1, 6), _dt(2026, 1, 6, 10), rule=rule)
    assert _starts(engine, master, _dt(2026, 1, 1), _dt(2026, 12, 31)) == [_dt(2026, 11, 3)]


# ========== Tests for the series started long ago ==========

@pytest.mark.parametrize("freq, extra, count", [
    (RecurrenceFrequency.DAILY, {}, 31),
    (RecurrenceFrequency.WEEKLY, {"by_day": ["MO", "WE"]}, 8),
    (RecurrenceFrequency.HOURLY, {"interval": 6}, 124),
    (RecurrenceFrequency.MONTHLY, {"interval": 6, "by_day": ["1MO"]}, 1),
    (RecurrenceFrequency.YEARLY, {"interval": 47}, 1),
])
def test_old_series_expanded(engine, freq, extra, count):
    # Started in 1980: its occurrences of January 2027 are computed, whatever the occurrences before
    master = _master(_dt(1980, 1, 15), _dt(1980, 1, 15, 10), rule=_rule(freq, **extra))
    assert len(engine.expand(master, _dt(2027, 1, 1, 0), _dt(2027, 2, 1, 0))) == count


def test_max_date_of_a_far_until(engine):
    master = _master(_dt(2026, 1, 5), _dt(2026, 1, 5, 10), rule=_rule(RecurrenceFrequency.DAILY, until=_dt(2046, 1, 5)))
    assert engine.get_max_date(master) == _dt(2046, 1, 5, 10)


# ========== Tests for the bounds of the occurrences ==========

def test_occurrences_bounded_within_a_period(engine):
    # Every minute of each day: the occurrences stop at the bound in the middle of a day
    rule = _rule(RecurrenceFrequency.DAILY, by_hour=list(range(24)), by_minute=list(range(60)))
    master = _master(_dt(2026, 1, 5, 0), _dt(2026, 1, 5, 0) + timedelta(minutes=1), rule=rule)
    assert len(engine.expand(master, _dt(2026, 1, 5, 0), _dt(2026, 1, 8, 0))) == 3650


def test_rdates_bounded(engine):
    rdates = [_dt(2026, 1, 5) + timedelta(hours=hour) for hour in range(1, 5001)]
    rule = _rule(RecurrenceFrequency.DAILY, count=1, additional_dates=rdates)
    master = _master(_dt(2026, 1, 5), _dt(2026, 1, 5, 10), rule=rule)
    assert len(engine.expand(master, _dt(2026, 1, 1), _dt(2026, 12, 31))) == 3650


@pytest.mark.parametrize("freq, interval", [
    (RecurrenceFrequency.DAILY, 10**12),
    (RecurrenceFrequency.WEEKLY, 10**12),
    (RecurrenceFrequency.HOURLY, 10**15),
    (RecurrenceFrequency.SECONDLY, 10**18),
])
def test_interval_past_the_calendar(engine, freq, interval):
    master = _master(_dt(2026, 1, 5), _dt(2026, 1, 5, 10), rule=_rule(freq, interval=interval))
    assert _starts(engine, master, _dt(2026, 1, 1), _dt(2026, 12, 31)) == [_dt(2026, 1, 5)]


@pytest.mark.parametrize("extra", [{"by_month": [10**20]}, {"by_week_no": [10**20]}])
def test_yearly_value_out_of_range_matches_nothing(engine, extra):
    master = _master(_dt(2026, 1, 5), _dt(2026, 1, 5, 10), rule=_rule(RecurrenceFrequency.YEARLY, **extra))
    assert engine.expand(master, _dt(2026, 1, 1), _dt(2027, 12, 31)) == []


def test_monthly_byday_rank_limits_bymonthday(engine):
    # The first Friday of each month, through the seven first days of the month
    rule = _rule(RecurrenceFrequency.MONTHLY, by_day=["1FR"], by_month_day=[1, 2, 3, 4, 5, 6, 7])
    master = _master(_dt(2026, 1, 1), _dt(2026, 1, 1, 10), rule=rule)
    assert _starts(engine, master, _dt(2026, 1, 1), _dt(2026, 3, 31)) == [
        _dt(2026, 1, 2), _dt(2026, 2, 6), _dt(2026, 3, 6),
    ]


def test_yearly_negative_byweekno(engine):
    # The Monday of the last ISO week of the year (RFC 5545 section 3.3.10)
    master = _master(_dt(2026, 1, 5), _dt(2026, 1, 5, 10), rule=_rule(RecurrenceFrequency.YEARLY, by_week_no=[-1]))
    assert _starts(engine, master, _dt(2026, 1, 1), _dt(2027, 12, 31)) == [_dt(2026, 12, 28), _dt(2027, 12, 27)]


def test_expand_at_the_end_of_the_calendar_east_of_utc(engine):
    # The last hours of the calendar in UTC are past it at UTC+14: nothing to expand there, no error
    master = _zoned(_dt(2026, 1, 5), _dt(2026, 1, 5, 10), "Pacific/Kiritimati", _rule(RecurrenceFrequency.DAILY))
    end = datetime(9999, 12, 31, 20, tzinfo=_UTC)
    assert engine.expand(master, end, end) == []


def test_weekly_bysetpos_on_the_whole_week(engine):
    # The last weekday of each week: the week cut by the end of the range does not give its Thursday
    rule = _rule(RecurrenceFrequency.WEEKLY, by_day=["MO", "TU", "WE", "TH", "FR"], by_set_pos=[-1])
    master = _master(_dt(2026, 12, 4), _dt(2026, 12, 4, 10), rule=rule)
    assert _starts(engine, master, _dt(2026, 12, 20), _dt(2026, 12, 31, 12)) == [_dt(2026, 12, 25)]


def test_weekly_bymonth_without_byday(engine):
    master = _master(_dt(2027, 1, 4), _dt(2027, 1, 4, 10), rule=_rule(RecurrenceFrequency.WEEKLY, by_month=[1]))
    assert _starts(engine, master, _dt(2027, 1, 1), _dt(2027, 2, 28)) == [_dt(2027, 1, day) for day in (4, 11, 18, 25)]


def test_max_date_of_a_long_count(engine):
    # Eleven years: its last occurrence is found past the window of ten years
    master = _master(_dt(2026, 1, 15), _dt(2026, 1, 15, 10), rule=_rule(RecurrenceFrequency.YEARLY, count=11))
    assert engine.get_max_date(master) == _dt(2036, 1, 15, 10)


def test_max_date_of_a_series_stopped_by_its_work(engine):
    # A minute examined at a time over its last year: past the bound of its work, it ends at its UNTIL at the latest
    rule = _rule(RecurrenceFrequency.MINUTELY, by_hour=[9], by_minute=[0], until=_dt(2030, 1, 1))
    master = _master(_dt(2026, 1, 5), _dt(2026, 1, 5) + timedelta(minutes=10), rule=rule)
    assert engine.get_max_date(master) == _dt(2030, 1, 1) + timedelta(minutes=10)


def test_monthly_same_day_counted_once(engine):
    # The 31st and the last day are one day in a month of 31 days: counted once by COUNT
    rule = _rule(RecurrenceFrequency.MONTHLY, by_month_day=[-1, 31], count=6)
    master = _master(_dt(2026, 1, 31), _dt(2026, 1, 31, 10), rule=rule)
    assert _starts(engine, master, _dt(2026, 1, 1), _dt(2026, 12, 31)) == [
        _dt(2026, 1, 31), _dt(2026, 2, 28), _dt(2026, 3, 31), _dt(2026, 4, 30), _dt(2026, 5, 31), _dt(2026, 6, 30),
    ]
