from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from app.module.calendar.CalendarConst import IMPORT_REMOVES_ATTENDEES, IMPORT_REWRITES_OWNERSHIP, MAX_IMPORT_ICS_BYTES
from app.module.calendar.serializer.CalEventSerializerIcal import CalEventSerializerIcal
from app.module.calendar.serializer.CalEventsSerializerIcal import CalEventsSerializerIcal
from app.module.calendar.serializer.CalCalendarSerializerIcal import CalCalendarSerializerIcal
from app.module.calendar.acl.CalendarAclEngine import CalendarAclEngine
from app.module.calendar.model.CalendarPermissions import CalendarPermissions
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.enums.CalendarPermissionAction import CalendarPermissionAction
from app.module.calendar.model.CalSyncResult import CalSyncResult
from app.module.calendar.sync.SyncEngine import SyncEngine
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.jobs.JobRequestExportIcs import JobRequestExportIcs
from app.module.calendar.jobs.JobRequestImportIcs import JobRequestImportIcs
from app.module.calendar.source.CalendarSources import CalendarSources
from app.utils import errors as err
from app.utils.exceptions import BugException, RequestException
from app.auth.User import User

if TYPE_CHECKING:
    from app.manager.agent.ClientAgent import ClientAgent
    from app.manager.cache.ClientRedis import ClientRedis
    from app.module.calendar.source.CalendarSource import CalendarSource
    from app.module.calendar.calendar.CalendarProcessor import CalendarProcessor
    from app.module.calendar.event.EventProcessor import EventProcessor


