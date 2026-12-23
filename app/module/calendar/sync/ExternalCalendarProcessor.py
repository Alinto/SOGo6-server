from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.module.calendar.model.CalSyncResult import CalSyncResult
from app.module.calendar.model.CalSyncStatus import CalSyncStatus
from app.module.calendar.model.enums.CalendarSyncStatus import CalendarSyncStatus
from app.module.calendar.repository.RepositoryCalendar import RepositoryCalendar
from app.module.calendar.sync.SyncEngine import SyncEngine
from app.module.calendar.jobs.JobRequestSyncExternalManual import JobRequestSyncExternalManual
from app.module.calendar.source.CalendarSources import CalendarSources
from app.utils import errors as err
from app.utils.exceptions import BugException, RequestException
from app.utils.logger.logger import logger_calendar
from app.auth.User import User

if TYPE_CHECKING:
    from app.manager.agent.ClientAgent import ClientAgent
    from app.manager.cache.ClientRedis import ClientRedis
    from app.manager.db.ClientSQL import ClientSQL
    from app.module.calendar.source.CalendarSource import CalendarSource
    from app.module.calendar.calendar.CalendarProcessor import CalendarProcessor


class ExternalCalendarProcessor:
    """The synchronization of the external .ics calendars a user subscribes to."""

    def __init__(
        self,
        db: ClientSQL,
        sources: CalendarSources,
        cache: ClientRedis | None,
        agent: ClientAgent | None,
        calendars: CalendarProcessor,
    ) -> None:
        self._db: ClientSQL = db
        self._sources: CalendarSources = sources
        self._cache: ClientRedis | None = cache
        self._agent: ClientAgent | None = agent
        self._calendars: CalendarProcessor = calendars

    def enqueue_sync(self, user: User, key: str) -> str:
        """Enqueue a manual sync of an external ICS calendar and return the job id.

        ACL/existence and source-type checks run synchronously so the caller sees errors immediately
        (not found / access denied / unsupported). The fetch + mirror itself runs in the worker.

        :param user: The user triggering the sync.
        :param key: Opaque calendar key.
        :return: id of the enqueued Agent job.
        :raises RequestException: ERROR_CALENDAR_NOT_FOUND (also when user may not VIEW it),
            ERROR_CALENDAR_NOT_SUPPORTED, or ERROR_JOB_CONCURRENT_LIMIT.
        """
        if self._agent is None:
            raise RuntimeError("ModuleCalendar.enqueue_sync requires a ClientAgent")
        source: CalendarSource = self._calendars.require_visible_calendar(user, key)
        if source.calendar.source_type != CalendarSourceType.ICS:
            raise RequestException(error=err.ERROR_CALENDAR_NOT_SUPPORTED)
        request: JobRequestSyncExternalManual = JobRequestSyncExternalManual(calendar_key=key)
        return self._agent.enqueue(request, user_uid=user.uid)

    def sync_external_calendar(self, user: User, key: str) -> CalSyncResult:
        """Run the sync of an external ICS calendar (worker-side counterpart of the manual enqueue)."""
        source: CalendarSource = self._calendars.require_visible_calendar(user, key)
        if source.calendar.source_type != CalendarSourceType.ICS:
            raise RequestException(error=err.ERROR_CALENDAR_NOT_SUPPORTED)
        if self._cache is None:
            raise BugException("ModuleCalendar requires a cache for calendar sync")
        engine: SyncEngine = SyncEngine(sources=self._sources, cache=self._cache)
        return engine.sync(source.calendar)

    def sync_all_due_external(self) -> dict[str, int]:
        """Sync every external ICS calendar whose interval has elapsed. System-wide (no user scope).

        Used by the periodic auto-sync job. Each calendar is synced independently: a failure is counted
        and never aborts the batch. A calendar already RUNNING, or not yet due, is skipped.

        :return: aggregate counts ``{"total", "synced", "failed", "skipped"}``.
        """
        if self._cache is None:
            raise BugException("ModuleCalendar requires a cache for calendar sync")
        calendars: list[CalCalendar] = RepositoryCalendar(self._db).find_all_external()
        engine: SyncEngine = SyncEngine(sources=self._sources, cache=self._cache)
        now: datetime = datetime.now(timezone.utc)
        counts: dict[str, int] = {"total": 0, "synced": 0, "failed": 0, "skipped": 0}
        for calendar in calendars:
            counts["total"] += 1
            if not calendar.is_sync_due(now):
                counts["skipped"] += 1
                continue
            try:
                engine.sync(calendar)
                counts["synced"] += 1
            except Exception:  # pylint: disable=broad-exception-caught
                # One calendar (bad URL, unreachable host, parse error) must not abort the whole sweep.
                logger_calendar.exception("Auto-sync failed for calendar %s", calendar.key)
                counts["failed"] += 1
        return counts

    def get_sync_status(self, user: User, key: str) -> CalSyncStatus:
        """Return the sync status for an external calendar the user owns or may VIEW (else ERROR_CALENDAR_NOT_FOUND)."""
        source: CalendarSource = self._calendars.require_visible_calendar(user, key)
        if source.calendar.source_type != CalendarSourceType.ICS:
            raise RequestException(error=err.ERROR_CALENDAR_NOT_SUPPORTED)
        config: dict = source.calendar.sync_config or {}
        return CalSyncStatus(
            sync_status=CalendarSyncStatus(config.get("sync_status", CalendarSyncStatus.UNDEFINED.value)),
            last_sync=config.get("last_sync"),
            sync_error=config.get("sync_error"),
        )
