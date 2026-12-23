from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.enums.CalendarPermissionAction import CalendarPermissionAction
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.datetime.DateTimeUtils import add_months
from app.utils.errors import ERROR_CALENDAR_JSON_PARSE_FAILED
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_api
from app.interface.calendar.InterfaceApiCalendarBase import InterfaceApiCalendarBase

if TYPE_CHECKING:
    from app.module.calendar.model.CalEvent import CalEvent


class InterfaceApiCalendarTask(InterfaceApiCalendarBase):
    """Interface of the tasks (VTODO) of the REST API."""

    def get_tasks(self, key: str | None, query_args: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """List VTODO tasks in a calendar with optional date range and search filters.

        When no date bounds are provided, defaults to 3 months ago -> 9 months ahead.

        :param key: Calendar key, or None to query all user calendars.
        :type key: str | None
        :param query_args: Parsed query arguments: ``start_date_time``, ``end_date_time``, ``search`` (all optional).
        :type query_args: dict
        :return: API envelope with ``tasks`` list and ``total_count``, plus HTTP status code.
        :rtype: tuple[dict, int]
        """
        try:
            now = datetime.now(timezone.utc)
            start: datetime = query_args.get("start_date_time") or add_months(now, -3)
            end: datetime = query_args.get("end_date_time") or add_months(now, 9)
            search: str | None = query_args.get("search")
            calendar_user: CalendarUser = self._calendar_user_for(key) if key else CalendarUser(user=self.user, owner=self.user)
            tasks: list[CalEvent] = self.module.get_all_tasks(calendar_user, start, end, search, key)
            task_list: list[dict[str, Any]] = [self._task_serializer.serialize(t) for t in tasks]
            return create_api_base_response({"tasks": task_list, "total_count": len(task_list)})
        except RequestException as ex:
            logger_api.error("get_tasks failed for user %s, calendar %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def create_task(self, calendar_key: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Create a new VTODO in the given calendar."""
        try:
            task: CalEvent = self._task_deserializer.deserialize(body)
            created: CalEvent = self.module.create_task(self._calendar_user_for(calendar_key), calendar_key, task)
            return create_api_base_response(self._task_serializer.serialize(created), code=201)
        except RequestException as ex:
            logger_api.error("create_task failed for user %s calendar %s: %s", self.user.uid, calendar_key, ex)
            return create_api_base_response(None, ex.error)
        except (ValueError, KeyError) as exc:
            logger_api.error("Failed to parse task body for user %s calendar %s: %s", self.user.uid, calendar_key, exc)
            return create_api_base_response(None, ERROR_CALENDAR_JSON_PARSE_FAILED)

    def get_task(self, task_key: str) -> tuple[dict[str, Any], int]:
        """Get a single VTODO by key."""
        try:
            task: CalEvent = self.module.get_task(self._event_user_for(task_key), task_key)
            return create_api_base_response(self._task_serializer.serialize(task))
        except RequestException as ex:
            logger_api.error("get_task failed for user %s task %s: %s", self.user.uid, task_key, ex)
            return create_api_base_response(None, ex.error)

    def patch_task(self, task_key: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Apply partial updates to a VTODO."""
        try:
            calendar_user: CalendarUser = self._event_user_for(task_key)
            existing: CalEvent = self.module.get_task(calendar_user, task_key, action=CalendarPermissionAction.MODIFY)
            task_update: CalEvent = self._task_deserializer.deserialize_with_update(existing, body)
            updated: CalEvent = self.module.update_task(calendar_user, task_key, task_update)
            return create_api_base_response(self._task_serializer.serialize(updated))
        except RequestException as ex:
            logger_api.error("patch_task failed for user %s task %s: %s", self.user.uid, task_key, ex)
            return create_api_base_response(None, ex.error)
        except (ValueError, KeyError) as exc:
            logger_api.error("Failed to parse patch body for user %s task %s: %s", self.user.uid, task_key, exc)
            return create_api_base_response(None, ERROR_CALENDAR_JSON_PARSE_FAILED)

    def delete_task(self, task_key: str) -> tuple[dict[str, Any], int]:
        """Delete a VTODO."""
        try:
            self.module.delete_task(self._event_user_for(task_key), task_key)
            return create_api_base_response(None)
        except RequestException as ex:
            logger_api.error("delete_task failed for user %s task %s: %s", self.user.uid, task_key, ex)
            return create_api_base_response(None, ex.error)
