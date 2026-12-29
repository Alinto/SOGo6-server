from __future__ import annotations

import dataclasses
from datetime import datetime
from typing import TYPE_CHECKING

from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalReminder import CalReminder
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.module.calendar.repository.RepositoryCalendar import RepositoryCalendar
from app.module.calendar.rrule.RecurrenceScopeProcessor import EventAction, ScopeResult
from app.module.calendar.source.CalendarSourceDb import CalendarSourceDb
from app.module.calendar.source.CalendarSourceIcsMirror import CalendarSourceIcsMirror
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_calendar

if TYPE_CHECKING:
    from collections.abc import Iterable

    from app.factory.share.shareCalendar import ShareCalendar
    from app.manager.db.ClientSQL import ClientSQL
    from app.module.calendar.source.CalendarSource import CalendarSource


class CalendarSources:
    """Factory and lookup for CalendarSource instances.

    Entry point for per-calendar access and attendee propagation: the facade resolves a calendar to
    a CalendarSource through here rather than wiring repositories itself. System-wide bulk sweeps
    (reminder activation, external-sync discovery, purge) read their repositories directly, as they
    operate across calendars rather than on a single resolved source.
    """

    def __init__(self, db: ClientSQL, share: ShareCalendar | None = None) -> None:
        self._db = db
        self._repo_calendar = RepositoryCalendar(db)
        self._share: ShareCalendar | None = share
        # Calendar owner uid of attendees whose uid is not their address (resources), by lowercased address
        self._owner_uid_by_email: dict[str, str] = {}

    def register_attendee_owners(self, owner_uid_by_email: dict[str, str]) -> None:
        """Tell propagation which calendar owner uid holds an attendee's copy, when it is not the address.

        A resource's calendar is owned by its user source uid, which may differ from its address.
        Addresses are matched without case.
        """
        for email, owner_uid in owner_uid_by_email.items():
            self._owner_uid_by_email[email.lower()] = owner_uid

    def get(self, calendar: CalCalendar) -> CalendarSource:
        """Return the appropriate CalendarSource for the given calendar.

        Both local and ICS calendars are backed by the database. ICS calendars
        are read-only mirrors - their events are populated by the sync engine,
        not by direct CRUD operations.
        """
        if calendar.source_type == CalendarSourceType.LOCAL:
            return CalendarSourceDb(self._db, calendar)

        if calendar.source_type == CalendarSourceType.ICS:
            return CalendarSourceIcsMirror(self._db, calendar)

        logger_calendar.error("Unknown source_type=%s for calendar key=%s", calendar.source_type, calendar.key)
        raise RequestException(error=err.ERROR_CALENDAR_NOT_SUPPORTED)

    def get_shared_calendars(self, user_uid: str, owner_uid: str | None = None) -> list[CalCalendar]:
        """Return the calendars shared with user_uid.

        Without owner_uid: the ones shared with user_uid by name (sogo6_acl entries where to_user=user_uid),
        not the "anyone" ones (see Share.get_shared_with). With owner_uid: the ones of owner_uid shared with
        user_uid by name or with "anyone" when it reaches user_uid (see Share.get_shared_by).
        Skips entries whose key no longer resolves to a calendar (deleted
        resource, stale ACL row). Rights are not checked here: an entry granting no visibility class at
        all is still returned.
        """
        if self._share is None:
            return []
        shared: list[CalCalendar] = []
        entries = (self._share.get_shared_with(user_uid) if owner_uid is None
                   else self._share.get_shared_by(owner_uid, user_uid))
        for entry in entries:
            cal: CalCalendar | None = self._repo_calendar.find_by_key_only(entry.key)
            if cal is not None and cal.user_uid != user_uid:
                shared.append(cal)
        return shared

    def get_owned(self, user_uid: str) -> list[CalendarSource]:
        """Return a source for every calendar owned by user_uid, leaving out those shared with them.

        For what concerns the user themself (their availability, the invitations they receive): a
        calendar shared with them belongs to somebody else.
        """
        return [self.get(cal) for cal in self._repo_calendar.find_all(user_uid)]

    def get_all(self, user_uid: str) -> list[CalendarSource]:
        """Return a source for every calendar owned by, or shared by name with, user_uid (not through "anyone").

        This is the access-resolution set (event lookup by key, ACL masking): it ignores
        subscriptions. Listings shown to the user go through :meth:`get_listed` instead.
        """
        owned: list[CalCalendar] = self._repo_calendar.find_all(user_uid)
        shared: list[CalCalendar] = self.get_shared_calendars(user_uid)
        return [self.get(cal) for cal in owned + shared]

    def get_listed(self, user_uid: str, shared_keys: Iterable[str]) -> list[CalendarSource]:
        """Return the calendars listed for user_uid: every owned calendar, plus the shared ones in shared_keys.

        shared_keys are the user's subscriptions (folders.CALENDAR.SUBS). Each one is resolved
        through :meth:`get_by_key`, so a subscription whose share was revoked (or whose calendar
        was deleted) is silently dropped: a subscription never grants access on its own.
        """
        owned: list[CalCalendar] = self._repo_calendar.find_all(user_uid)
        sources: list[CalendarSource] = [self.get(cal) for cal in owned]
        seen_keys: set[str] = {cal.key for cal in owned if cal.key is not None}
        for key in shared_keys:
            if key in seen_keys:
                continue
            source: CalendarSource | None = self.get_by_key(user_uid, key)
            if source is not None:
                sources.append(source)
                seen_keys.add(key)
        return sources

    def get_default(self, user_uid: str) -> CalendarSource | None:
        """Return the default writable calendar source for user_uid, or None if the user has no local calendar."""
        cal: CalCalendar | None = self._repo_calendar.get_default_calendar_for_user(user_uid)
        return self.get(cal) if cal is not None else None

    def find_by_uid(self, user_uid: str, uid: str) -> tuple[CalendarSource, CalEvent] | None:
        """Find a master event by RFC 5545 UID across the calendars owned by user_uid.

        Calendars shared with the user are left out: the same invitation sent to both the user and the
        owner of such a calendar must reach the user's own copy, never the owner's.

        Returns (source, event) for the first calendar containing a master row with that UID,
        or None if no such event exists.
        """
        for source in self.get_owned(user_uid):
            event: CalEvent | None = source.get_master_event_by_uid(uid)
            if event is not None:
                return source, event
        return None

    def require_event(self, user_uid: str, event_key: str) -> tuple[CalendarSource, CalEvent]:
        """Find the source and event by opaque event_key across user_uid's calendars, or raise EVENT_NOT_FOUND.

        event_key is the UUID stored in the key column of sogo_events, not the RFC 5545 uid.
        """
        for source in self.get_all(user_uid):
            event: CalEvent | None = source.get_event(event_key)
            if event is not None:
                return source, event
        raise RequestException(error=err.ERROR_CALENDAR_EVENT_NOT_FOUND)

    def get_by_key(self, user_uid: str, key: str) -> CalendarSource | None:
        """Return the source for a specific calendar, or None if not found.

        Resolves calendars owned by user_uid, calendars shared with user_uid directly (sogo6_acl),
        and calendars shared with "anyone" when user_uid can see their owner (see Share.get_user_or_anyone).
        """
        cal = self._repo_calendar.find_by_key(user_uid, key)
        if cal is None and self._share is not None:
            candidate: CalCalendar | None = self._repo_calendar.find_by_key_only(key)
            if candidate is not None and self._share.get_user_or_anyone(user_uid, key) is not None:
                cal = candidate
        return self.get(cal) if cal is not None else None

    def get_by_share_token(self, share_token: str) -> CalendarSource | None:
        """Return the source for the calendar exposed by this public subscription token.

        Not scoped to a user - the token is the capability granting access to the feed.
        """
        cal = self._repo_calendar.find_by_share_token(share_token)
        return self.get(cal) if cal is not None else None

    def get_all_events(
        self,
        user_uid: str,
        start: datetime | None = None,
        end: datetime | None = None,
        search: str | None = None,
        calendar_key: str | None = None,
        subscribed_keys: set[str] | None = None,
        listed_shared_keys: Iterable[str] | None = None,
    ) -> list[CalEvent]:
        """Return events for user_uid, optionally restricted to a single calendar.

        When calendar_key is None, events from all user calendars are merged and sorted.
        When subscribed_keys is not None, calendars whose key is not in that set are skipped
        entirely (e.g. ``only_subscribe`` filtering from folders.CALENDAR).
        When listed_shared_keys is not None (and calendar_key is None), only the owned calendars
        and the shared ones in that set are scanned (see :meth:`get_listed`); otherwise every
        accessible calendar is.
        Raises ERROR_CALENDAR_NOT_FOUND if calendar_key is given but does not exist.
        """
        if calendar_key is not None:
            source = self.get_by_key(user_uid, calendar_key)
            if source is None:
                raise RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
            if subscribed_keys is not None and calendar_key not in subscribed_keys:
                return []
            return source.get_all_events(start, end, search)
        events: list[CalEvent] = []
        for source in self._listing_sources(user_uid, listed_shared_keys):
            if subscribed_keys is not None and source.calendar.key not in subscribed_keys:
                continue
            events.extend(source.get_all_events(start, end, search))
        events.sort(key=lambda e: e.require_date_start)
        return events

    def _listing_sources(self, user_uid: str, listed_shared_keys: Iterable[str] | None) -> list[CalendarSource]:
        """Sources scanned by a multi-calendar listing: the listed ones, or every accessible one when None."""
        if listed_shared_keys is None:
            return self.get_all(user_uid)
        return self.get_listed(user_uid, listed_shared_keys)

    def get_freebusy_events(
        self,
        user_uid: str,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[CalEvent]:
        """Return events from every calendar owned by user_uid that participates in free/busy.

        Calendars shared with the user are left out: their events are the owner's, not the user's.
        Calendars flagged include_in_freebusy=False are skipped entirely, so their events
        never contribute to the owner's busy slots.
        """
        events: list[CalEvent] = []
        for source in self.get_owned(user_uid):
            if not source.calendar.include_in_freebusy:
                continue
            events.extend(source.get_all_events(start, end))
        events.sort(key=lambda e: e.require_date_start)
        return events

    def get_all_tasks(
        self,
        user_uid: str,
        start: datetime | None = None,
        end: datetime | None = None,
        search: str | None = None,
        calendar_key: str | None = None,
        subscribed_keys: set[str] | None = None,
        listed_shared_keys: Iterable[str] | None = None,
    ) -> list[CalEvent]:
        """Return tasks for user_uid, optionally restricted to a single calendar.

        When calendar_key is None, tasks from all user calendars are merged and sorted.
        When subscribed_keys is not None, calendars whose key is not in that set are skipped
        entirely, as in :meth:`get_all_events` (``only_subscribe`` filtering from folders.CALENDAR).
        listed_shared_keys restricts the shared calendars scanned, as in :meth:`get_all_events`.
        Raises ERROR_CALENDAR_NOT_FOUND if calendar_key is given but does not exist.
        """
        if calendar_key is not None:
            source = self.get_by_key(user_uid, calendar_key)
            if source is None:
                raise RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
            if subscribed_keys is not None and calendar_key not in subscribed_keys:
                return []
            return source.get_all_tasks(start, end, search)
        tasks: list[CalEvent] = []
        for source in self._listing_sources(user_uid, listed_shared_keys):
            if subscribed_keys is not None and source.calendar.key not in subscribed_keys:
                continue
            tasks.extend(source.get_all_tasks(start, end, search))
        tasks.sort(key=lambda e: e.require_date_start)
        return tasks

    def update_sync_config(self, calendar: CalCalendar) -> None:
        """Persist sync_config changes for an external calendar."""
        self._repo_calendar.update(calendar)

    def propagate(self, scope_result: ScopeResult, original: CalEvent | None = None) -> None:
        """Single entry point for all attendee propagation.

        Three responsibilities:
        1. Replicate the touched list (INSERT/UPDATE/DELETE) to each attendee calendar.
           - CREATE: touched contains [(new_event, INSERT)]
           - UPDATE: touched contains [(updated_master, UPDATE)] + split/occurrence entries
           - DELETE: touched contains [(deleted_event, DELETE)]
        2. Realign detached occurrences if the master's date_start moved (shift recurrence_id
           and dates on each attendee's detached rows to match the new series time).
        3. Sync the attendee list when original is provided (add copies for new attendees,
           remove copies for removed attendees).
        """
        event: CalEvent = scope_result.result
        if not event.organizer or not event.attendees:
            return

        # 1. Replicate touched events to each attendee
        for attendee in event.attendees:
            if attendee.email == event.organizer.email:
                continue
            att_source: CalendarSource | None = self._resolve_attendee_source(attendee.email)
            if att_source is None:
                continue
            for evt, action in scope_result.touched:
                try:
                    self._apply_action(att_source, evt, action)
                except Exception as exc:  # pylint: disable=broad-except
                    logger_calendar.warning(
                        "Could not propagate %s uid=%s to attendee %s: %s", action.value, evt.uid, attendee.email, exc,
                    )

            # 2. Realign detached occurrences if the master moved
            if scope_result.realign_from is not None and scope_result.realign_to is not None:
                try:
                    att_source.realign_detached_occurrences(
                        uid=event.require_uid, old_start=scope_result.realign_from, new_start=scope_result.realign_to,
                    )
                except Exception as exc:  # pylint: disable=broad-except
                    logger_calendar.warning(
                        "Could not realign detached uid=%s for attendee %s: %s", event.uid, attendee.email, exc,
                    )

        # 3. Sync attendee list (add new attendees, remove old ones)
        if original is not None:
            self._sync_attendee_list(original=original, updated=event)

    def _apply_action(self, att_source: CalendarSource, evt: CalEvent, action: EventAction) -> None:
        """Apply a single propagation action on an attendee's calendar."""
        if action == EventAction.INSERT:
            # A split sub-series (uid_parent_split set) carries THIS attendee's own reminders from their
            # copy of the original series; a plain new event starts empty (attendees never inherit the
            # organizer's alarms).
            reminders: list[CalReminder] = []
            if evt.uid_parent_split is not None:
                origin: CalEvent | None = att_source.get_master_event_by_uid(evt.uid_parent_split)
                if origin is not None:
                    reminders = origin.reminders
            copy: CalEvent = dataclasses.replace(
                evt, key=None, calendar_key=att_source.calendar.key, reminders=reminders,
            )
            att_source.insert_event(copy)
        elif action == EventAction.UPDATE:
            self._update_attendee_copy(att_source, evt)
        elif action == EventAction.DELETE:
            if evt.recurrence_id is not None:
                att_copy: CalEvent | None = att_source.get_event_by_recurrence_id(evt.require_uid, evt.recurrence_id)
                if att_copy is not None:
                    att_source.delete_occurrence(att_copy)
            else:
                att_source.delete_event(evt.require_uid)

    def _update_attendee_copy(self, att_source: CalendarSource, event: CalEvent) -> None:
        """Find the attendee's copy and update propagatable fields."""
        if event.recurrence_id is not None:
            copy: CalEvent | None = att_source.get_event_by_recurrence_id(event.require_uid, event.recurrence_id)
        else:
            copy = att_source.get_master_event_by_uid(event.require_uid)
        if copy is None:
            return
        copy.apply_propagatable_fields(event)
        att_source.update_event(copy)

    def _sync_attendee_list(self, original: CalEvent | None, updated: CalEvent) -> None:
        """Synchronize attendee list of an event in local calendars.

        Handles three cases based on the difference between original and updated attendees:
        - original is None (event creation): create a copy for every attendee.
        - Attendee added (in updated but not in original): create a copy in their calendar.
        - Attendee removed (in original but not in updated): delete their copy.

        Existing attendee copies are NOT updated here - content propagation is handled
        separately by propagate().
        External attendees (no local account) are silently skipped - the iMIP agent handles them.
        """
        if not updated.organizer:
            return
        organizer_email: str = updated.organizer.email
        original_emails: set[str] = {a.email for a in (original.attendees or [])} if original else set()
        updated_emails: set[str] = {a.email for a in (updated.attendees or [])}

        added: set[str] = updated_emails - original_emails - {organizer_email}
        removed: set[str] = original_emails - updated_emails - {organizer_email}

        for email in added:
            source: CalendarSource | None = self._resolve_attendee_source(email)
            if source is None:
                continue
            try:
                copy: CalEvent = dataclasses.replace(updated, key=None, calendar_key=source.calendar.key, reminders=[])
                source.insert_event(copy)
                logger_calendar.info("Propagated event uid=%s to local attendee %s", updated.uid, email)
            except Exception as exc:  # pylint: disable=broad-except
                logger_calendar.warning("Could not propagate event uid=%s to attendee %s: %s", updated.uid, email, exc)

        for email in removed:
            source = self._resolve_attendee_source(email)
            if source is None:
                continue
            try:
                source.delete_event(updated.require_uid)
                logger_calendar.info("Removed event uid=%s from local attendee %s", updated.uid, email)
            except Exception as exc:  # pylint: disable=broad-except
                logger_calendar.warning("Could not remove event uid=%s from attendee %s: %s", updated.uid, email, exc)

    def _resolve_attendee_source(self, attendee_email: str, any_resource: bool = False) -> CalendarSource | None:
        """Return the default writable calendar source owned by an attendee, or None if external.

        A resource calendar is returned only for a resource registered by the booking of this request
        (register_attendee_owners): its copy of the event is the booking, so it is never written without
        the booking checks. A resource the user cannot see is not registered, it is then treated as an
        external attendee (it gets the invitation mail, no copy). any_resource lifts this rule for the
        administrator, who updates the bookings already made.
        """
        email_key: str = attendee_email.lower()
        owner_uid: str = self._owner_uid_by_email.get(email_key, attendee_email)
        source: CalendarSource | None = self.get_default(owner_uid)
        if source is None:
            writable: list[CalendarSource] = [s for s in self.get_owned(owner_uid) if s.is_writable()]
            source = writable[0] if writable else None
        if source is not None and source.calendar.is_resource and not any_resource and email_key not in self._owner_uid_by_email:
            logger_calendar.info("Attendee %s is a resource calendar not booked by this request: no copy written", attendee_email)
            return None
        return source
