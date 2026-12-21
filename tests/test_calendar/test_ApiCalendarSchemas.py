"""Unit tests for calendar API Marshmallow schemas - applicative behaviour only.

Standard Marshmallow validation (required, length, type) is not retested here; only the
schema's own logic is covered: applicative defaults, the custom color regex, and the
date-only / naive-datetime normalisation to UTC.
"""
from datetime import timezone

import pytest
from marshmallow import ValidationError

from app.api.v1.calendar.schemas.calendar import (
    CalendarCreateSchema, CalendarSharePatchSchema, CalendarShareUserSchema, SharedCalendarSubscribeSchema,
)
from app.api.v1.calendar.schemas.event import (
    CalendarEventCreateSchema, CalendarEventQueryArgsSchema, CalendarEventSchema,
)
from app.api.v1.calendar.schemas.event import CalendarEventPatchSchema, ProposalSchema
from app.api.v1.calendar.schemas.freebusy import FreeBusyRequestSchema

_UTC = timezone.utc


# ========== CalendarCreateSchema ==========

def test_create_defaults():
    schema = CalendarCreateSchema()
    result = schema.load({"name": "Work"})
    assert result["name"] == "Work"
    assert result["color"] == "#3B82F6"
    assert result["timezone"] == "UTC"
    assert result["description"] is None


def test_create_invalid_color():
    schema = CalendarCreateSchema()
    with pytest.raises(ValidationError) as exc:
        schema.load({"name": "Work", "color": "red"})
    assert "color" in exc.value.messages


# ========== FreeBusyRequestSchema ==========

def test_freebusy_end_date_only_defaults_to_end_of_day():
    schema = FreeBusyRequestSchema()
    result = schema.load({
        "target_uids": ["u@example.com"],
        "start": "2026-04-22T00:00:00Z",
        "end": "2026-04-22",
    })
    assert result["end"].hour == 23
    assert result["end"].second == 59


def test_freebusy_valid():
    schema = FreeBusyRequestSchema()
    result = schema.load({
        "target_uids": ["a@example.com", "b@example.com"],
        "start": "2026-04-22T00:00:00Z",
        "end": "2026-04-22T23:59:59Z",
    })
    assert len(result["target_uids"]) == 2
    assert result["start"].tzinfo is not None
    assert result["end"].tzinfo is not None


# ========== CalendarEventQueryArgsSchema ==========

def test_query_end_date_only_defaults_to_end_of_day():
    dt = CalendarEventQueryArgsSchema().load({"end_date_time": "2026-04-09"})["end_date_time"]
    assert (dt.hour, dt.minute, dt.second) == (23, 59, 59)
    assert dt.tzinfo == _UTC


def test_query_start_date_only_keeps_midnight():
    dt = CalendarEventQueryArgsSchema().load({"start_date_time": "2026-01-01"})["start_date_time"]
    assert (dt.hour, dt.minute, dt.second) == (0, 0, 0)
    assert dt.tzinfo == _UTC


def test_query_naive_datetime_normalized_to_utc():
    dt = CalendarEventQueryArgsSchema().load({"start_date_time": "2026-01-01T09:00:00"})["start_date_time"]
    assert dt.tzinfo == _UTC
    assert dt.hour == 9


def test_query_absent_fields_are_none():
    result = CalendarEventQueryArgsSchema().load({})
    assert result["start_date_time"] is None
    assert result["end_date_time"] is None


# ========== Calendar share - subscribe flag ==========

_SHARE_ITEM = {"c_email": "jdoe@example.org", "uid": "jdoe", "user_class": "user",
               "rights": {"public": "view-all", "confidential": "none", "private": "none",
                          "can_create_objects": False, "can_erase_objects": False}}


def test_share_subscribe_defaults_to_false():
    assert CalendarSharePatchSchema().load(_SHARE_ITEM)["subscribe"] is False


def test_share_subscribe_is_never_dumped():
    assert "subscribe" not in CalendarShareUserSchema().dump({**_SHARE_ITEM, "subscribe": True})


# ========== SharedCalendarSubscribeSchema ==========

