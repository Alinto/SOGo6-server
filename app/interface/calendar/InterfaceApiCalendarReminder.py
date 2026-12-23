from __future__ import annotations

from typing import Any

from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.CalEventReminder import CalEventReminder
from app.module.calendar.model.enums.ReminderMethod import ReminderMethod
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.errors import ERROR_CALENDAR_JSON_PARSE_FAILED
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_api
from app.interface.calendar.InterfaceApiCalendarBase import InterfaceApiCalendarBase


class InterfaceApiCalendarReminder(InterfaceApiCalendarBase):
    """Interface of the reminders of the REST API."""

    def get_reminders(self, query_args: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Return currently active reminders for the current user."""
        try:
            method_str: str | None = query_args.get("method")
            method: ReminderMethod | None = ReminderMethod(method_str) if method_str else None
            lookahead: int = query_args.get("lookahead", 0)
            reminders: list[CalEventReminder] = self.module.get_reminders(
                calendar_user=CalendarUser(user=self.user, owner=self.user), method=method, lookahead_minutes=lookahead,
            )
            reminder_list: list[dict[str, Any]] = [self._reminder_serializer.serialize(r) for r in reminders]
            return create_api_base_response({"reminders": reminder_list, "total_count": len(reminder_list)})
        except RequestException as ex:
            logger_api.error("get_reminders failed for user %s: %s", self.user.uid, ex)
            return create_api_base_response(None, ex.error)
        except ValueError as exc:
            logger_api.error("Invalid reminder query for user %s: %s", self.user.uid, exc)
            return create_api_base_response(None, ERROR_CALENDAR_JSON_PARSE_FAILED)
