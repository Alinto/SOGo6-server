from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from app.module.calendar.CalendarConst import MAX_TASK_FETCH_DAYS
from app.module.calendar.acl.CalendarAclEngine import CalendarAclEngine
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalendarPermissions import CalendarPermissions
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.enums.CalendarPermissionAction import CalendarPermissionAction
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.source.CalendarSources import CalendarSources
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_calendar
from app.utils.maths.sogo_hash import generate_uuid

if TYPE_CHECKING:
    from app.module.calendar.source.CalendarSource import CalendarSource
    from app.module.calendar.calendar.CalendarProcessor import CalendarProcessor
    from app.module.calendar.event.EventProcessor import EventProcessor


class TaskProcessor:
    """The tasks (VTODO) of the calendars."""

    def __init__(
        self, sources: CalendarSources, acl: CalendarAclEngine, calendars: CalendarProcessor, events: EventProcessor,
    ) -> None:
        self._sources: CalendarSources = sources
        self._acl: CalendarAclEngine = acl
        self._calendars: CalendarProcessor = calendars
        self._events: EventProcessor = events

    def create_task(self, calendar_user: CalendarUser, calendar_key: str, task: CalEvent) -> CalEvent:
        """Persist a new VTODO in the calendar and return it. The UID of another event or task of the calendar is
        refused."""
        # See create_event: resolve as the acting user, not the owner, or the ACL check is bypassed.
        source: CalendarSource = self._calendars.get_calendar(calendar_user.user, calendar_key)
        # Mark it a task before defaulting so the calendar default duration never forces a due date.
        task.component_type = ComponentType.TASK
        calendar: CalCalendar = source.calendar
        task.apply_defaults(
            default_visibility=calendar.default_type,
            default_duration_min=calendar.default_event_duration_min,
        )
        # See create_event: checked once the class of the task is known
        self._acl.check_permission(calendar.permissions, CalendarPermissionAction.CREATE, event=task)
        task.calendar_key = source.calendar.key
        if not task.uid:
            task.uid = generate_uuid()
        elif source.get_master_event_by_uid(task.uid) is not None:
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_DUPLICATE)
        task.validate()
        # See create_event: files are only added by the file methods
        task.files = []
        try:
            created: CalEvent = source.insert_event(task)
            return created
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Unexpected error creating task in calendar %s", calendar_key)
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_INSERT_FAILED) from exc

    def get_task(
        self, calendar_user: CalendarUser, task_key: str,
        action: CalendarPermissionAction = CalendarPermissionAction.VIEW,
    ) -> CalEvent:
        """Return a single VTODO by key, read for an action of the user as get_event reads an event.

        :raises RequestException: ERROR_CALENDAR_TASK_NOT_FOUND for a key that is no task, or a task the user does not
            see when viewing it, ERROR_CALENDAR_ACCESS_DENIED for an action not allowed on it
        """
        source, task = self._sources.require_event(calendar_user.owner.uid, task_key)
        if task.component_type != ComponentType.TASK:
            raise RequestException(error=err.ERROR_CALENDAR_TASK_NOT_FOUND)
        permissions: CalendarPermissions = self._acl.get_permissions(source.calendar, calendar_user)
        if action != CalendarPermissionAction.VIEW:
            self._acl.check_permission(permissions, action, event=task, calendar_user=calendar_user)
            return task
        return self._events.readable_or_raise(permissions, task, err.ERROR_CALENDAR_TASK_NOT_FOUND)

    def update_task(self, calendar_user: CalendarUser, task_key: str, task_update: CalEvent) -> CalEvent:
        """Persist an already-merged VTODO update."""
        source, task = self._sources.require_event(calendar_user.owner.uid, task_key)
        if task.component_type != ComponentType.TASK:
            raise RequestException(error=err.ERROR_CALENDAR_TASK_NOT_FOUND)
        self._events.check_modify(
            self._acl.get_permissions(source.calendar, calendar_user), task, task_update, calendar_user,
        )
        task_update.validate()
        try:
            source.update_event(task_update)
            return task_update
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Unexpected error updating task %s", task_key)
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_UPDATE_FAILED) from exc

    def delete_task(self, calendar_user: CalendarUser, task_key: str) -> None:
        """Soft-delete a VTODO by key."""
        source, task = self._sources.require_event(calendar_user.owner.uid, task_key)
        if task.component_type != ComponentType.TASK:
            raise RequestException(error=err.ERROR_CALENDAR_TASK_NOT_FOUND)
        permissions: CalendarPermissions = self._acl.get_permissions(source.calendar, calendar_user)
        # A task the user cannot see is reported as unknown, whatever erase right they hold.
        self._events.readable_or_raise(permissions, task, err.ERROR_CALENDAR_TASK_NOT_FOUND)
        self._acl.check_permission(permissions, CalendarPermissionAction.DELETE, event=task)
        try:
            source.delete_event(task.require_uid)
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Unexpected error deleting task %s", task_key)
            raise RequestException(error=err.ERROR_UNKOWN) from exc

    def get_all_tasks(
        self,
        calendar_user: CalendarUser,
        start: datetime | None,
        end: datetime | None,
        search: str | None,
        calendar_key: str | None = None,
        expand: bool = True,
        object_names: list[str] | None = None,
    ) -> list[CalEvent]:
        """Return VTODO tasks within [start, end], optionally restricted to a single calendar.

        When calendar_key is None, tasks from the user's listed calendars are merged, as in get_all_events.
        The date-range limit is bypassed when a search query is present, or object_names given: they bound what is
        read.
        expand and object_names are given to the sources (see CalendarSource.get_all_events).
        """
        if search is None and object_names is None and start is not None and end is not None:
            if (end - start) > timedelta(days=MAX_TASK_FETCH_DAYS):
                raise RequestException(error=err.ERROR_CALENDAR_DATE_RANGE_TOO_LARGE)
        try:
            listed_shared_keys: list[str] | None = (
                None if calendar_key else self._calendars.subscribed_shared_keys(calendar_user.user)
            )
            tasks: list[CalEvent] = self._sources.get_all_tasks(
                calendar_user.owner.uid,
                start,
                end,
                search,
                calendar_key,
                listed_shared_keys,
                expand=expand,
                object_names=object_names,
            )
            logger_calendar.debug("returned %d tasks (calendar=%s)", len(tasks), calendar_key or "all")
            return self._events.sanitize_listing(calendar_user, tasks, calendar_key, search)
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Unexpected error fetching tasks (calendar=%s)", calendar_key)
            raise RequestException(error=err.ERROR_UNKOWN) from exc

    def get_all_tasks_overlapping(
        self,
        calendar_user: CalendarUser,
        calendar_key: str,
        start: datetime | None,
        end: datetime | None,
        expand: bool,
        object_names: list[str] | None = None,
    ) -> list[CalEvent]:
        """Return the tasks of a calendar overlapping [start, end[, as get_all_events_overlapping, their instances over
        MAX_TASK_FETCH_DAYS at most."""
        source: CalendarSource = self._events.require_overlapping_source(
            calendar_user=calendar_user, calendar_key=calendar_key, start=start, end=end, expand=expand,
            max_days=MAX_TASK_FETCH_DAYS,
        )
        try:
            tasks: list[CalEvent] = source.get_all_tasks_overlapping(start, end, expand, object_names)
            return self._events.sanitize_listing(calendar_user, tasks, calendar_key, search=None)
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Unexpected error fetching tasks (calendar=%s)", calendar_key)
            raise RequestException(error=err.ERROR_UNKOWN) from exc
