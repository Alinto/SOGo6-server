from __future__ import annotations

import dataclasses
from datetime import datetime
from typing import TYPE_CHECKING

from app.module.calendar.CalendarConst import SCHEDULE_AGENT_DO_NOT_CREATE_EVENT
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalReminder import CalReminder
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.module.calendar.model.enums.ScheduleAgent import ScheduleAgent
from app.module.calendar.repository.RepositoryCalendar import RepositoryCalendar
from app.module.calendar.repository.RepositoryEvent import RepositoryEvent
from app.module.calendar.rrule.RecurrenceScopeEngine import EventAction, ScopeResult
from app.module.calendar.source.CalendarSourceDb import CalendarSourceDb
from app.module.calendar.source.CalendarSourceIcsMirror import CalendarSourceIcsMirror
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_calendar

if TYPE_CHECKING:
    from collections.abc import Iterable

    from app.manager.db.ClientSQL import ClientSQL
    from app.module.calendar.acl.CalendarAclEngine import CalendarAclEngine
    from app.module.calendar.model.CalAttendee import CalAttendee
    from app.module.calendar.model.CalendarUser import CalendarUser
    from app.module.calendar.model.enums.ShowAs import ShowAs
    from app.module.calendar.source.CalendarSource import CalendarSource


# How a person takes part in an event of a calendar shared with it for the event to make it busy: organizer (seen as
# ACCEPTED), accepted or tentative
_SHARED_PARTICIPATIONS: frozenset[AttendeeStatus] = frozenset({AttendeeStatus.ACCEPTED, AttendeeStatus.TENTATIVE})


