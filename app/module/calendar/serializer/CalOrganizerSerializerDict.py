from __future__ import annotations

from typing import Any

from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.enums.ScheduleAgent import ScheduleAgent
from app.utils.serializer.Serializer import Serializer


class CalOrganizerSerializerDict(Serializer[CalOrganizer, dict[str, Any]]):
    """Serializes a CalOrganizer (RFC 5545 ORGANIZER) to a dict."""

    def serialize(self, data: CalOrganizer) -> dict[str, Any]:
        """Convert a CalOrganizer to its dict representation. SCHEDULE-AGENT is written only when it is not the default,
        SERVER, the EMAIL parameter only when set: the stored form of the events, and the entity tags computed from it,
        do not change."""
        organizer: dict[str, Any] = {
            "email": data.email,
            "name": data.name,
            "role": data.role.value if data.role else None,
            "status": data.status.value if data.status else None,
            "sent_by": data.sent_by,
            "dir_ref": data.dir_ref,
        }
        if data.schedule_agent != ScheduleAgent.SERVER:
            organizer["schedule_agent"] = data.schedule_agent.value
        if data.email_param:
            organizer["email_param"] = data.email_param
        return organizer
