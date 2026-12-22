from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

from app.module.calendar.model.enums.ReminderMethod import ReminderMethod
from app.module.calendar.serializer.CalEventSerializerDict import CalEventSerializerDict

if TYPE_CHECKING:
    from app.module.calendar.model.CalEvent import CalEvent


class CalEventSerializerDictApi(CalEventSerializerDict):
    """Converts a CalEvent to the dict the REST API serves, which the stored one (CalEventSerializerDict) is otherwise:
    the alarms never shown (ACTION:NONE), as Apple Calendar writes one to have none (RFC 9074 section 7), are no
    reminders of the event, and stay stored (see CalEventDeserializerDict.deserialize_with_update)."""

    def serialize(self, data: CalEvent) -> dict[str, Any]:
        return super().serialize(
            replace(data, reminders=[reminder for reminder in data.reminders if reminder.method != ReminderMethod.NONE])
        )