class CalendarSources:
    """Factory and lookup for CalendarSource instances.

    Entry point for per-calendar access and attendee propagation: the facade resolves a calendar to
    a CalendarSource through here rather than wiring repositories itself. System-wide bulk sweeps
    (reminder activation, external-sync discovery, purge) read their repositories directly, as they
    operate across calendars rather than on a single resolved source.
    """

    def __init__(self, db: ClientSQL, acl: CalendarAclEngine) -> None:
        self._db = db
        self._repo_calendar = RepositoryCalendar(db)
        # Holds the shares: the calendars shared with a user are found through it
        self._acl: CalendarAclEngine = acl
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
        shared: list[CalCalendar] = []
        for key in self._acl.get_keys_shared_with(user_uid=user_uid, owner_uid=owner_uid):
            cal: CalCalendar | None = self._repo_calendar.find_by_key_only(key)
            if cal is not None and cal.user_uid != user_uid:
                shared.append(cal)
        return shared

    def get_all(self, user_uid: str) -> list[CalendarSource]:
        """Return a source for every calendar owned by, or shared by name with, user_uid (not through "anyone").

        This is the access-resolution set (event lookup by key, ACL masking): it ignores
        subscriptions. Listings shown to the user go through :meth:`get_listed` instead.
        """
        owned: list[CalendarSource] = self.get_all_owned(user_uid)
        shared: list[CalCalendar] = self.get_shared_calendars(user_uid)
        return owned + [self.get(cal) for cal in shared]

    def get_all_owned(self, user_uid: str) -> list[CalendarSource]:
        """Return a source for every calendar owned by user_uid, without reading the shares."""
        return [self.get(cal) for cal in self._repo_calendar.find_all(user_uid)]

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
        for source in self.get_all_owned(user_uid):
            event: CalEvent | None = source.get_master_event_by_uid(uid)
            if event is not None:
                return source, event
        return None

    def get_all_masters_by_uid(self, user_uid: str, uid: str, exclude_calendar_key: str) -> list[CalEvent]:
        """Return the master events of a UID in the local calendars user_uid owns but exclude_calendar_key. The mirror
        of a subscription is left out: it may hold the events of the user, its own calendar subscribed to."""
        masters: list[CalEvent] = []
        for source in self.get_all_owned(user_uid):
            if source.calendar.key == exclude_calendar_key or source.calendar.source_type != CalendarSourceType.LOCAL:
                continue
            master: CalEvent | None = source.get_master_event_by_uid(uid)
            if master is not None:
                masters.append(master)
        return masters

    def reaches_copies(self, calendar_user: CalendarUser, event: CalEvent) -> bool:
        """Return whether the writes of an event reach the copies of its attendees and are sent to them: not while its
        client moves it between two calendars of its organizer, as Thunderbird does, written in the new one before
        being deleted from the old one. A move between calendars schedules nothing (RFC 6638 section 3.2.3): another
        local calendar of the owner than the one of the event then holds the series of its UID, with attendees,
        organized by the owner. An import keeps the UID of the events, without their attendees: no move. An event
        without attendees has no copy: the other calendars are not read. The copies follow the newest revision: a
        series of a higher SEQUENCE than the one held reaches them, never an occurrence, which goes with its series.
        """
        if not event.attendees:
            return True
        return not any(
            calendar_user.owner_organizes(master)
            and bool(master.attendees)
            and (event.recurrence_id is not None or master.sequence >= event.sequence)
            for master in self.get_all_masters_by_uid(
                calendar_user.owner.uid, uid=event.require_uid, exclude_calendar_key=event.require_calendar_key
            )
        )

    def require_event(self, user_uid: str, event_key: str) -> tuple[CalendarSource, CalEvent]:
        """Find the source and event by opaque event_key across user_uid's calendars, or raise EVENT_NOT_FOUND.

        event_key is the UUID stored in the key column of sogo_events, not the RFC 5545 uid.
        """
        for source in self.get_all(user_uid):
            event: CalEvent | None = source.get_event(event_key)
            if event is not None:
                return source, event
        # A calendar reached through "anyone" is not among the named shares of get_all: the calendar of the event is
        # read by its key, then reached as get_by_key reaches it, the "anyone" share checked once on its owner
        calendar_key: str | None = RepositoryEvent(self._db).find_calendar_key(event_key)
        reached: CalendarSource | None = (
            self.get_by_key(user_uid=user_uid, key=calendar_key) if calendar_key is not None else None
        )
        found: CalEvent | None = reached.get_event(event_key) if reached is not None else None
        if reached is not None and found is not None:
            return reached, found
        raise RequestException(error=err.ERROR_CALENDAR_EVENT_NOT_FOUND)

    def get_by_key(self, user_uid: str, key: str) -> CalendarSource | None:
        """Return the source for a specific calendar, or None if not found.

        Resolves calendars owned by user_uid, calendars shared with user_uid directly (sogo6_acl),
        and calendars shared with "anyone" when user_uid can see their owner (see CalendarAclEngine.is_shared_with).
        """
        cal = self._repo_calendar.find_by_key(user_uid, key)
        if cal is None:
            candidate: CalCalendar | None = self._repo_calendar.find_by_key_only(key)
            if candidate is not None and self._acl.is_shared_with(user_uid=user_uid, key=key):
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
        expand: bool = True,
        object_names: list[str] | None = None,
    ) -> list[CalEvent]:
        """Return events for user_uid, optionally restricted to a single calendar.

        When calendar_key is None, events from all user calendars are merged and sorted.
        When subscribed_keys is not None, calendars whose key is not in that set are skipped
        entirely (e.g. ``only_subscribe`` filtering from folders.CALENDAR).
        When listed_shared_keys is not None (and calendar_key is None), only the owned calendars
        and the shared ones in that set are scanned (see :meth:`get_listed`); otherwise every
        accessible calendar is.
        ``expand`` and ``object_names`` are given to the sources (see CalendarSource.get_all_events).
        Raises ERROR_CALENDAR_NOT_FOUND if calendar_key is given but does not exist.
        """
        if calendar_key is not None:
            source = self.get_by_key(user_uid, calendar_key)
            if source is None:
                raise RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
            if subscribed_keys is not None and calendar_key not in subscribed_keys:
                return []
            return source.get_all_events(start, end, search, expand=expand, object_names=object_names)
        events: list[CalEvent] = []
        for source in self._listing_sources(user_uid, listed_shared_keys):
            if subscribed_keys is not None and source.calendar.key not in subscribed_keys:
                continue
            events.extend(source.get_all_events(start, end, search, expand=expand, object_names=object_names))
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
        calendar_key: str | None = None,
        addresses: frozenset[str] = frozenset(),
    ) -> list[CalEvent]:
        """Return the events that make user_uid busy, or the events of the calendar of calendar_key.

        Calendars flagged include_in_freebusy=False are skipped entirely. A calendar the user owns gives all its
        events (its answers are counted by FreeBusyEngine); a calendar shared with the user gives only the events it
        organizes or accepted or answered tentatively, found by its addresses in lowercase: none without addresses.
        A calendar given by its key is read whatever its flag: its own busy time is asked.
        Raises ERROR_CALENDAR_NOT_FOUND if calendar_key is given but does not exist.
        """
        if calendar_key is not None:
            source: CalendarSource | None = self.get_by_key(user_uid, calendar_key)
            if source is None:
                raise RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
            return source.get_all_events(start, end)
        events: list[CalEvent] = []
        for source in self.get_all(user_uid):
            if not source.calendar.include_in_freebusy:
                continue
            calendar_events: list[CalEvent] = source.get_all_events(start, end)
            if source.calendar.user_uid != user_uid:
                calendar_events = [
                    event for event in calendar_events if event.participation_for(addresses) in _SHARED_PARTICIPATIONS
                ]
            events.extend(calendar_events)
        events.sort(key=lambda e: e.require_date_start)
        return events

    def get_all_tasks(
        self,
        user_uid: str,
        start: datetime | None = None,
        end: datetime | None = None,
        search: str | None = None,
        calendar_key: str | None = None,
        listed_shared_keys: Iterable[str] | None = None,
        expand: bool = True,
        object_names: list[str] | None = None,
    ) -> list[CalEvent]:
        """Return tasks for user_uid, optionally restricted to a single calendar.

        When calendar_key is None, tasks from all user calendars are merged and sorted.
        listed_shared_keys restricts the shared calendars scanned, as in :meth:`get_all_events`.
        ``expand`` and ``object_names`` are given to the sources (see CalendarSource.get_all_tasks).
        Raises ERROR_CALENDAR_NOT_FOUND if calendar_key is given but does not exist.
        """
        if calendar_key is not None:
            source = self.get_by_key(user_uid, calendar_key)
            if source is None:
                raise RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
            return source.get_all_tasks(start, end, search, expand=expand, object_names=object_names)
        tasks: list[CalEvent] = []
        for source in self._listing_sources(user_uid, listed_shared_keys):
            tasks.extend(source.get_all_tasks(start, end, search, expand=expand, object_names=object_names))
        tasks.sort(key=lambda e: e.require_date_start)
        return tasks

    def update_sync_config(self, calendar: CalCalendar) -> None:
        """Persist sync_config changes for an external calendar."""
        self._repo_calendar.update(calendar)

    def propagate(self, scope_result: ScopeResult, owner_uid: str, original: CalEvent | None = None) -> None:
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

        Only the attendees _gets_copy names get or lose a copy, never the owner of the calendar of the event, owner_uid,
        whose client may list it among the attendees under another of its addresses than the one of the organizer.
        """
        event: CalEvent = scope_result.result
        if not event.organizer or not event.attendees:
            return

        # 1. Replicate touched events to each attendee
        for attendee in event.attendees:
            if attendee.email == event.organizer.email or not self._gets_copy(attendee):
                continue
            att_source: CalendarSource | None = self._resolve_attendee_source(attendee.email)
            if att_source is None or att_source.calendar.user_uid == owner_uid:
                continue
            for evt, action in scope_result.touched:
                try:
                    # An attendee already holding the event, imported from the invitation the client of its organizer
                    # mailed, keeps its own
                    if (
                        action == EventAction.INSERT
                        and evt.recurrence_id is None
                        and att_source.get_master_event_by_uid(evt.require_uid) is not None
                    ):
                        continue
                    # A new event goes to the default calendar; a detached occurrence, the following occurrences cut
                    # from a series and a change go where the attendee holds the series
                    new: bool = action == EventAction.INSERT and evt.recurrence_id is None and not evt.uid_parent_split
                    self._apply_action(
                        att_source if new else self._copy_holder(att_source, evt.uid_parent_split or evt.require_uid),
                        evt,
                        action,
                    )
                except Exception as exc:  # pylint: disable=broad-except
                    logger_calendar.warning(
                        "Could not propagate %s uid=%s to attendee %s: %s", action.value, evt.uid, attendee.email, exc,
                    )

            # 2. Realign detached occurrences if the master moved, only their slots when their writer gives their times
            if scope_result.realign_from is not None and scope_result.realign_to is not None:
                try:
                    holder: CalendarSource = self._copy_holder(att_source, event.require_uid)
                    if scope_result.keep_occurrence_times:
                        holder.move_detached_slots(
                            uid=event.require_uid,
                            old_start=scope_result.realign_from,
                            new_start=scope_result.realign_to,
                        )
                    else:
                        holder.realign_detached_occurrences(
                            uid=event.require_uid,
                            old_start=scope_result.realign_from,
                            new_start=scope_result.realign_to,
                        )
                except Exception as exc:  # pylint: disable=broad-except
                    logger_calendar.warning(
                        "Could not realign detached uid=%s for attendee %s: %s", event.uid, attendee.email, exc,
                    )

        # 3. Sync attendee list (add new attendees, remove old ones)
        if original is not None:
            self._sync_attendee_list(original=original, updated=event, owner_uid=owner_uid)

    def _apply_action(self, att_source: CalendarSource, evt: CalEvent, action: EventAction) -> None:
        """Apply a single propagation action on an attendee's calendar."""
        if action == EventAction.INSERT:
            # A split sub-series (uid_parent_split set) carries THIS attendee's own reminders and TRANSP from
            # their copy of the original series; a plain new event starts without reminders (attendees never
            # inherit the organizer's alarms) and with the TRANSP of the organizer.
            reminders: list[CalReminder] = []
            show_as: ShowAs = evt.show_as
            if evt.uid_parent_split is not None:
                origin: CalEvent | None = att_source.get_master_event_by_uid(evt.uid_parent_split)
                if origin is not None:
                    reminders = origin.reminders
                    show_as = origin.show_as
            # The name of an object belongs to the calendar it was created in: the copy is named when stored
            copy: CalEvent = dataclasses.replace(
                evt.without_schedule_agent(),
                key=None, calendar_key=att_source.calendar.key, object_name=None, reminders=reminders, show_as=show_as,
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

    def _sync_attendee_list(self, original: CalEvent | None, updated: CalEvent, owner_uid: str) -> None:
        """Synchronize attendee list of an event in local calendars.

        Handles three cases based on the difference between original and updated attendees that get a copy (see
        _gets_copy), the other ones never getting nor losing one:
        - original is None (event creation): create a copy for every such attendee.
        - Attendee added, or now getting a copy: create a copy in their calendar, unless they hold it.
        - Attendee removed, or no longer getting a copy: delete their copy, or only the occurrence updated when it is
          one: their series stays.

        Existing attendee copies are NOT updated here - content propagation is handled
        separately by propagate().
        External attendees (no local account) are silently skipped - the iMIP agent handles them -, as is the owner
        of the calendar of the event, owner_uid (see propagate).
        """
        if not updated.organizer:
            return
        organizer_email: str = updated.organizer.email
        copied_original: set[str] = (
            {a.email for a in (original.attendees or []) if self._gets_copy(a)} if original else set()
        )
        copied_updated: set[str] = {a.email for a in (updated.attendees or []) if self._gets_copy(a)}

        added: set[str] = copied_updated - copied_original - {organizer_email}
        removed: set[str] = copied_original - copied_updated - {organizer_email}

        for email in added:
            source: CalendarSource | None = self._resolve_attendee_source(email)
            # An attendee already holding the event, imported from the invitation of the client of its organizer,
            # keeps its own; the owner holds the event of the organizer (see propagate)
            if (
                source is None
                or source.calendar.user_uid == owner_uid
                or source.get_master_event_by_uid(updated.require_uid) is not None
            ):
                continue
            try:
                copy: CalEvent = dataclasses.replace(
                    updated.without_schedule_agent(),
                    key=None, calendar_key=source.calendar.key, object_name=None, reminders=[],
                )
                source.insert_event(copy)
                logger_calendar.info("Propagated event uid=%s to local attendee %s", updated.uid, email)
            except Exception as exc:  # pylint: disable=broad-except
                logger_calendar.warning("Could not propagate event uid=%s to attendee %s: %s", updated.uid, email, exc)

        for email in removed:
            source = self._resolve_attendee_source(email)
            if source is None or source.calendar.user_uid == owner_uid:
                continue
            try:
                source = self._copy_holder(source, updated.require_uid)
                if updated.recurrence_id is None:
                    source.delete_event(updated.require_uid)
                else:
                    occurrence: CalEvent | None = source.get_event_by_recurrence_id(
                        updated.require_uid, updated.recurrence_id
                    )
                    if occurrence is None:
                        source.add_exdate(updated.require_uid, updated.recurrence_id)
                    else:
                        source.delete_occurrence(occurrence)
                logger_calendar.info(
                    "Removed event uid=%s recurrence_id=%s from local attendee %s",
                    updated.uid, updated.recurrence_id, email,
                )
            except Exception as exc:  # pylint: disable=broad-except
                logger_calendar.warning("Could not remove event uid=%s from attendee %s: %s", updated.uid, email, exc)

    @staticmethod
    def _gets_copy(attendee: CalAttendee) -> bool:
        """Return whether the server writes the copy of a local attendee. One whose SCHEDULE-AGENT is CLIENT or NONE
        gets it from the client of the organizer, by mail (RFC 6638 section 7.1): the server writes its copy all the
        same, as SOGo 5 does, unless SCHEDULE_AGENT_DO_NOT_CREATE_EVENT leaves the event to that mail."""
        return not SCHEDULE_AGENT_DO_NOT_CREATE_EVENT or attendee.schedule_agent == ScheduleAgent.SERVER

    def _copy_holder(self, default: CalendarSource, uid: str) -> CalendarSource:
        """Return the calendar of an attendee holding its copy of an event: its default one, else another of its local
        calendars, the copy moved there or the default calendar changed since; the default one when none holds it."""
        if default.get_master_event_by_uid(uid) is not None:
            return default
        for source in self.get_all_owned(default.calendar.user_uid):
            if source.calendar.source_type == CalendarSourceType.LOCAL and source.get_master_event_by_uid(uid):
                return source
        return default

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
            writable: list[CalendarSource] = [s for s in self.get_all_owned(owner_uid) if s.is_writable()]
            source = writable[0] if writable else None
        if source is not None and source.calendar.is_resource and not any_resource and email_key not in self._owner_uid_by_email:
            logger_calendar.info("Attendee %s is a resource calendar not booked by this request: no copy written", attendee_email)
            return None
        return source
