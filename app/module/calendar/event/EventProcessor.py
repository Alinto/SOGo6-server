from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from app.manager.cache.CacheLock import CacheLock
from app.manager.cache.RedisLock import with_redis_lock
from app.module.calendar.CalendarConst import (
    MAX_EVENT_FETCH_DAYS, CALENDAR_EVENT_LOCK_PREFIX, RESOURCE_LOCK_TTL_SECONDS, RESOURCE_LOCK_WAIT_SECONDS,
)
from app.module.calendar.acl.CalendarAclEngine import CalendarAclEngine
from app.module.calendar.attendance.AttendanceEngine import AttendanceEngine
from app.module.calendar.booking.ResourceProcessor import ResourceProcessor
from app.module.calendar.file.EventFileProcessor import EventFileProcessor
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalendarPermissions import CalendarPermissions
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.enums.CalendarPermissionAction import CalendarPermissionAction
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.repository.RepositoryEvent import RepositoryEvent
from app.module.calendar.repository.RepositoryReminder import RepositoryReminder
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.rrule.RecurrenceScopeEngine import EventAction, RecurrenceScopeEngine, ScopeResult
from app.module.calendar.source.CalendarSources import CalendarSources
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_calendar
from app.utils.maths.sogo_hash import generate_uuid

if TYPE_CHECKING:
    from app.manager.cache.ClientRedis import ClientRedis
    from app.manager.db.ClientSQL import ClientSQL
    from app.module.calendar.model.CalAttendee import CalAttendee
    from app.module.calendar.model.CalResource import CalResource
    from app.module.calendar.source.CalendarSource import CalendarSource
    from app.module.calendar.calendar.CalendarProcessor import CalendarProcessor

#: Lock held by every call booking resources, from the check of their bookings until the event is copied in
#: their calendars: without it, two requests could both see the last slot free and both take it.
_lock_resources = with_redis_lock(
    keys=ResourceProcessor.lock_keys,
    ttl=RESOURCE_LOCK_TTL_SECONDS,
    wait=RESOURCE_LOCK_WAIT_SECONDS,
    error=err.ERROR_CALENDAR_RESOURCE_LOCKED,
)


