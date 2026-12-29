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
    CalendarEventCreateSchema, CalendarEventPatchSchema, CalendarEventQueryArgsSchema,
)
from app.api.v1.calendar.schemas.freebusy import FreeBusyRequestSchema
from app.api.v1.calendar.schemas.task import CalendarTaskCreateSchema, CalendarTaskPatchSchema
from app.module.calendar.CalendarConst import MAX_EVENT_CATEGORIES, MAX_EVENT_CATEGORY_LENGTH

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
    assert result["categories"] is None


def test_query_categories_list():
    result = CalendarEventQueryArgsSchema().load({"categories": ["CAL_MEETING", "Perso"]})
    assert result["categories"] == ["CAL_MEETING", "Perso"]


def test_query_categories_rejects_empty_label():
    with pytest.raises(ValidationError) as exc:
        CalendarEventQueryArgsSchema().load({"categories": [""]})
    assert "categories" in exc.value.messages


# ========== Event labels (categories) ==========

_EVENT_BODY = {"title": "Standup", "date_start": "2026-04-22T09:30:00.000Z", "date_end": "2026-04-22T10:00:00.000Z"}


def test_create_categories_default_empty():
    assert CalendarEventCreateSchema().load(_EVENT_BODY)["categories"] == []


def test_create_categories_normalized():
    body = {**_EVENT_BODY, "categories": ["  CAL_MEETING ", "", "Perso", "perso", "   ", "CAL_CALLS"]}
    assert CalendarEventCreateSchema().load(body)["categories"] == ["CAL_MEETING", "Perso", "CAL_CALLS"]


def test_create_categories_label_too_long():
    body = {**_EVENT_BODY, "categories": ["x" * (MAX_EVENT_CATEGORY_LENGTH + 1)]}
    with pytest.raises(ValidationError) as exc:
        CalendarEventCreateSchema().load(body)
    assert "categories" in exc.value.messages


def test_create_categories_too_many():
    body = {**_EVENT_BODY, "categories": [f"label{i}" for i in range(MAX_EVENT_CATEGORIES + 1)]}
    with pytest.raises(ValidationError) as exc:
        CalendarEventCreateSchema().load(body)
    assert "categories" in exc.value.messages


def test_create_categories_limit_counts_after_dedup():
    labels = [f"label{i}" for i in range(MAX_EVENT_CATEGORIES)] + ["LABEL0", " label1 "]
    body = {**_EVENT_BODY, "categories": labels}
    assert len(CalendarEventCreateSchema().load(body)["categories"]) == MAX_EVENT_CATEGORIES


def test_patch_categories_normalized():
    assert CalendarEventPatchSchema().load({"categories": [" Perso", "PERSO"]})["categories"] == ["Perso"]


def test_patch_categories_absent_stays_absent():
    assert "categories" not in CalendarEventPatchSchema().load({"title": "x"})


def test_patch_categories_can_be_cleared():
    assert CalendarEventPatchSchema().load({"categories": []})["categories"] == []


# ========== Task labels (categories): same field as the events ==========

_TASK_BODY = {"title": "Prepare the meeting"}


def test_task_create_categories_default_empty():
    assert CalendarTaskCreateSchema().load(_TASK_BODY)["categories"] == []


def test_task_create_categories_normalized():
    body = {**_TASK_BODY, "categories": [" CAL_MEETING", "", "Perso", "PERSO"]}
    assert CalendarTaskCreateSchema().load(body)["categories"] == ["CAL_MEETING", "Perso"]


def test_task_create_categories_too_many():
    body = {**_TASK_BODY, "categories": [f"label{i}" for i in range(MAX_EVENT_CATEGORIES + 1)]}
    with pytest.raises(ValidationError) as exc:
        CalendarTaskCreateSchema().load(body)
    assert exc.value.messages["categories"] == [f"A task must not have more than {MAX_EVENT_CATEGORIES} labels."]


def test_task_patch_categories_label_too_long():
    with pytest.raises(ValidationError) as exc:
        CalendarTaskPatchSchema().load({"categories": ["x" * (MAX_EVENT_CATEGORY_LENGTH + 1)]})
    assert "categories" in exc.value.messages


def test_task_patch_categories_absent_stays_absent():
    assert "categories" not in CalendarTaskPatchSchema().load({"title": "x"})


def test_task_patch_categories_can_be_cleared():
    assert CalendarTaskPatchSchema().load({"categories": []})["categories"] == []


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
