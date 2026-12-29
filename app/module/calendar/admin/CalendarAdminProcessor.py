from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from app.module.calendar.CalendarConst import ADMIN_EVENTS_MAX_DAYS
from app.module.calendar.repository.RepositoryCalendar import RepositoryCalendar
from app.module.calendar.repository.RepositoryEvent import RepositoryEvent
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_calendar

if TYPE_CHECKING:
    from app.manager.db.ClientSQL import ClientSQL
    from app.module.calendar.booking.ResourceProcessor import ResourceProcessor
    from app.module.calendar.event.EventProcessor import EventProcessor
    from app.module.calendar.model.CalCalendar import CalCalendar
    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.model.CalResource import CalResource
    from app.module.calendar.source.CalendarSource import CalendarSource
    from app.module.calendar.source.CalendarSources import CalendarSources


class CalendarAdminProcessor:
    """The calendars and the events of any user as a SOGo administrator reads and writes them: no ACL check, every
    row shown in full, as the history of the bookings of a resource."""

    def __init__(
        self, db: ClientSQL, sources: CalendarSources, resources: ResourceProcessor, events: EventProcessor
    ) -> None:
        self._db: ClientSQL = db
        self._sources: CalendarSources = sources
        self._resources: ResourceProcessor = resources
        self._events: EventProcessor = events

    def list_calendars(self, owner_uid: str) -> list[CalCalendar]:
        """Calendars owned by owner_uid (not the ones shared with them)."""
        return [source.calendar for source in self._sources.get_all_owned(owner_uid)]

    def resource_calendar_keys(self, resource_uids: list[str]) -> dict[str, str]:
        """Key of the calendar of each resource already booked once (its default calendar), by uid, in one query."""
        return {
            uid: calendar.require_key
            for uid, calendar in RepositoryCalendar(self._db).find_default_calendars(resource_uids).items()
        }

    def list_events(
        self, owner_uid: str, calendar_key: str, start: datetime, end: datetime, include_deleted: bool = False
    ) -> list[tuple[CalEvent, bool]]:
        """Stored rows of a calendar overlapping [start, end] with their deleted flag, never masked.

        Rows are not expanded (a series is its master plus its detached occurrences): this is the
        history of a calendar, e.g. who booked a resource, cancelled and deleted bookings included.
        The range is at most ADMIN_EVENTS_MAX_DAYS (ERROR_CALENDAR_DATE_RANGE_TOO_LARGE above).
        """
        if end <= start:
            raise RequestException(error=err.ERROR_CALENDAR_INVALID_DATE_RANGE)
        if end - start > timedelta(days=ADMIN_EVENTS_MAX_DAYS):
            raise RequestException(error=err.ERROR_CALENDAR_DATE_RANGE_TOO_LARGE)
        source: CalendarSource = self._require_calendar(owner_uid=owner_uid, calendar_key=calendar_key)
        return RepositoryEvent(self._db).find_rows_for_admin(source.calendar.require_key, start, end, include_deleted)

    def delete_event(self, owner_uid: str, calendar_key: str, event_key: str) -> CalEvent:
        """Soft-delete an event (the whole series, its detached occurrences included) from one calendar.

        Only this calendar's copy is removed: on a resource calendar it frees the slot, the copies of the
        organizer and of the attendees are left as they are (see remove_resource to also update them).
        """
        source: CalendarSource = self._require_calendar(owner_uid=owner_uid, calendar_key=calendar_key)
        event: CalEvent | None = source.get_event(event_key)
        if event is None:
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_NOT_FOUND)
        source.delete_event(event.require_uid)
        logger_calendar.info(
            "Administrator deleted event uid=%s from calendar %s of %s", event.uid, calendar_key, owner_uid
        )
        return event

    def clean(self, owner_uid: str, calendar_key: str | None = None) -> int:
        """Purge the soft-deleted rows of one calendar of owner_uid, or of all their calendars."""
        if calendar_key is not None:
            self._require_calendar(owner_uid=owner_uid, calendar_key=calendar_key)
            return self._events.clean(calendar_key=calendar_key)
        return self._events.clean(user_uid=owner_uid)

    def remove_resource(  # pylint: disable=too-many-locals
        self, resource: CalResource, event_key: str
    ) -> tuple[CalEvent, str | None]:
        """Take a resource off an event: its booking is deleted and it leaves the attendee list of every
        local copy (organizer and attendees), whose SEQUENCE is increased as for an organizer change.

        event_key is the key of the event in the resource calendar.
        Returns the event without the resource (the organizer's copy when local) and the uid owning that
        copy (None when the organizer is not local), so the caller can send the update to the attendees.
        """
        calendar, _ = self._resources.ensure_resource_calendar(resource)
        resource_source: CalendarSource = self._sources.get(calendar)
        booked: CalEvent | None = resource_source.get_event(event_key)
        if booked is None:
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_NOT_FOUND)
        uid: str = booked.require_uid
        resource_source.delete_event(uid)

        emails: list[str] = [
            attendee.email for attendee in booked.attendees if attendee.email.lower() != resource.email_key
        ]
        organizer_email: str | None = booked.organizer.email if booked.organizer else None
        result: CalEvent = replace(booked)
        organizer_uid: str | None = None
        for email in ([organizer_email] if organizer_email else []) + emails:
            source: CalendarSource | None = self._sources._resolve_attendee_source(  # pylint: disable=protected-access
                email, any_resource=True
            )
            if source is None:
                continue
            copy: CalEvent | None = source.get_master_event_by_uid(uid)
            if copy is None:
                continue
            rows: list[CalEvent] = [copy] + RepositoryEvent(self._db).find_detached_occurrences(
                source.calendar.require_key, uid
            )
            for row in rows:
                row.attendees = [a for a in row.attendees if a.email.lower() != resource.email_key]
                row.sequence = (row.sequence or 0) + 1
                source.update_event_or_fail(row, "removing a resource from an event")
            if email == organizer_email:
                result, organizer_uid = copy, source.calendar.user_uid
        if organizer_uid is None:
            result.attendees = [a for a in result.attendees if a.email.lower() != resource.email_key]
            result.sequence = (result.sequence or 0) + 1
        logger_calendar.info("Administrator removed resource %s from event uid=%s", resource.uid, uid)
        return result, organizer_uid

    def _require_calendar(self, owner_uid: str, calendar_key: str) -> CalendarSource:
        """The source of a calendar owned by owner_uid, or ERROR_CALENDAR_NOT_FOUND."""
        for source in self._sources.get_all_owned(owner_uid):
            if source.calendar.key == calendar_key:
                return source
        raise RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