class EventProcessor:
    """The events of the calendars: written, read, listed, the answers and the new times of their attendees,
    the checks of their reading and their writing, and the purge of the deleted ones."""

    def __init__(
        self,
        db: ClientSQL,
        sources: CalendarSources,
        acl: CalendarAclEngine,
        cache: ClientRedis | None,
        files: EventFileProcessor,
        calendars: CalendarProcessor,
        bookings: ResourceProcessor,
    ) -> None:
        self._db: ClientSQL = db
        self._sources: CalendarSources = sources
        self._acl: CalendarAclEngine = acl
        self._cache: ClientRedis | None = cache
        self._files: EventFileProcessor = files
        self._calendars: CalendarProcessor = calendars
        self._bookings: ResourceProcessor = bookings

    @_lock_resources
    def create_event(  # pylint: disable=too-many-arguments
        self, calendar_user: CalendarUser, calendar_key: str, event: CalEvent, organizer: CalOrganizer,
        resources: list[CalResource] | None = None, force: bool = False,
    ) -> CalEvent:
        """Persist a new event in the calendar and propagate it to local attendees when the owner or the acting user
        organizes it. The UID of another event or task of the calendar is refused, but for an occurrence of its series
        not detached yet.

        resources are the attendees found to be resources (by the interface): they are booked before
        anything is saved (see ResourceProcessor.book_resources), force lets the organizer override a forceable
        conflict."""
        # get_calendar must resolve as the acting user, not the owner: passing the owner would make
        # get_calendar see "owner accessing their own calendar" and grant full owner permissions,
        # bypassing the acting user's actual ACL rights (see update_event/delete_event, which
        # resolve permissions from the full calendar_user and don't have this issue).
        source: CalendarSource = self._calendars.get_calendar(calendar_user.user, calendar_key)
        calendar: CalCalendar = source.calendar
        event.apply_defaults(
            default_visibility=calendar.default_type,
            default_duration_min=calendar.default_event_duration_min,
        )
        # Checked once the class of the event is known, the calendar giving the one it lacks
        self._acl.check_permission(calendar.permissions, CalendarPermissionAction.CREATE, event=event)
        event.calendar_key = source.calendar.key
        if not event.uid:
            event.uid = generate_uuid()
        elif (source.get_master_event_by_uid(event.uid) if event.recurrence_id is None
              else source.get_event_by_recurrence_id(event.uid, event.recurrence_id)) is not None:
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_DUPLICATE)
        if not event.organizer:
            event.organizer = organizer
        event.validate()
        if resources:
            self._sources.register_attendee_owners({resource.email: resource.uid for resource in resources})
            self._bookings.book_resources(
                booker_uid=calendar_user.user.uid, event=event, resources=resources, force=force
            )
        EventFileProcessor.init_files(source, event)
        try:
            created: CalEvent = (
                self._files.process_create(source=source, event=event, calendar_user=calendar_user)
                if EventFileProcessor.involves(event)
                else source.insert_event(event)
            )
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Unexpected error creating event in calendar %s", calendar_key)
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_INSERT_FAILED) from exc
        try:
            # Propagate changes to attendees, but for an invitation an attendee stores: its organizer has sent it
            if calendar_user.organizes(created) and self._sources.reaches_copies(calendar_user, created):
                self._sources.propagate(scope_result=ScopeResult(
                    result=created, touched=[(created, EventAction.INSERT)],
                ), owner_uid=calendar.user_uid)
            return created
        except Exception as exc:
            logger_calendar.exception("Unexpected error creating event in calendar %s", calendar_key)
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_INSERT_FAILED) from exc

    def get_event(
        self, calendar_user: CalendarUser, event_key: str,
        action: CalendarPermissionAction = CalendarPermissionAction.VIEW,
    ) -> CalEvent:
        """Return a single event by key across the user's calendars, read for an action of the user: to view it, as
        their rights show it (masked as in the listings, see CalendarAclEngine.sanitize_events); for another action,
        whole once the action is allowed on it, as to merge an update into it before update_event (MODIFY).

        :raises RequestException: ERROR_CALENDAR_EVENT_NOT_FOUND for an event the user does not see when viewing it,
            ERROR_CALENDAR_ACCESS_DENIED for an action not allowed on it, whether the user sees it masked or not at all
        """
        source, event = self._sources.require_event(calendar_user.owner.uid, event_key)
        permissions: CalendarPermissions = self._acl.get_permissions(source.calendar, calendar_user)
        if action != CalendarPermissionAction.VIEW:
            self._acl.check_permission(permissions, action, event=event, calendar_user=calendar_user)
            return event
        return self.readable_or_raise(permissions, event, err.ERROR_CALENDAR_EVENT_NOT_FOUND)

    def readable_or_raise(self, permissions: CalendarPermissions, item: CalEvent, not_found: err.E) -> CalEvent:
        """Return an event or task as the acting user may see it (sanitize_events), or raise not_found.

        An item the user may not see at all is reported like an unknown key, as listings drop it,
        so the endpoint does not reveal which keys exist. Also guards deletion: a user cannot delete
        what they cannot see, whatever erase right the share grants.
        """
        visible: list[CalEvent] = self._acl.sanitize_events([item], permissions)
        if not visible:
            raise RequestException(error=not_found)
        return visible[0]

    def check_modify(self, permissions: CalendarPermissions, original: CalEvent, update: CalEvent,
                      calendar_user: CalendarUser) -> None:
        """Raise ERROR_CALENDAR_ACCESS_DENIED unless the acting user may modify original into update.

        MODIFY is checked on the event's visibility class and, when the update moves the event to
        another class, on that target class too: a sharee may not move an event out of, or into, a
        class they cannot modify. The target check keeps the original organizer (MODIFY_IF_ORG
        relies on who organizes the stored event, not on what the update claims).
        """
        self._acl.check_permission(permissions, CalendarPermissionAction.MODIFY, event=original, calendar_user=calendar_user)
        if update.visibility != original.visibility:
            self._acl.check_permission(
                permissions, CalendarPermissionAction.MODIFY,
                event=replace(original, visibility=update.visibility), calendar_user=calendar_user,
            )

    def get_event_permissions(self, calendar_user: CalendarUser, event_key: str) -> CalendarPermissions:
        """Return the acting user's permissions on the calendar holding the given event, or raise NOT_FOUND."""
        source, _ = self._sources.require_event(calendar_user.owner.uid, event_key)
        return self._acl.get_permissions(source.calendar, calendar_user)

    @_lock_resources
    def update_event(  # pylint: disable=too-many-locals,too-many-arguments
        self, calendar_user: CalendarUser, event_key: str, event_update: CalEvent, organizer: CalOrganizer,
        keep_attendee_changes: bool = False, keep_occurrence_times: bool = False,
        resources: list[CalResource] | None = None, force: bool = False,
    ) -> CalEvent:
        """Update an event, handling recurrence scope and attendee propagation. An update changing nothing but the
        SEQUENCE writes nothing (see RecurrenceScopeEngine.process). An attendee changes only their personal
        fields and their answer, with the start they propose (iTIP COUNTER), applied with set_attendance_status, as the
        occurrences they decline by excluding them from the series (RFC 6638 section 3.2.2.3): the last one declined
        is returned. With keep_attendee_changes, for a client that keeps the changes of the attendee in its copy, as
        Outlook does, the copy takes the content they change instead of refusing it, without the organizer being told
        (see RecurrenceScopeEngine.process_attendee_edit). With keep_occurrence_times, for a writer giving the times
        of the detached occurrences it keeps, written next, a series the organizer moves moves only their slots (see
        RecurrenceScopeEngine.process). On an organizer update, the resources still invited are booked again on the new
        state of the event (time moved, recurrence changed, resource added), before anything is saved; resources may
        also hold resources removed from the attendees, so their copy is found and deleted."""
        source, event = self._sources.require_event(calendar_user.owner.uid, event_key)
        perms: CalendarPermissions = self._acl.get_permissions(source.calendar, calendar_user)
        self.check_modify(perms, event, event_update, calendar_user)

        # Organizer-controlled content is editable only by the organizer - either the calendar owner
        # (delegated edit on the owner's own events) or the acting user (MODIFY_IF_ORG on a shared
        # calendar). An attendee on a received invitation cannot touch those (RFC 6638 §3.2.2.1; iTIP
        # RFC 5546) but still owns their personal fields (their VALARM/reminders, conference data, TRANSP)
        # on their own copy, applied here without any propagation.
        is_organizer: bool = not event.organizer or calendar_user.organizes(event)
        if not is_organizer:
            # An attendee edits only their personal fields, on the row they target (master or an
            # existing detached occurrence), and their answer. Organizer-content changes are rejected, or kept
            # on the copy for a client that keeps them; scope handling lives in RecurrenceScopeEngine, not here.
            mail: str = calendar_user.owner.mail
            # The files its client sends back, the ones of its copy, are not a change of the organizer's content
            if EventFileProcessor.involves(event_update):
                self._files.take_received(event_update, calendar_user=calendar_user, keep=False)
            edited: CalEvent = RecurrenceScopeEngine.process_attendee_edit(
                source=source, original=event, event_update=event_update, attendee_email=mail,
                keep_changes=keep_attendee_changes,
            )
            # An answer never records a SEQUENCE above the event's: the next answers would be refused as older
            sequence: int = min(event_update.sequence, event.sequence)
            for answer in RecurrenceScopeEngine.attendee_answers(
                original=event, event_update=event_update, edited=edited, attendee_email=mail
            ):
                edited = self.set_attendance_status(
                    calendar_user=calendar_user,
                    event_key=event_key,
                    status=answer.status,
                    sequence=sequence,
                    recurrence_id=answer.recurrence_id,
                    proposed_date_start=answer.proposed_date_start,
                )
            return edited

        # The content of an invitation is its organizer's: checked against the limits of this server when it writes
        # it, not when an attendee answers an invitation received by mail (RecurrenceScopeEngine checks the changes
        # a client keeps in the copy of its attendee)
        event_update.validate()
        if resources:
            self._sources.register_attendee_owners({resource.email: resource.uid for resource in resources})
            self._bookings.book_resources(
                booker_uid=calendar_user.user.uid, event=event_update, resources=resources, force=force
            )
        try:
            scope_result: ScopeResult = (
                self._files.process_update(
                    source=source,
                    original=event,
                    event_update=event_update,
                    calendar_user=calendar_user,
                    keep_occurrence_times=keep_occurrence_times,
                )
                if EventFileProcessor.involves(event) or EventFileProcessor.involves(event_update)
                else RecurrenceScopeEngine.process(
                    source=source,
                    original=event,
                    event_update=event_update,
                    keep_occurrence_times=keep_occurrence_times,
                )
            )

            if not scope_result.result.organizer:
                scope_result.result.organizer = organizer

            # Propagate changes to attendeees
            if self._sources.reaches_copies(calendar_user, scope_result.result):
                self._sources.propagate(scope_result=scope_result, original=event, owner_uid=source.calendar.user_uid)

            return scope_result.result
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Unexpected error updating event %s", event_key)
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_UPDATE_FAILED) from exc

    def delete_event(
        self, calendar_user: CalendarUser, event_key: str, resources: list[CalResource] | None = None
    ) -> CalEvent | None:
        """Soft-delete an event by key and propagate the deletion to attendees.

        resources are the attendees found to be resources, so their copy is found and soft-deleted too:
        the slot is freed and the row stays as booking history.

        If the event is a detached occurrence, only that row is deleted and its
        recurrence_id is added to the master's EXDATE.
        If the user is the organizer, the deletion is propagated to all attendees.
        If the user is an attendee, only their own copy is deleted.
        An event its client moves to another calendar is deleted alone (see CalendarSources.reaches_copies).

        Returns the deleted event when the acting user is its organizer, so the caller can announce
        the cancellation to attendees (iMIP CANCEL); returns None otherwise (nothing to announce).
        A series deleted lists the attendees of its detached occurrences as well (see CalEvent.with_attendees_of).
        """
        source, event = self._sources.require_event(calendar_user.owner.uid, event_key)
        permissions: CalendarPermissions = self._acl.get_permissions(source.calendar, calendar_user)
        # An event the user cannot see is reported as unknown, whatever erase right they hold.
        self.readable_or_raise(permissions, event, err.ERROR_CALENDAR_EVENT_NOT_FOUND)
        self._acl.check_permission(permissions, CalendarPermissionAction.DELETE, event=event)
        if resources:
            self._sources.register_attendee_owners({resource.email: resource.uid for resource in resources})
        try:
            cancels: bool = calendar_user.owner_organizes(event) and self._sources.reaches_copies(calendar_user, event)
            # Read before they are deleted with their series
            occurrences: list[CalEvent] = (
                source.get_all_occurrences_by_uid(event.require_uid)
                if cancels and event.recurrence_id is None
                else []
            )
            scope_result: ScopeResult = RecurrenceScopeEngine.process_delete(source=source, event=event)
            # Propagate deletion to attendees if the user is the organizer
            if cancels:
                self._sources.propagate(scope_result=scope_result, owner_uid=source.calendar.user_uid)
            if event.files:
                self._files.delete_with_event(event, by_organizer=cancels)
            return event.with_attendees_of(occurrences) if cancels else None
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Unexpected error deleting event %s", event_key)
            raise RequestException(error=err.ERROR_UNKOWN) from exc

    def sanitize_listing(
        self, calendar_user: CalendarUser, items: list[CalEvent], calendar_key: str | None, search: str | None
    ) -> list[CalEvent]:
        """Resolve the user's calendars, or the one of calendar_key, and delegate the ACL masking to the engine. On a
        text search, the items the user only sees masked are dropped (see CalendarAclEngine.sanitize_listing)."""
        if not items:
            return items
        if calendar_key is not None:
            listed: CalendarSource | None = self._sources.get_by_key(calendar_user.owner.uid, calendar_key)
            sources: list[CalendarSource] = [listed] if listed is not None else []
        else:
            sources = self._sources.get_all(calendar_user.owner.uid)
        calendars: dict[str, CalCalendar] = {
            source.calendar.key: source.calendar for source in sources if source.calendar.key is not None
        }
        # get_all has the named shares only: a calendar reached through "anyone" (subscribed) is resolved here,
        # else its events would pass unmasked.
        for key in {item.calendar_key for item in items if item.calendar_key and item.calendar_key not in calendars}:
            reached: CalendarSource | None = self._sources.get_by_key(calendar_user.owner.uid, key)
            if reached is not None:
                calendars[key] = reached.calendar
        return self._acl.sanitize_listing(calendar_user, items, calendars, drop_masked=bool(search))

    def get_all_events(
        self,
        calendar_user: CalendarUser,
        start: datetime | None,
        end: datetime | None,
        search: str | None,
        calendar_key: str | None = None,
        subscribed_keys: set[str] | None = None,
        expand: bool = True,
        object_names: list[str] | None = None,
    ) -> list[CalEvent]:
        """Return events within [start, end], optionally restricted to a single calendar.

        When calendar_key is None, events from the user's listed calendars are merged: the owned ones plus
        the shared ones the acting user subscribed to (a single calendar only needs the ACL).
        The date-range limit is bypassed when a search query is present, or object_names given: they bound what is
        read.
        When subscribed_keys is not None, only events whose calendar is in that set are returned.
        expand and object_names are given to the sources (see CalendarSource.get_all_events).
        """
        if search is None and object_names is None and start is not None and end is not None:
            if (end - start) > timedelta(days=MAX_EVENT_FETCH_DAYS):
                raise RequestException(error=err.ERROR_CALENDAR_DATE_RANGE_TOO_LARGE)
        try:
            owner_uid: str = calendar_user.owner.uid
            listed_shared_keys: list[str] | None = (
                None if calendar_key else self._calendars.subscribed_shared_keys(calendar_user.user)
            )
            events: list[CalEvent] = self._sources.get_all_events(
                owner_uid,
                start,
                end,
                search,
                calendar_key,
                subscribed_keys,
                listed_shared_keys,
                expand=expand,
                object_names=object_names,
            )
            logger_calendar.debug("returned %d events (calendar=%s)", len(events), calendar_key or "all")
            return self.sanitize_listing(calendar_user, events, calendar_key, search)
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Unexpected error fetching events (calendar=%s)", calendar_key)
            raise RequestException(error=err.ERROR_UNKOWN) from exc

    def get_all_events_overlapping(
        self,
        calendar_user: CalendarUser,
        calendar_key: str,
        start: datetime | None,
        end: datetime | None,
        expand: bool,
        object_names: list[str] | None = None,
    ) -> list[CalEvent]:
        """
        Return the events of a calendar overlapping [start, end[, the end excluded, a bound None being open (see
        CalendarSource.get_all_events_overlapping): with expand, their instances, over MAX_EVENT_FETCH_DAYS at most;
        without, all their rows, a series selected by its occurrences.

        :raises RequestException: ERROR_CALENDAR_DATE_RANGE_TOO_LARGE for instances over a range left open or longer
            than MAX_EVENT_FETCH_DAYS, ERROR_CALENDAR_NOT_FOUND for an unknown calendar
        """
        source: CalendarSource = self.require_overlapping_source(
            calendar_user=calendar_user, calendar_key=calendar_key, start=start, end=end, expand=expand,
            max_days=MAX_EVENT_FETCH_DAYS,
        )
        try:
            events: list[CalEvent] = source.get_all_events_overlapping(start, end, expand, object_names)
            return self.sanitize_listing(calendar_user, events, calendar_key, search=None)
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Unexpected error fetching events (calendar=%s)", calendar_key)
            raise RequestException(error=err.ERROR_UNKOWN) from exc

    def require_overlapping_source(
        self, calendar_user: CalendarUser, calendar_key: str, start: datetime | None, end: datetime | None,
        expand: bool, max_days: int,
    ) -> CalendarSource:
        """Return the calendar of a listing of its events or tasks overlapping [start, end[, read for its owner.

        :raises RequestException: ERROR_CALENDAR_DATE_RANGE_TOO_LARGE for instances over a range left open or longer
            than max_days, ERROR_CALENDAR_NOT_FOUND for an unknown calendar
        """
        if expand and (start is None or end is None or end - start > timedelta(days=max_days)):
            raise RequestException(error=err.ERROR_CALENDAR_DATE_RANGE_TOO_LARGE)
        source: CalendarSource | None = self._sources.get_by_key(calendar_user.owner.uid, calendar_key)
        if source is None:
            raise RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
        return source

    def set_attendance_status(
        self, calendar_user: CalendarUser, event_key: str, status: AttendeeStatus, sequence: int,
        recurrence_id: datetime | None = None, proposed_date_start: datetime | None = None,
    ) -> CalEvent:
        """Update the current user's attendance status (PARTSTAT) for an event.

        When recurrence_id is provided, the status applies to a single occurrence only.
        A detached occurrence is created if it does not already exist.
        Does not increment SEQUENCE - PARTSTAT is not a content change (RFC 5545 §3.8.7.4).
        Propagates the status to all other local copies of the event (organizer + other attendees).

        :param calendar_user: The attendee updating their status.
        :param event_key: Opaque key of the attendee's own copy of the event.
        :param status: The new attendance status.
        :param sequence: Revision the caller was shown, required so a stale view cannot answer for a
            slot the organizer has already moved.
        :param recurrence_id: When set, target a single occurrence instead of the whole event.
        :param proposed_date_start: The start the attendee proposes with the answer (iTIP COUNTER), None for none: it
            replaces the one of their previous answer.
        :return: The updated event or occurrence.
        :raises RequestException: ERROR_CALENDAR_EVENT_REVISION_OBSOLETE when sequence is older than
            the stored revision - the event moved after the caller read it.
        :raises RequestException: ERROR_CALENDAR_NOT_ATTENDEE when the owner is not on the guest list.
        :raises RequestException: ERROR_CACHE_LOCK_TIMEOUT while another answer to the event is written too long.
        """
        _, answered = self._sources.require_event(calendar_user.owner.uid, event_key)
        # The answers to an event are written into its copies in every calendar: two written at once would lose one,
        # each copy is read again under the lock of the event
        with CacheLock(self._cache, CALENDAR_EVENT_LOCK_PREFIX + answered.require_uid):
            source, event = self._sources.require_event(calendar_user.owner.uid, event_key)
            self._acl.check_permission(
                self._acl.get_permissions(source.calendar, calendar_user), CalendarPermissionAction.RESPOND, event=event
            )
            try:
                applied: CalEvent | None = AttendanceEngine.apply_response(
                    source=source,
                    event=event,
                    attendee_email=calendar_user.owner.mail,
                    status=status,
                    recurrence_id=recurrence_id,
                    proposed_date_start=proposed_date_start,
                    incoming_sequence=sequence,
                    # A direct answer is being made right now - it is by construction the attendee's
                    # latest response.
                    incoming_dtstamp=datetime.now(timezone.utc),
                )
                if applied is None:
                    raise RequestException(error=err.ERROR_CALENDAR_EVENT_REVISION_OBSOLETE)
                return applied
            except RequestException:
                raise
            except Exception as exc:
                logger_calendar.exception("Unexpected error updating attendance for event %s", event_key)
                raise RequestException(error=err.ERROR_CALENDAR_ATTENDANCE_UPDATE_FAILED) from exc

    def propose_new_time(
        self, calendar_user: CalendarUser, event_key: str, date_start: datetime, sequence: int,
        recurrence_id: datetime | None = None,
    ) -> CalEvent:
        """Record the start the owner proposes for an event it is invited to (iTIP COUNTER, RFC 5546 section 3.2.7),
        with its answer unchanged: the organizer accepts it by moving the event, or declines it (see answer_proposal).

        :param calendar_user: The attendee proposing.
        :param event_key: Opaque key of the attendee's own copy of the event.
        :param date_start: The start proposed, in UTC, the duration of the event kept.
        :param sequence: Revision the caller was shown (see set_attendance_status).
        :param recurrence_id: When set, propose for that single occurrence.
        :return: The updated event or occurrence.
        :raises RequestException: ERROR_CALENDAR_EVENT_NOT_FOUND for a task, which holds no time proposed;
            ERROR_CALENDAR_PROPOSAL_BY_ORGANIZER for the organizer; ERROR_CALENDAR_NOT_ATTENDEE when the owner is not
            invited; the errors of set_attendance_status.
        """
        source, event = self._sources.require_event(calendar_user.owner.uid, event_key)
        if event.component_type == ComponentType.TASK:
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_NOT_FOUND)
        self._acl.check_permission(
            self._acl.get_permissions(source.calendar, calendar_user), CalendarPermissionAction.RESPOND, event=event
        )
        if calendar_user.organizes(event):
            raise RequestException(error=err.ERROR_CALENDAR_PROPOSAL_BY_ORGANIZER)
        # The answer kept is the one of the occurrence when it was answered apart
        answered: CalEvent = (
            source.get_event_by_recurrence_id(event.require_uid, recurrence_id) or event if recurrence_id else event
        )
        answer: AttendeeStatus | None = answered.attendance_status_for(calendar_user.owner.mail)
        if answer is None:
            raise RequestException(error=err.ERROR_CALENDAR_NOT_ATTENDEE)
        return self.set_attendance_status(
            calendar_user=calendar_user,
            event_key=event_key,
            status=answer,
            sequence=sequence,
            recurrence_id=recurrence_id,
            proposed_date_start=date_start,
        )

    def answer_proposal(  # pylint: disable=too-many-arguments
        self, calendar_user: CalendarUser, event_key: str, attendee_email: str, accept: bool,
        recurrence_id: datetime | None = None, resources: list[CalResource] | None = None,
    ) -> CalEvent:
        """Answer the start an attendee proposes for an event the owner organizes (iTIP COUNTER, RFC 5546 section
        3.2.7). Accepted, the event moves to it, its duration kept, the occurrences a series excludes and its end moved
        with it, as an update moving it does: a new revision, the answers to confirm again and the proposals dropped.
        Declined (iTIP DECLINECOUNTER, section 3.2.8), the proposal is removed, the answer of the attendee kept, the
        decline dated as its last answer (see AttendanceEngine.decline_proposal). With recurrence_id, the proposal is
        the one of that detached occurrence: an occurrence not detached holds none.

        :param accept: True to move the event to the start proposed, False to decline it.
        :param resources: The resources invited, booked again on the start proposed when it is accepted (see
            update_event).
        :return: The event or occurrence moved or answered.
        :raises RequestException: ERROR_CALENDAR_EVENT_NOT_FOUND for a task, which holds no time proposed;
            ERROR_CALENDAR_NOT_ORGANIZER when the owner does not organize the event;
            ERROR_CALENDAR_NOT_ATTENDEE when attendee_email is not invited; ERROR_CALENDAR_NO_PROPOSAL when it proposes
            nothing, or, accepted, the start of the event already; ERROR_CALENDAR_JSON_PARSE_FAILED when the event would
            end after 9999; the errors of update_event.
        """
        source, target = self._proposal_target(
            calendar_user=calendar_user, event_key=event_key, recurrence_id=recurrence_id
        )
        proposing: CalAttendee = AttendanceEngine.require_proposal(target, attendee_email)
        if not accept:
            return AttendanceEngine.decline_proposal(source=source, event=target, proposing=proposing)
        return self.update_event(
            calendar_user=calendar_user,
            event_key=target.require_key,
            event_update=AttendanceEngine.accepted_proposal(event=target, proposing=proposing),
            organizer=target.organizer or CalOrganizer(email=calendar_user.owner.mail),
            resources=resources,
        )

    def get_proposal_target(
        self, calendar_user: CalendarUser, event_key: str, recurrence_id: datetime | None = None
    ) -> CalEvent:
        """Return the event, or with recurrence_id its detached occurrence, whose proposals the owner answers (see
        answer_proposal), with its own attendees.

        :raises RequestException: the errors of answer_proposal before it reads the proposal
        """
        _, target = self._proposal_target(calendar_user=calendar_user, event_key=event_key, recurrence_id=recurrence_id)
        return target

    def _proposal_target(
        self, calendar_user: CalendarUser, event_key: str, recurrence_id: datetime | None
    ) -> tuple[CalendarSource, CalEvent]:
        """Return the calendar and the event, or its detached occurrence with recurrence_id, an organizer answers the
        proposals of, once the owner organizes it and the user may modify it.

        :raises RequestException: ERROR_CALENDAR_EVENT_NOT_FOUND for a task; ERROR_CALENDAR_NOT_ORGANIZER when the owner
            does not organize the event; ERROR_CALENDAR_NO_PROPOSAL for an occurrence not detached
        """
        source, event = self._sources.require_event(calendar_user.owner.uid, event_key)
        if event.component_type == ComponentType.TASK:
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_NOT_FOUND)
        perms: CalendarPermissions = self._acl.get_permissions(source.calendar, calendar_user)
        self._acl.check_permission(perms, CalendarPermissionAction.MODIFY, event=event, calendar_user=calendar_user)
        if not calendar_user.organizes(event):
            raise RequestException(error=err.ERROR_CALENDAR_NOT_ORGANIZER)
        target: CalEvent | None = (
            source.get_event_by_recurrence_id(event.require_uid, recurrence_id) if recurrence_id else event
        )
        if target is None:
            raise RequestException(error=err.ERROR_CALENDAR_NO_PROPOSAL)
        # An occurrence may be of another class than its series
        if target is not event:
            self._acl.check_permission(
                perms, CalendarPermissionAction.MODIFY, event=target, calendar_user=calendar_user
            )
        return source, target

    def clean(self, user_uid: str | None = None, calendar_key: str | None = None) -> int:
        """Physically remove soft-deleted event and reminder rows.

        Returns the total number of rows purged. At least one of user_uid or calendar_key must
        be provided. When user_uid is given, all calendars currently owned by that user are cleaned.
        Orphaned reminder rows (soft-deleted) are purged alongside their events.
        """
        repo_event: RepositoryEvent = RepositoryEvent(self._db)
        repo_reminder: RepositoryReminder = RepositoryReminder(self._db)
        total: int = 0
        if calendar_key is not None:
            total += repo_event.purge_deleted(calendar_key)
            total += repo_reminder.purge_deleted()
        elif user_uid is not None:
            keys: list[str] = [s.calendar.require_key for s in self._sources.get_all_owned(user_uid)]
            total += sum(repo_event.purge_deleted(k) for k in keys)
            total += repo_reminder.purge_deleted()
        return total
