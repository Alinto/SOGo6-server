"""Base validators for calendar schemas (events and tasks)."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from marshmallow import Schema, ValidationError, fields, validates_schema

from app.module.calendar.CalendarConst import MAX_EVENT_CATEGORIES, MAX_EVENT_CATEGORY_LENGTH
from app.utils.errors import ERROR_CALENDAR_END_BEFORE_START


class CategoryListField(fields.List):
    """List of event labels (iCal CATEGORIES), normalized on load.

    Each label is trimmed, empty labels are dropped and duplicates (compared without case) are
    removed, keeping the first spelling and the order. A label longer than
    MAX_EVENT_CATEGORY_LENGTH, or more than MAX_EVENT_CATEGORIES labels, is a validation error.
    The labels are free text: a built-in label is sent as its untranslated key (CAL_MEETING), a
    user label as its name; they are not checked against the user preferences.
    """

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(fields.String(), **kwargs)

    def _deserialize(self, value: Any, attr: str | None, data: Mapping[str, Any] | None,
                     **kwargs: Any) -> list[Any | None]:
        raw: list[Any | None] = super()._deserialize(value, attr, data, **kwargs)
        labels: list[Any | None] = []
        seen: set[str] = set()
        for label in (str(item).strip() for item in raw if item is not None):
            if not label:
                continue
            if len(label) > MAX_EVENT_CATEGORY_LENGTH:
                raise ValidationError(f"A label must not exceed {MAX_EVENT_CATEGORY_LENGTH} characters.")
            folded: str = label.casefold()
            if folded in seen:
                continue
            seen.add(folded)
            labels.append(label)
        if len(labels) > MAX_EVENT_CATEGORIES:
            raise ValidationError(f"An event must not have more than {MAX_EVENT_CATEGORIES} labels.")
        return labels


class DatesValidationSchema(Schema):
    """Base schema class that provides date validation for calendar items (events and tasks).
    
    Validates that the end date is not earlier than the start date.
    This validation applies to:
    - Events: validates date_start and date_end
    - Tasks: validates date_start and date_due
    """

    @validates_schema
    def validate_dates(self, data: dict, **kwargs: Any) -> None:
        """Validate that end date is not earlier than start date."""
        # Get the start and end date fields (works for both events and tasks)
        date_start = data.get("date_start")
        # Try both 'date_end' (events) and 'date_due' (tasks)
        date_end = data.get("date_end") or data.get("date_due")

        if date_start and date_end:
            start_dt: datetime = datetime.fromisoformat(date_start.replace('Z', '+00:00'))
            end_dt: datetime = datetime.fromisoformat(date_end.replace('Z', '+00:00'))
            if end_dt < start_dt:
                raise ValidationError(ERROR_CALENDAR_END_BEFORE_START.m)
