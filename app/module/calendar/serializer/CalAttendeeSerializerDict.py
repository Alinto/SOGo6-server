from __future__ import annotations

from typing import Any

from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.enums.ScheduleAgent import ScheduleAgent
from app.utils.datetime.DateTimeUtils import fmt_dt
from app.utils.serializer.Serializer import Serializer


class CalAttendeeSerializerDict(Serializer[CalAttendee, dict[str, Any]]):
    """Serializes a CalAttendee (RFC 5545 ATTENDEE) to a dict."""

    def serialize(self, data: CalAttendee) -> dict[str, Any]:
        """Convert a CalAttendee to its dict representation. SCHEDULE-AGENT is written only when it is not the default,
        SERVER: the stored form of the events, and the entity tags computed from it, do not change."""
        attendee: dict[str, Any] = {
            "email": data.email,
            "name": data.name,
            "role": data.role.value,
            "status": data.status.value,
            "rsvp": data.rsvp,
            "cutype": data.cutype.value,
            "delegated_from": data.delegated_from,
            "delegated_to": data.delegated_to,
            "sent_by": data.sent_by,
            "dir_ref": data.dir_ref,
            "reply_sequence": data.reply_sequence,
            "reply_dtstamp": fmt_dt(data.reply_dtstamp) if data.reply_dtstamp else None,
        }
        if data.schedule_agent != ScheduleAgent.SERVER:
            attendee["schedule_agent"] = data.schedule_agent.value
        return attendee
