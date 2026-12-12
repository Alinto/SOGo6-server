from __future__ import annotations

from typing import Any

from app.module.calendar.model.CalReminder import CalReminder
from app.utils.datetime.DateTimeUtils import fmt_dt
from app.utils.serializer.Serializer import Serializer


class CalReminderSerializerDict(Serializer[CalReminder, dict[str, Any]]):
    """Serializes a CalReminder (RFC 5545 VALARM) to a dict."""

    def serialize(self, data: CalReminder) -> dict[str, Any]:
        """Convert a CalReminder to its dict representation. Its other properties and its TRIGGER at a date are written
        only when it has some: the stored form of the other reminders, and the entity tags computed from it, do not
        change."""
        reminder: dict[str, Any] = {"method": data.method.value, "minutes_before": data.minutes_before}
        if data.extra_properties:
            reminder["extra_properties"] = dict(data.extra_properties)
        if data.trigger_at is not None:
            reminder["trigger_at"] = fmt_dt(data.trigger_at)
        return reminder