@pytest.mark.parametrize("value, expected", [(1, True), (0, False), (True, True), (False, False)])
def test_subscribe_accepts_int_and_bool(value, expected):
    assert SharedCalendarSubscribeSchema().load({"subscribe": value})["subscribe"] is expected


def test_subscribe_is_required():
    with pytest.raises(ValidationError):
        SharedCalendarSubscribeSchema().load({})


# ========== Recurrence rule ==========

@pytest.mark.parametrize("interval", [0, -1])
def test_recurrence_interval_must_be_positive(interval):
    with pytest.raises(ValidationError):
        CalendarEventCreateSchema().load({
            "title": "T", "date_start": "2026-01-05T09:00:00Z", "date_end": "2026-01-05T10:00:00Z",
            "recurrence_rule": {"frequency": "daily", "interval": interval},
        })


@pytest.mark.parametrize("field, values", [
    ("by_hour", [24]), ("by_hour", [-1]), ("by_minute", [60]), ("by_second", [60]), ("by_day", ["XMO"]),
    ("by_day", ["+MO"]), ("by_day", ["MO\n"]),
])
def test_recurrence_by_value_out_of_range(field, values):
    with pytest.raises(ValidationError):
        CalendarEventCreateSchema().load({
            "title": "T", "date_start": "2026-01-05T09:00:00Z", "date_end": "2026-01-05T10:00:00Z",
            "recurrence_rule": {"frequency": "daily", field: values},
        })


# ========== Event files ==========


def test_event_dumps_its_files():
    file = {"key": "k1", "filename": "a.pdf", "mime_type": "application/pdf", "size": 3}
    assert CalendarEventSchema().dump({"title": "T", "files": [file]})["files"] == [file]


def test_event_files_are_never_loaded():
    with pytest.raises(ValidationError):
        CalendarEventCreateSchema().load(
            {"title": "T", "date_start": "2026-01-01T09:00:00Z", "date_end": "2026-01-01T10:00:00Z", "files": []}
        )


def test_counter_date_start_in_utc():
    """A start sent with an offset reaches the calendar module in UTC."""
    body = ProposalSchema().load({"date_start": "2026-12-13T19:00:00+01:00", "sequence": 0})
    assert (body["date_start"].utcoffset(), body["date_start"].hour) == (timezone.utc.utcoffset(None), 18)


def test_attendees_sent_back_with_their_proposal():
    """A client sends back the attendees it read, the start one proposes included: ignored, never refused."""
    body = CalendarEventPatchSchema().load(
        {"attendees": [{"email": "bob@example.org", "proposed_date_start": "2026-12-13T18:00:00.000Z"}]}
    )
    assert body["attendees"] == [{"email": "bob@example.org"}]


def test_counter_date_start_after_the_last_date():
    """A start that passes 9999 once in UTC is refused as invalid, not a server error."""
    with pytest.raises(ValidationError):
        ProposalSchema().load({"date_start": "9999-12-31T23:59:59-05:00", "sequence": 0})


@pytest.mark.parametrize("field, value", [
    ("by_month", [13]), ("by_month", [0]), ("by_month_day", [0]), ("by_month_day", [32]), ("by_year_day", [367]),
    ("by_week_no", [-54]), ("by_set_pos", [0]), ("count", 0),
])
def test_recurrence_part_out_of_range(field, value):
    with pytest.raises(ValidationError):
        CalendarEventCreateSchema().load({
            "title": "T", "date_start": "2026-01-05T09:00:00Z", "date_end": "2026-01-05T10:00:00Z",
            "recurrence_rule": {"frequency": "yearly", field: value},
        })


def test_recurrence_by_day_any_case():
    loaded = CalendarEventCreateSchema().load({
        "title": "T", "date_start": "2026-01-05T09:00:00Z", "date_end": "2026-01-05T10:00:00Z",
        "recurrence_rule": {"frequency": "monthly", "by_day": ["mo", "-1Fr"]},
    })
    assert loaded["recurrence_rule"]["by_day"] == ["MO", "-1FR"]
