from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus


@dataclass(frozen=True)
class CalAttendeeAnswer:
    """An answer an attendee records on an event: its status, on the series or on one occurrence, with the start it
    proposes (iTIP COUNTER)."""

    status: AttendeeStatus
    recurrence_id: datetime | None = None
    proposed_date_start: datetime | None = None
