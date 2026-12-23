from __future__ import annotations

from typing import Any

from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.module.calendar.model.enums.CalendarSyncStatus import CalendarSyncStatus
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_api
from app.interface.calendar.InterfaceApiCalendarCalendar import InterfaceApiCalendarCalendar


class InterfaceApiCalendarExternal(InterfaceApiCalendarCalendar):
    """Interface of the external .ics calendars of the REST API: a subscription is a calendar, created and synced
    here, read, renamed and deleted as one."""

    def create_external_calendar(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Create a new external ICS calendar subscription via the common create_calendar flow.

        :param body: Validated request body with ``name``, ``url``, optional ``color`` and ``sync_interval_minutes``.
        :type body: dict
        :return: API envelope with the created calendar, plus HTTP status code.
        :rtype: tuple[dict, int]
        """
        try:
            cal: CalCalendar = CalCalendar(
                user_uid=self.user.uid,
                name=body["name"],
                color=body.get("color"),
                source_type=CalendarSourceType.ICS,
                sync_config={
                    "url": body["url"],
                    "sync_interval_minutes": body.get("sync_interval_minutes", 60),
                    "sync_status": CalendarSyncStatus.PENDING.value,
                },
            )
            created: CalCalendar = self.module.create_calendar(self.user, cal)

            # Add the external calendar key to the user's folders under "EXT"
            if created.key:
                self._user_module.add_folder_key(self.user.uid, "CALENDAR", created.key, owner_key="EXT")

            return create_api_base_response(self._calendar_serializer.serialize(created), code=201)
        except RequestException as ex:
            logger_api.error("create_external_calendar failed for user %s: %s", self.user.uid, ex)
            return create_api_base_response(None, ex.error)

    def sync_external_calendar(self, key: str) -> tuple[dict[str, Any], int]:
        """Enqueue a manual sync of an external ICS calendar and return its ``job_id`` (202).

        The sync runs in the background; the caller polls ``GET /jobs/<job_id>`` for the counters,
        or ``GET /external-calendars/<key>/sync`` for the durable sync status.
        """
        try:
            job_id: str = self.module.enqueue_sync(self.user, key)
            return create_api_base_response({"job_id": job_id}, code=202)
        except RequestException as ex:
            logger_api.error("sync_external_calendar failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def get_sync_status(self, key: str) -> tuple[dict[str, Any], int]:
        """Return the sync status for an external calendar."""
        try:
            status = self.module.get_sync_status(self.user, key)
            return create_api_base_response(self._sync_status_serializer.serialize(status))
        except RequestException as ex:
            logger_api.error("get_sync_status failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)