class CalendarImportExportProcessor:
    """The export and the import of the calendars in iCalendar."""

    def __init__(
        self,
        sources: CalendarSources,
        acl: CalendarAclEngine,
        cache: ClientRedis | None,
        agent: ClientAgent | None,
        calendars: CalendarProcessor,
        events: EventProcessor,
    ) -> None:
        self._sources: CalendarSources = sources
        self._acl: CalendarAclEngine = acl
        self._cache: ClientRedis | None = cache
        self._agent: ClientAgent | None = agent
        self._calendars: CalendarProcessor = calendars
        self._events: EventProcessor = events

    def serialize_to_ics(
        self, user: User, key: str,
        date_start: datetime | None = None, date_end: datetime | None = None,
    ) -> str:
        """Serialize all events and tasks of a calendar to a VCALENDAR string.

        Synchronous helper used by the Agent worker that actually produces the
        export. The API surface goes through :meth:`export_calendar` (async).

        Recurring masters are exported with their RRULE intact; expansion happens client-side.
        ``date_start`` and ``date_end`` bound the export window on event ``date_start`` /
        recurrence end; both are optional and default to no bound on their side (1970 -> +inf).

        :param user: The calendar owner triggering the export.
        :param key: Opaque calendar key.
        :param date_start: Optional lower bound on event date_start.
        :param date_end: Optional upper bound on event date_start (recurring masters whose
            window reaches this date are included).
        :return: A VCALENDAR string ready to be served as ``text/calendar``.
        """
        source: CalendarSource = self._calendars.get_calendar(user, key)
        self._acl.check_permission(source.calendar.permissions, CalendarPermissionAction.VIEW)
        # A sharee exports what they may see: each event per its visibility class, as in listings.
        return self.serialize_calendar_to_ics(source, date_start, date_end, permissions=source.calendar.permissions)

    def export_calendar(
        self, user: User, key: str,
        date_start: datetime | None = None, date_end: datetime | None = None,
    ) -> str:
        """Enqueue an ICS export as an Agent job and return the job id.

        ACL and existence checks run synchronously so the caller sees access
        errors immediately (404 / 403). The serialisation itself runs in the
        worker. The concurrency gate (one export at a time per user) lives in
        ``ClientAgent.enqueue`` via ``JobRequest.max_concurrent``.

        :param user: The calendar owner triggering the export.
        :param key: Opaque calendar key.
        :param date_start: Optional lower bound on event date_start.
        :param date_end: Optional upper bound on event date_start.
        :return: id of the enqueued Agent job.
        :raises RequestException: ERROR_CALENDAR_NOT_FOUND, ERROR_CALENDAR_ACCESS_DENIED,
            or ERROR_JOB_CONCURRENT_LIMIT.
        """
        if self._agent is None:
            raise RuntimeError("ModuleCalendar.export_calendar requires a ClientAgent")
        source: CalendarSource = self._calendars.get_calendar(user, key)
        self._acl.check_permission(source.calendar.permissions, CalendarPermissionAction.VIEW)
        request: JobRequestExportIcs = JobRequestExportIcs(
            calendar_key=key,
            date_start=date_start.isoformat() if date_start else None,
            date_end=date_end.isoformat() if date_end else None,
        )
        return self._agent.enqueue(request, user_uid=user.uid)

    def serialize_calendar_to_ics(
        self, source: CalendarSource, date_start: datetime | None = None, date_end: datetime | None = None,
        refresh_interval: timedelta | None = None, permissions: CalendarPermissions | None = None,
    ) -> str:
        """Serialize a calendar (header + events and tasks) to a VCALENDAR string.

        expand=False keeps recurring masters with their RRULE intact and includes VTODO,
        so the output mirrors the stored components rather than flat occurrences.
        ``refresh_interval`` advertises a resync period - set for live subscription feeds only.
        ``permissions``, when given, filters and masks each event per its visibility class
        (sanitize_events); None exports everything (the owner's public feed).
        """
        events: list[CalEvent] = source.get_all_events(date_start, date_end, expand=False)
        events.extend(source.get_all_tasks(date_start, date_end, expand=False))
        if permissions is not None:
            events = self._acl.sanitize_events(events, permissions)
        source.calendar.events = events
        serializer: CalCalendarSerializerIcal = CalCalendarSerializerIcal(
            CalEventsSerializerIcal(CalEventSerializerIcal()), refresh_interval=refresh_interval,
        )
        return serializer.serialize(source.calendar)

    def import_calendar(self, user: User, key: str, ics_text: str, is_async: bool = True) -> str | CalSyncResult:
        """Import an ICS payload into a calendar, optionally synchronously or asynchronously.

        Size and ACL checks run synchronously so the caller sees errors immediately
        (not found / access denied / too large). The uploaded document is offloaded to the large store
        and only its reference travels in the job payload; the worker reads it
        back, applies the import via :meth:`apply_import`, then deletes the blob.

        When ``is_async=True`` (default), enqueues an Agent job and returns the job id.
        When ``is_async=False``, applies the import synchronously and returns the CalSyncResult.

        :param user: The user importing the file.
        :param key: Opaque key of the destination calendar.
        :param ics_text: Decoded VCALENDAR text (the byte-accurate size cap is enforced at the API read).
        :param is_async: Whether to run the import asynchronously (default: True).
        :return: Job id string (if async) or CalSyncResult (if sync).
        :raises RequestException: ERROR_CALENDAR_NOT_FOUND, ERROR_CALENDAR_ACCESS_DENIED,
            ERROR_CALENDAR_NOT_SUPPORTED, ERROR_CALENDAR_IMPORT_TOO_LARGE, or
            ERROR_JOB_CONCURRENT_LIMIT.
        """
        if len(ics_text) > MAX_IMPORT_ICS_BYTES:
            raise RequestException(error=err.ERROR_CALENDAR_IMPORT_TOO_LARGE)
        source: CalendarSource = self._calendars.get_calendar(user, key)
        self._acl.check_permission(source.calendar.permissions, CalendarPermissionAction.CREATE)
        if not source.is_writable():
            raise RequestException(error=err.ERROR_CALENDAR_NOT_SUPPORTED)

        if is_async:
            if self._agent is None:
                raise RuntimeError("ModuleCalendar.import_calendar requires a ClientAgent for async import")
            ref: str = self._agent.get_large_store().save_text(ics_text, "text/calendar")
            try:
                request: JobRequestImportIcs = JobRequestImportIcs(calendar_key=key, source_ref=ref)
                return self._agent.enqueue(request, user_uid=user.uid)
            except Exception:
                # If we couldn't queue the job, the uploaded blob would dangle - drop it.
                self._agent.get_large_store().delete(ref)
                raise
        else:
            # Synchronous import: apply directly and return the result
            return self.apply_import(user, key, ics_text)

    def apply_import(self, user: User, key: str, ics_text: str) -> CalSyncResult:
        """Apply a VCALENDAR payload into a writable calendar (additive merge).

        Synchronous helper run by the Agent worker. The API surface goes through
        :meth:`import_calendar` (async).

        The importer takes ownership of every imported event when
        :data:`CalendarConst.IMPORT_REWRITES_OWNERSHIP` is True: the organizer is rewritten
        to the importer and the SEQUENCE reset. Attendees are preserved unless
        :data:`CalendarConst.IMPORT_REMOVES_ATTENDEES` is True, in which case the guest list
        is stripped from every imported event. Events with the same UID as an existing local
        row are updated; events absent from the payload are left untouched (unlike a mirror
        sync).

        Creating events requires CREATE on the calendar. Updating an existing one also requires
        MODIFY on it, as update_event does: the events the importer may not modify are skipped.

        Events whose datetimes carry no explicit timezone (RFC 5545 floating time) are
        anchored to the destination calendar's timezone - itself defaulted to the user's
        timezone at creation time.

        :param user: The user importing the file (becomes the new organizer when rewriting).
        :param key: Opaque key of the destination calendar.
        :param ics_text: Raw VCALENDAR payload (UTF-8 decoded).
        :return: Counters of inserted, updated and deleted rows (deleted is always 0).
        :raises RequestException: ERROR_CALENDAR_NOT_SUPPORTED if the target calendar is not
            writable (ICS mirror, denied permission); ERROR_CALENDAR_IMPORT_TOO_LARGE if the
            payload exceeds the size limit.
        """
        if len(ics_text.encode("utf-8")) > MAX_IMPORT_ICS_BYTES:
            raise RequestException(error=err.ERROR_CALENDAR_IMPORT_TOO_LARGE)
        source: CalendarSource = self._calendars.get_calendar(user, key)
        self._acl.check_permission(source.calendar.permissions, CalendarPermissionAction.CREATE)
        if not source.is_writable():
            raise RequestException(error=err.ERROR_CALENDAR_NOT_SUPPORTED)
        if self._cache is None:
            raise BugException("ModuleCalendar requires a cache for calendar sync")
        permissions: CalendarPermissions | None = source.calendar.permissions
        if permissions is None:
            raise BugException("apply_import called before permissions were resolved")
        calendar_user: CalendarUser = CalendarUser(user=user, owner=User(uid=source.calendar.user_uid))

        def can_update(stored: CalEvent, incoming: CalEvent) -> bool:
            """Tell if the importer may modify the stored event into the incoming one."""
            try:
                self._events.check_modify(permissions, stored, incoming, calendar_user)
            except RequestException:
                return False
            return True

        engine: SyncEngine = SyncEngine(sources=self._sources, cache=self._cache)
        return engine.apply_ics(
            source.calendar, ics_text,
            delete_missing=False,
            default_timezone=source.calendar.timezone,
            rewrite_owner_email=user.mail if IMPORT_REWRITES_OWNERSHIP else None,
            remove_attendees=IMPORT_REMOVES_ATTENDEES,
            keep_files=True,
            can_update=can_update,
        )
