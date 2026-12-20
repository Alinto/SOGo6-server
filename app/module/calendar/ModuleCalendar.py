from __future__ import annotations  # pylint: disable=too-many-lines

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from app.manager.cache.CacheLock import CacheLock
from app.module.calendar.CalendarConst import (
    IMPORT_REMOVES_ATTENDEES, IMPORT_REWRITES_OWNERSHIP, MAX_EVENT_FETCH_DAYS, MAX_FREEBUSY_DAYS,
    MAX_IMPORT_ICS_BYTES, MAX_TASK_FETCH_DAYS, PUBLIC_SUBSCRIPTION_REFRESH, SHARE_TOKEN_LENGTH,
    DEFAULT_CALENDAR_NAME, CALENDAR_EVENT_LOCK_PREFIX
)
from app.module.calendar.serializer.CalEventSerializerIcal import CalEventSerializerIcal
from app.module.calendar.serializer.CalEventsSerializerIcal import CalEventsSerializerIcal
from app.module.calendar.serializer.CalCalendarSerializerIcal import CalCalendarSerializerIcal
from app.module.calendar.freebusy.FreeBusyEngine import FreeBusyEngine, FreeBusyPrefs
from app.module.calendar.imip.ImipBuilder import ImipBuilder
from app.module.calendar.imip.ImipMethod import ImipMethod
from app.module.calendar.imip.ImipParser import ImipParser
from app.module.calendar.imip.ImipProcessor import ImipProcessor
from app.module.calendar.acl.CalendarAclEngine import CalendarAclEngine
from app.factory.share.RepositoryAcl import AclEntry
from app.factory.share.shareCalendar import ShareCalendar
from app.module.calendar.attendance.AttendanceProcessor import AttendanceProcessor
from app.module.calendar.file.EventFileProcessor import EventFileProcessor
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalendarPermissions import CalendarPermissions
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.enums.CalendarPermissionAction import CalendarPermissionAction
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.model.CalEventReminder import CalEventReminder
from app.module.calendar.model.CalSyncResult import CalSyncResult
from app.module.calendar.model.CalSyncStatus import CalSyncStatus
from app.module.calendar.model.enums.ReminderMethod import ReminderMethod
from app.module.calendar.model.enums.CalendarSyncStatus import CalendarSyncStatus
from app.module.calendar.reminder.ReminderEngine import ReminderEngine
from app.module.calendar.repository.RepositoryCalendar import RepositoryCalendar
from app.module.calendar.repository.RepositoryEvent import RepositoryEvent
from app.module.calendar.repository.RepositoryReminder import RepositoryReminder
from app.module.calendar.sync.SyncEngine import SyncEngine
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.rrule.RecurrenceScopeProcessor import EventAction, RecurrenceScopeProcessor, ScopeResult
from app.module.calendar.jobs.JobRequestExportIcs import JobRequestExportIcs
from app.module.calendar.jobs.JobRequestImportIcs import JobRequestImportIcs
from app.module.calendar.jobs.JobRequestSyncExternalManual import JobRequestSyncExternalManual
from app.module.calendar.source.CalendarSources import CalendarSources
from app.manager.storage.StorageSource import StorageSource
from app.module.common_module import get_sogo6_database
from app.utils import errors as err
from app.utils.exceptions import BugException, RequestException
from app.utils.logger.logger import logger_calendar
from app.utils.maths.sogo_hash import generate_uuid, get_unique_token
from app.utils.module.importManager import import_and_instantiate_manager
from app.auth.User import User

if TYPE_CHECKING:
    from app.config.settings.DomainSettings import CalendarContactSettingsObj
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.manager.agent.ClientAgent import ClientAgent
    from app.manager.cache.ClientRedis import ClientRedis
    from app.manager.db.ClientSQL import ClientSQL
    from app.manager.storage.ClientStorage import ClientStorage
    from app.module.calendar.model.CalAttendee import CalAttendee
    from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
    from app.module.calendar.model.CalEventFile import CalEventFile

    from app.module.calendar.model.CalFreeBusyPeriod import CalFreeBusyPeriod
    from app.module.calendar.source.CalendarSource import CalendarSource


#: Calendar fields a sharee sets for themself only (folders.CALENDAR.SUBS.{key}), never on the calendar row.
PERSONAL_CALENDAR_FIELDS: tuple[str, ...] = ("name", "color")


# Apologize for the looong class content. This needs rework !
#TODO : Shorten ModuleCalendar class
# pylint: disable=too-many-lines
class ModuleCalendar:  # pylint: disable=too-many-public-methods,too-many-instance-attributes
    """Module for calendar and event operations."""

    def __init__(
        self, process_settings: ProcessSetting,
        cache: ClientRedis | None = None, agent: ClientAgent | None = None,
    ) -> None:
        self._db: ClientSQL = get_sogo6_database(process_settings)
        self._db.connect()
        self._cache: ClientRedis | None = cache
        self._agent: ClientAgent | None = agent
        self._acl: CalendarAclEngine = CalendarAclEngine(share=ShareCalendar(self._db))
        self._sources: CalendarSources = CalendarSources(self._db, acl=self._acl)
        self._imip: ImipProcessor = ImipProcessor(self._sources, cache=cache)
        storage: ClientStorage = import_and_instantiate_manager(
            module_path="app.manager.storage",
            module_and_class_name=f"ClientStorage{process_settings.SOGO_P_STORAGE_TYPE.capitalize()}",
            module_args={"process_setting": process_settings, "source": StorageSource.CALENDAR, "db": self._db},
        )
        self._files: EventFileProcessor = EventFileProcessor(storage, sources=self._sources, acl=self._acl)
        self._imip_builder: ImipBuilder = ImipBuilder(storage, sources=self._sources)

    def __del__(self) -> None:
        if hasattr(self, "_db"):
            self._db.close()

    def create_personal_calendar(self, user_uid: str, name: str = DEFAULT_CALENDAR_NAME, tz: str = "UTC") -> CalCalendar:
        """Create and persist the default personal calendar for a user.

        If the user already owns a default calendar, returns it without creating a new one.
        Default calendars shared with the user by others are ignored.
        The caller (auth onboarding) passes the user's preferred timezone (``tz``) so
        floating-time events imported later are anchored to the user's locale rather than UTC.
        """
        existing: CalendarSource | None = self._sources.get_default(user_uid)
        if existing is not None:
            return existing.calendar
        cal: CalCalendar = CalCalendar(
            user_uid=user_uid, name=name, timezone=tz,
            is_default=True, source_type=CalendarSourceType.LOCAL,
        )
        cal.key = generate_uuid()
        cal.ctag = 0
        source = self._sources.get(cal)
        return source.save_calendar(cal)

    #
    # Calendars
    #
    @staticmethod
    def _subscribed_shared_keys(user: User) -> list[str]:
        """Return the keys of the shared calendars the user subscribed to (folders.CALENDAR.SUBS).

        Presence in SUBS is the subscription; the boolean value is only the display toggle, so a
        hidden subscription is still returned.
        """
        subs: object = user.folders.get("CALENDAR", {}).get("SUBS", {})
        return list(subs) if isinstance(subs, dict) else []

    @staticmethod
    def _subscription_settings(user: User, key: str | None) -> dict:
        """Return the user's own settings for a subscribed shared calendar (folders.CALENDAR.SUBS.{key}).

        Only the PERSONAL_CALENDAR_FIELDS holding a value are returned; empty when the calendar is not
        subscribed, or its entry is a bare display toggle (legacy format).
        """
        subs: object = user.folders.get("CALENDAR", {}).get("SUBS", {})
        entry: object = subs.get(key) if isinstance(subs, dict) else None
        if not isinstance(entry, dict):
            return {}
        return {field: entry[field] for field in PERSONAL_CALENDAR_FIELDS if entry.get(field)}

    @staticmethod
    def with_personal_settings(user: User, calendar: CalCalendar) -> CalCalendar:
        """Return the calendar as user sees it: their own name and color for a shared calendar, if any.

        The owner always sees the stored values. A shared calendar is returned as a copy (the given
        one is left untouched) without its public link token: the public feed exposes every event,
        private ones included, so only the owner may know it. The copy is meant for display only and
        must never be persisted (that would change the calendar for its owner and every subscriber).
        """
        if calendar.user_uid == user.uid:
            return calendar
        personal: dict = ModuleCalendar._subscription_settings(user, calendar.key)
        return replace(calendar, **personal, share_token=None)

    @staticmethod
    def split_personal_update(user: User, calendar: CalCalendar, update: dict) -> tuple[dict, dict]:
        """Split a calendar update into what is written on the calendar and the user's own settings for it.

        The owner's update is returned as is, with no personal settings. On a calendar shared with
        user, the calendar row belongs to its owner: the PERSONAL_CALENDAR_FIELDS (name, color) become
        the user's own settings (stored in folders.CALENDAR.SUBS by the user profile module) and every
        other field is dropped, so a client sending its whole edit form still renames or recolors a
        shared calendar for its user only, without touching the owner's calendar.

        :return: the update for the calendar row (always empty for a sharee), and the personal settings.
        """
        if calendar.user_uid == user.uid:
            return update, {}
        personal: dict = {field: update[field] for field in PERSONAL_CALENDAR_FIELDS if field in update}
        return {}, personal

    def get_all_calendars(self, user: User) -> list[CalCalendar]:
        """Return the owned calendars plus the shared ones the user subscribed to (folders.CALENDAR.SUBS).

        Each calendar is populated with the user's permissions; a subscribed one without VIEW is
        dropped, so stale subscriptions vanish without error. Shared calendars not subscribed to are
        only returned by get_shared_calendars. A shared calendar carries the user's own name and color for it.
        """
        sources: list[CalendarSource] = self._sources.get_listed(user.uid, self._subscribed_shared_keys(user))
        calendars: list[CalCalendar] = self._with_visible_permissions(user, [source.calendar for source in sources])
        return [self.with_personal_settings(user, cal) for cal in calendars]

    def get_all_owned_calendars(self, user: User) -> list[CalCalendar]:
        """Same as get_all_calendars for the calendars owned by the user only, without reading the shared ones."""
        calendars: list[CalCalendar] = [source.calendar for source in self._sources.get_all_owned(user.uid)]
        self._acl.populate_permissions(user, calendars)
        return calendars

    def get_shared_calendars(self, user: User) -> list[CalCalendar]:
        """Return every calendar shared with the user (direct or "anyone" share) that they can see.

        Each calendar carries the user's permissions and ``subscribed``: whether it is in the user's
        subscriptions (folders.CALENDAR.SUBS).
        """
        subscribed: set[str] = set(self._subscribed_shared_keys(user))
        calendars: list[CalCalendar] = self._with_visible_permissions(user, self._sources.get_shared_calendars(user.uid))
        for cal in calendars:
            cal.subscribed = cal.key in subscribed
            # The public link token is the owner's only (see with_personal_settings).
            cal.share_token = None
        return calendars

    def _with_visible_permissions(self, user: User, calendars: list[CalCalendar]) -> list[CalCalendar]:
        """Populate each calendar's permissions for user, dropping the shared ones granting no VIEW."""
        visible: list[CalCalendar] = []
        for cal in calendars:
            cal.permissions = self._acl.get_permissions(cal, CalendarUser(user=user, owner=User(uid=cal.user_uid)))
            if cal.user_uid == user.uid or self._acl.can_view(cal.permissions):
                visible.append(cal)
        return visible

    def require_subscribable(self, user: User, key: str) -> CalCalendar:
        """Return the shared calendar the user may subscribe to (VIEW required), or raise.

        The calendar is returned with ``subscribed=True``: the state once the caller has written the
        subscription (folders.CALENDAR.SUBS belongs to the user profile module, not to this one).
        A calendar the user cannot see is reported like an unknown key (ERROR_CALENDAR_NOT_FOUND),
        so the endpoint does not reveal which keys exist. Raises ERROR_CALENDAR_CANNOT_SUBSCRIBE_OWN
        when the user owns it.
        """
        calendar: CalCalendar = self.get_calendar(user, key).calendar
        if calendar.user_uid == user.uid:
            raise RequestException(error=err.ERROR_CALENDAR_CANNOT_SUBSCRIBE_OWN)
        if calendar.permissions is None or not self._acl.can_view(calendar.permissions):
            raise RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
        calendar.subscribed = True
        return calendar

    def get_calendar(self, user: User, key: str) -> CalendarSource:
        """Return the source for a calendar, or raise NOT_FOUND. Populates permissions.

        calendar_user.owner is the calendar's actual owner (not necessarily ``user``): a shared
        calendar keeps its own owner uid so CalendarAclEngine can tell an owner access from a
        shared one and resolve the acting user's real permissions.
        """
        source: CalendarSource | None = self._sources.get_by_key(user.uid, key)
        if source is None:
            raise RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
        calendar_user: CalendarUser = CalendarUser(user=user, owner=User(uid=source.calendar.user_uid))
        source.calendar.permissions = self._acl.get_permissions(source.calendar, calendar_user)
        return source

    def get_displayed_calendar(self, user: User, key: str) -> CalCalendar:
        """Return a calendar as the user sees it: permissions populated, and the user's own name and color when shared.

        A shared calendar the user cannot see (no VIEW on any class) is reported as not found, as
        listings drop it. For display only: the returned calendar must never be persisted (see
        with_personal_settings).
        """
        return self.with_personal_settings(user, self._require_visible_calendar(user, key).calendar)

    def _require_visible_calendar(self, user: User, key: str) -> CalendarSource:
        """Return the calendar source when user owns it or may VIEW it, else raise ERROR_CALENDAR_NOT_FOUND.

        get_calendar also resolves a calendar shared with no VIEW right (e.g. create-only): such a
        calendar is reported like an unknown key, so the endpoint does not reveal which keys exist.
        """
        source: CalendarSource = self.get_calendar(user, key)
        calendar: CalCalendar = source.calendar
        if calendar.user_uid != user.uid and (calendar.permissions is None or not self._acl.can_view(calendar.permissions)):
            raise RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
        return source

    def get_event_calendar(self, user: User, event_key: str) -> CalCalendar:
        """Return the calendar that holds the given event or task, or raise NOT_FOUND.

        Lets a caller learn which calendar (and therefore which owner) an event belongs to from its
        opaque key alone, without loading the full event for any other purpose.
        """
        source, _ = self._sources.require_event(user.uid, event_key)
        return source.calendar

    def create_calendar(self, user: User, cal: CalCalendar) -> CalCalendar:
        """Persist a new calendar. Generates key and ctag."""
        cal.user_uid = user.uid
        cal.key = generate_uuid()
        cal.ctag = 0
        source: CalendarSource = self._sources.get(cal)
        return source.save_calendar(cal)

    def update_calendar(self, user: User, key: str, calendar: CalCalendar) -> CalCalendar:
        """Persist an updated calendar, for a user who edits it: its owner (CalendarPermissions.can_edit_calendar). The
        source lookup also enforces existence.

        :raises RequestException: ERROR_CALENDAR_ACCESS_DENIED for a calendar shared with the user
        """
        source: CalendarSource = self.get_calendar(user, key)
        self._acl.check_permission(source.calendar.permissions, CalendarPermissionAction.EDIT_CALENDAR)
        source.update_calendar(calendar)
        return calendar

    def delete_calendar(self, user: User, key: str) -> list[str]:
        """Delete a calendar and all its events (owner-only).

        A sharee, even holding can_erase_objects, may delete the calendar's events but never the
        calendar itself. Also cleans up any sogo6_acl rows granting other users access to this calendar.

        :return: the list of uids that had a share on this calendar (so the interface layer can
            clean up their folders.CALENDAR.SUBS entry too).
        :raises RequestException: ERROR_CALENDAR_ACCESS_DENIED for a user the calendar is merely shared with
        """
        source: CalendarSource = self._require_owned_calendar(user, key)
        source.delete_calendar()
        return self._acl.remove_all_shares(source.calendar)

    #
    # Calendar sharing
    #
    def _require_owned_calendar(self, user: User, key: str) -> CalendarSource:
        """Return the calendar source, raising ACCESS_DENIED if user is not its owner.

        Sharing management (list / grant / patch / put) and deleting the calendar are owner-only operations:
        get_calendar also resolves calendars merely shared with user, so the ownership is checked here
        (CalendarAclEngine.check_owner) to prevent a sharee from managing the resource's ACL or deleting it.
        """
        source: CalendarSource = self.get_calendar(user, key)
        self._acl.check_owner(user, source.calendar)
        return source

    def get_calendar_share(self, user: User, key: str) -> list[AclEntry]:
        """Return all ACL entries (one per user) granted on the calendar identified by key.

        The caller must be the owner of the calendar.
        """
        return self._acl.get_shares(self._require_owned_calendar(user, key).calendar)

    def grant_calendar_share(self, user: User, key: str, target_uids: list[str]) -> list[AclEntry]:
        """Grant full modify permissions on the calendar to one or several users.

        :param user: the acting user, must own the calendar.
        :param key: opaque key of the calendar to share.
        :param target_uids: uids to grant full modify permissions to.
        :raises RequestException: ERROR_CALENDAR_NOT_FOUND if the calendar does not exist;
            ERROR_CALENDAR_ACCESS_DENIED if user does not own it;
            ERROR_SHARE_CANNOT_SHARE_WITH_SELF if a target uid is the owner itself.
        """
        return self._acl.grant_full_shares(self._require_owned_calendar(user, key).calendar, target_uids)

    def patch_calendar_share(self, user: User, key: str, users: list[dict]) -> list[AclEntry]:
        """Grant or update rights for one or several users, leaving other existing shares untouched.

        :param user: the acting user, must own the calendar.
        :param key: opaque key of the calendar to share.
        :param users: list of ``{"uid": ..., "rights": {...}}`` entries to upsert.
        :raises RequestException: ERROR_CALENDAR_NOT_FOUND if the calendar does not exist;
            ERROR_CALENDAR_ACCESS_DENIED if user does not own it;
            ERROR_SHARE_CANNOT_SHARE_WITH_SELF if a target uid is the owner itself.
        """
        return self._acl.upsert_shares(self._require_owned_calendar(user, key).calendar, users)

    def put_calendar_share(self, user: User, key: str, users: list[dict]) -> list[AclEntry]:
        """Replace all existing shares on the calendar with exactly the given users' rights.

        Any user currently shared with but absent from ``users`` is revoked.

        :param user: the acting user, must own the calendar.
        :param key: opaque key of the calendar to share.
        :param users: list of ``{"uid": ..., "rights": {...}}`` entries; becomes the full set of shares.
        :raises RequestException: ERROR_CALENDAR_NOT_FOUND if the calendar does not exist;
            ERROR_CALENDAR_ACCESS_DENIED if user does not own it;
            ERROR_SHARE_CANNOT_SHARE_WITH_SELF if a target uid is the owner itself.
        """
        return self._acl.replace_shares(self._require_owned_calendar(user, key).calendar, users)

    #
    # Events - CRUD
    #
    def create_event(self, calendar_user: CalendarUser, calendar_key: str, event: CalEvent, organizer: CalOrganizer) -> CalEvent:
        """Persist a new event in the calendar and propagate it to local attendees when the owner or the acting user
        organizes it. The UID of another event or task of the calendar is refused, but for an occurrence of its series
        not detached yet."""
        # get_calendar must resolve as the acting user, not the owner: passing the owner would make
        # get_calendar see "owner accessing their own calendar" and grant full owner permissions,
        # bypassing the acting user's actual ACL rights (see update_event/delete_event, which
        # resolve permissions from the full calendar_user and don't have this issue).
        source: CalendarSource = self.get_calendar(calendar_user.user, calendar_key)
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
        return self._readable_or_raise(permissions, event, err.ERROR_CALENDAR_EVENT_NOT_FOUND)

    def _readable_or_raise(self, permissions: CalendarPermissions, item: CalEvent, not_found: err.E) -> CalEvent:
        """Return an event or task as the acting user may see it (sanitize_events), or raise not_found.

        An item the user may not see at all is reported like an unknown key, as listings drop it,
        so the endpoint does not reveal which keys exist. Also guards deletion: a user cannot delete
        what they cannot see, whatever erase right the share grants.
        """
        visible: list[CalEvent] = self._acl.sanitize_events([item], permissions)
        if not visible:
            raise RequestException(error=not_found)
        return visible[0]

    def _check_modify(self, permissions: CalendarPermissions, original: CalEvent, update: CalEvent,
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

    def update_event(  # pylint: disable=too-many-locals
        self, calendar_user: CalendarUser, event_key: str, event_update: CalEvent, organizer: CalOrganizer,
        keep_attendee_changes: bool = False,
    ) -> CalEvent:
        """Update an event, handling recurrence scope and attendee propagation. An update changing nothing but the
        SEQUENCE writes nothing (see RecurrenceScopeProcessor.process). An attendee changes only their personal
        fields and their answer, with the start they propose (iTIP COUNTER), applied with set_attendance_status, as the
        occurrences they decline by excluding them from the series (RFC 6638 section 3.2.2.3): the last one declined
        is returned. With keep_attendee_changes, for a client that keeps the changes of the attendee in its copy, as
        Outlook does, the copy takes the content they change instead of refusing it, without the organizer being told
        (see RecurrenceScopeProcessor.process_attendee_edit)."""
        source, event = self._sources.require_event(calendar_user.owner.uid, event_key)
        perms: CalendarPermissions = self._acl.get_permissions(source.calendar, calendar_user)
        self._check_modify(perms, event, event_update, calendar_user)

        # Organizer-controlled content is editable only by the organizer - either the calendar owner
        # (delegated edit on the owner's own events) or the acting user (MODIFY_IF_ORG on a shared
        # calendar). An attendee on a received invitation cannot touch those (RFC 6638 §3.2.2.1; iTIP
        # RFC 5546) but still owns their personal fields (their VALARM/reminders, conference data, TRANSP)
        # on their own copy, applied here without any propagation.
        is_organizer: bool = not event.organizer or calendar_user.organizes(event)
        if not is_organizer:
            # An attendee edits only their personal fields, on the row they target (master or an
            # existing detached occurrence), and their answer. Organizer-content changes are rejected, or kept
            # on the copy for a client that keeps them; scope handling lives in the processor, not here.
            mail: str = calendar_user.owner.mail
            # The files its client sends back, the ones of its copy, are not a change of the organizer's content
            if EventFileProcessor.involves(event_update):
                self._files.take_received(event_update, calendar_user=calendar_user, keep=False)
            edited: CalEvent = RecurrenceScopeProcessor.process_attendee_edit(
                source=source, original=event, event_update=event_update, attendee_email=mail,
                keep_changes=keep_attendee_changes,
            )
            answer: AttendeeStatus | None = event_update.attendance_status_for(mail)
            if answer is not None and (
                answer != edited.attendance_status_for(mail)
                or event_update.proposed_start_for(mail) != edited.proposed_start_for(mail)
            ):
                # An answer never records a SEQUENCE above the event's: the next answers would be refused as older
                edited = self.set_attendance_status(
                    calendar_user=calendar_user,
                    event_key=event_key,
                    status=answer,
                    sequence=min(event_update.sequence, event.sequence),
                    recurrence_id=event_update.recurrence_id if event.recurrence_id is None else None,
                    proposed_date_start=event_update.proposed_start_for(mail),
                )
            for slot in RecurrenceScopeProcessor.declined_occurrences(original=event, event_update=event_update):
                edited = self.set_attendance_status(
                    calendar_user=calendar_user,
                    event_key=event_key,
                    status=AttendeeStatus.DECLINED,
                    sequence=min(event_update.sequence, event.sequence),
                    recurrence_id=slot,
                )
            return edited

        # The content of an invitation is its organizer's: checked against the limits of this server when it writes
        # it, not when an attendee answers an invitation received by mail (RecurrenceScopeProcessor checks the changes
        # a client keeps in the copy of its attendee)
        event_update.validate()
        try:
            scope_result: ScopeResult = (
                self._files.process_update(
                    source=source, original=event, event_update=event_update, calendar_user=calendar_user
                )
                if EventFileProcessor.involves(event) or EventFileProcessor.involves(event_update)
                else RecurrenceScopeProcessor.process(source=source, original=event, event_update=event_update)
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

    def delete_event(self, calendar_user: CalendarUser, event_key: str) -> CalEvent | None:
        """Soft-delete an event by key and propagate the deletion to attendees.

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
        self._readable_or_raise(permissions, event, err.ERROR_CALENDAR_EVENT_NOT_FOUND)
        self._acl.check_permission(permissions, CalendarPermissionAction.DELETE, event=event)
        try:
            cancels: bool = calendar_user.owner_organizes(event) and self._sources.reaches_copies(calendar_user, event)
            # Read before they are deleted with their series
            occurrences: list[CalEvent] = (
                source.get_all_occurrences_by_uid(event.require_uid)
                if cancels and event.recurrence_id is None
                else []
            )
            scope_result: ScopeResult = RecurrenceScopeProcessor.process_delete(source=source, event=event)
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

    def _sanitize_listing(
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
                None if calendar_key else self._subscribed_shared_keys(calendar_user.user)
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
            return self._sanitize_listing(calendar_user, events, calendar_key, search)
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
        if expand and (start is None or end is None or end - start > timedelta(days=MAX_EVENT_FETCH_DAYS)):
            raise RequestException(error=err.ERROR_CALENDAR_DATE_RANGE_TOO_LARGE)
        source: CalendarSource | None = self._sources.get_by_key(calendar_user.owner.uid, calendar_key)
        if source is None:
            raise RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
        try:
            events: list[CalEvent] = source.get_all_events_overlapping(start, end, expand, object_names)
            return self._sanitize_listing(calendar_user, events, calendar_key, search=None)
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Unexpected error fetching events (calendar=%s)", calendar_key)
            raise RequestException(error=err.ERROR_UNKOWN) from exc

    #
    # Attendance
    #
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
                applied: CalEvent | None = AttendanceProcessor.apply_response(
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

    def answer_proposal(  # pylint: disable=too-many-locals
        self, calendar_user: CalendarUser, event_key: str, attendee_email: str, accept: bool,
        recurrence_id: datetime | None = None,
    ) -> CalEvent:
        """Answer the start an attendee proposes for an event the owner organizes (iTIP COUNTER, RFC 5546 section
        3.2.7). Accepted, the event moves to it, its duration kept, the occurrences a series excludes and its end moved
        with it, as an update moving it does: a new revision, the answers to confirm again and the proposals dropped.
        Declined (iTIP DECLINECOUNTER, section 3.2.8), the proposal is removed, the answer of the attendee kept, the
        decline dated as its last answer (see AttendanceProcessor.drop_proposal). With recurrence_id, the proposal is
        the one of that detached occurrence: an occurrence not detached holds none.

        :param accept: True to move the event to the start proposed, False to decline it.
        :return: The event or occurrence moved or answered.
        :raises RequestException: ERROR_CALENDAR_EVENT_NOT_FOUND for a task, which holds no time proposed;
            ERROR_CALENDAR_NOT_ORGANIZER when the owner does not organize the event;
            ERROR_CALENDAR_NOT_ATTENDEE when attendee_email is not invited; ERROR_CALENDAR_NO_PROPOSAL when it proposes
            nothing, or, accepted, the start of the event already; ERROR_CALENDAR_JSON_PARSE_FAILED when the event would
            end after 9999; the errors of update_event.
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
        proposing: CalAttendee | None = target.attendee_for(attendee_email)
        if proposing is None:
            raise RequestException(error=err.ERROR_CALENDAR_NOT_ATTENDEE)
        if proposing.proposed_date_start is None:
            raise RequestException(error=err.ERROR_CALENDAR_NO_PROPOSAL)
        if not accept:
            try:
                # Never before the last answer of the attendee, which its clock may date ahead of the server's
                now: datetime = datetime.now(timezone.utc)
                declined_at: datetime = max(now, proposing.reply_dtstamp) if proposing.reply_dtstamp else now
                declined: CalEvent | None = AttendanceProcessor.drop_proposal(
                    source=source, event=target, attendee_email=attendee_email, declined_at=declined_at
                )
            except RequestException:
                raise
            except Exception as exc:
                logger_calendar.exception("Unexpected error declining the time proposed for event %s", event_key)
                raise RequestException(error=err.ERROR_CALENDAR_ATTENDANCE_UPDATE_FAILED) from exc
            if declined is None:
                raise RequestException(error=err.ERROR_CALENDAR_NO_PROPOSAL)
            return declined
        # The start of the event already: nothing to move, no invitation to send again
        if proposing.proposed_date_start == target.date_start:
            raise RequestException(error=err.ERROR_CALENDAR_NO_PROPOSAL)
        shift: timedelta = proposing.proposed_date_start - target.require_date_start
        rule: CalRecurrenceRule | None = target.recurrence_rule
        try:
            # The occurrences a series excludes and its last one move with it: none comes back, none is lost
            moved: CalEvent = replace(
                target,
                attendees=[replace(attendee) for attendee in target.attendees],
                date_start=proposing.proposed_date_start,
                date_end=target.date_end + shift if target.date_end is not None else None,
                recurrence_exceptions=[exdate + shift for exdate in target.recurrence_exceptions],
                recurrence_rule=replace(rule, until=rule.until + shift) if rule and rule.until else rule,
            )
        except OverflowError as exc:
            raise RequestException(error=err.ERROR_CALENDAR_JSON_PARSE_FAILED) from exc
        return self.update_event(
            calendar_user=calendar_user,
            event_key=target.require_key,
            event_update=moved,
            organizer=target.organizer or CalOrganizer(email=calendar_user.owner.mail),
        )

    #
    # Event files - thin wrappers delegating to EventFileProcessor
    #
    def create_event_file(
        self, calendar_user: CalendarUser, event_key: str, data: bytes, filename: str, mime_type: str
    ) -> tuple[CalEvent, CalEventFile]:
        """Store a file and add it to the series of an event, written by its organizer (see EventFileProcessor)."""
        return self._files.create_file(
            calendar_user=calendar_user, event_key=event_key, data=data, filename=filename, mime_type=mime_type
        )

    def update_event_file(
        self, calendar_user: CalendarUser, event_key: str, file_key: str, data: bytes, filename: str, mime_type: str
    ) -> tuple[CalEvent, CalEventFile]:
        """Replace a file of an event by a new one, under a new key (see EventFileProcessor)."""
        return self._files.update_file(
            calendar_user=calendar_user,
            event_key=event_key,
            file_key=file_key,
            data=data,
            filename=filename,
            mime_type=mime_type,
        )

    def delete_event_file(self, calendar_user: CalendarUser, event_key: str, file_key: str) -> CalEvent:
        """Remove a file from the series of an event, then from the storage (see EventFileProcessor)."""
        return self._files.delete_file(calendar_user=calendar_user, event_key=event_key, file_key=file_key)

    def get_event_file(self, calendar_user: CalendarUser, event_key: str, file_key: str) -> tuple[CalEventFile, bytes]:
        """Return a file of an event the user sees, with its bytes: an event shown masked has none (see get_event)."""
        return self._files.get_file(event=self.get_event(calendar_user, event_key), file_key=file_key)

    #
    # iMIP - thin wrappers delegating to ImipProcessor
    #
    def get_imip_builder(self) -> ImipBuilder:
        """Return the builder of the iMIP messages of the imip package, on the calendars and the storage of the
        module."""
        return self._imip_builder

    def process_imip(self, calendar_user: CalendarUser, ical_bytes: bytes, from_email: str) -> CalEvent | None:
        """Process an incoming iMIP message, dispatching on its iTIP method.

        Reads METHOD from the iCalendar payload and routes to the matching handler: REQUEST adds or
        updates the event, REPLY records an attendee's response, COUNTER the response with the time it
        proposes, DECLINECOUNTER removes the time the owner proposed, CANCEL removes the event. Returns
        the affected event, None for CANCEL or when the payload is not a recognized iMIP message (so the
        caller can safely hand any opened mail's calendar part here).
        """
        method: ImipMethod | None = ImipParser.detect_method(ical_bytes)
        if method == ImipMethod.REQUEST:
            return self.process_imip_request(calendar_user, ical_bytes, from_email)
        if method == ImipMethod.REPLY:
            return self.process_imip_reply(calendar_user, ical_bytes, from_email)
        if method == ImipMethod.CANCEL:
            self.process_imip_cancel(calendar_user, ical_bytes, from_email)
        if method == ImipMethod.COUNTER:
            return self._imip.process_proposal(calendar_user.owner, ical_bytes, from_email)
        if method == ImipMethod.DECLINECOUNTER:
            return self._imip.process_proposal_decline(calendar_user.owner, ical_bytes, from_email)
        return None

    def process_imip_reply(self, calendar_user: CalendarUser, ical_bytes: bytes, from_email: str) -> CalEvent | None:
        """Process an incoming iMIP REPLY. Delegates to ImipProcessor (acts on the calendar owner)."""
        return self._imip.process_reply(calendar_user.owner, ical_bytes, from_email)

    def process_imip_request(self, calendar_user: CalendarUser, ical_bytes: bytes, from_email: str) -> CalEvent | None:
        """Process an incoming iMIP REQUEST. Delegates to ImipProcessor (acts on the calendar owner), None when the
        owner organizes the event."""
        #TODO : If no calendar provided, use default one
        return self._imip.process_request(calendar_user.owner, ical_bytes, from_email)

    def process_imip_cancel(self, calendar_user: CalendarUser, ical_bytes: bytes, from_email: str) -> None:
        """Process an incoming iMIP CANCEL. Delegates to ImipProcessor (acts on the calendar owner)."""
        self._imip.process_cancel(calendar_user.owner, ical_bytes, from_email)

    #
    # Tasks
    #
    def create_task(self, calendar_user: CalendarUser, calendar_key: str, task: CalEvent) -> CalEvent:
        """Persist a new VTODO in the calendar and return it. The UID of another event or task of the calendar is
        refused."""
        # See create_event: resolve as the acting user, not the owner, or the ACL check is bypassed.
        source: CalendarSource = self.get_calendar(calendar_user.user, calendar_key)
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
        return self._readable_or_raise(permissions, task, err.ERROR_CALENDAR_TASK_NOT_FOUND)

    def update_task(self, calendar_user: CalendarUser, task_key: str, task_update: CalEvent) -> CalEvent:
        """Persist an already-merged VTODO update."""
        source, task = self._sources.require_event(calendar_user.owner.uid, task_key)
        if task.component_type != ComponentType.TASK:
            raise RequestException(error=err.ERROR_CALENDAR_TASK_NOT_FOUND)
        self._check_modify(self._acl.get_permissions(source.calendar, calendar_user), task, task_update, calendar_user)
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
        self._readable_or_raise(permissions, task, err.ERROR_CALENDAR_TASK_NOT_FOUND)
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
                None if calendar_key else self._subscribed_shared_keys(calendar_user.user)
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
            return self._sanitize_listing(calendar_user, tasks, calendar_key, search)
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
        if expand and (start is None or end is None or end - start > timedelta(days=MAX_TASK_FETCH_DAYS)):
            raise RequestException(error=err.ERROR_CALENDAR_DATE_RANGE_TOO_LARGE)
        source: CalendarSource | None = self._sources.get_by_key(calendar_user.owner.uid, calendar_key)
        if source is None:
            raise RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
        try:
            tasks: list[CalEvent] = source.get_all_tasks_overlapping(start, end, expand, object_names)
            return self._sanitize_listing(calendar_user, tasks, calendar_key, search=None)
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Unexpected error fetching tasks (calendar=%s)", calendar_key)
            raise RequestException(error=err.ERROR_UNKOWN) from exc

    #
    # Reminders
    #
    def get_reminders(
        self,
        calendar_user: CalendarUser | None,
        method: ReminderMethod | None = None,
        lookahead_minutes: int = 0,
    ) -> list[CalEventReminder]:
        """Return currently active reminders.

        A reminder is active from trigger_at (= date_start - minutes_before) until event.date_end +
        lookahead_minutes. For recurring events, occurrences are expanded and each is checked
        independently. When ``calendar_user`` is None this sweeps every user's reminders (system mode,
        used by the periodic email-reminder job); each event is then loaded under its own owner.

        :param calendar_user: The acting user/owner, or None for the cross-user system sweep.
        :param method: Optional method filter (popup / email).
        :param lookahead_minutes: Extra minutes after event end before the reminder expires (default 0).
        """
        now: datetime = datetime.now(timezone.utc)
        repo_reminder: RepositoryReminder = RepositoryReminder(self._db)

        past_bound: datetime = now - timedelta(days=MAX_EVENT_FETCH_DAYS)
        owner_uid: str | None = calendar_user.owner.uid if calendar_user is not None else None
        reminders: list[CalEventReminder] = repo_reminder.find_pending(
            start=past_bound, end=now, user_uid=owner_uid, method=method,
        )

        # Batch-load full CalEvent objects to enrich reminders with title/location/timezone and to
        # provide RRULE expansion. In system mode each event is resolved under its own calendar owner.
        events_by_key: dict[str, CalEvent] = {}
        for reminder in reminders:
            if reminder.event_key in events_by_key:
                continue
            target: CalendarUser | None = calendar_user or CalendarUser.for_owner_uid(reminder.user_uid)
            if target is None:
                continue
            try:
                _, found_event = self._sources.require_event(target.owner.uid, reminder.event_key)
                events_by_key[reminder.event_key] = found_event
            except RequestException:
                continue

        return ReminderEngine().compute_active(
            reminders=reminders,
            events_by_key=events_by_key,
            now=now,
            lookahead_minutes=lookahead_minutes,
        )

    #
    # Import / Export
    #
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
        source: CalendarSource = self.get_calendar(user, key)
        self._acl.check_permission(source.calendar.permissions, CalendarPermissionAction.VIEW)
        # A sharee exports what they may see: each event per its visibility class, as in listings.
        return self._serialize_calendar_to_ics(source, date_start, date_end, permissions=source.calendar.permissions)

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
        source: CalendarSource = self.get_calendar(user, key)
        self._acl.check_permission(source.calendar.permissions, CalendarPermissionAction.VIEW)
        request: JobRequestExportIcs = JobRequestExportIcs(
            calendar_key=key,
            date_start=date_start.isoformat() if date_start else None,
            date_end=date_end.isoformat() if date_end else None,
        )
        return self._agent.enqueue(request, user_uid=user.uid)

    def _serialize_calendar_to_ics(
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
        source: CalendarSource = self.get_calendar(user, key)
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
        source: CalendarSource = self.get_calendar(user, key)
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
                self._check_modify(permissions, stored, incoming, calendar_user)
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

    #
    # Public subscription
    #
    def enable_subscription(self, user: User, key: str, domain_settings: CalendarContactSettingsObj) -> str:
        """Activate the public .ics subscription for a calendar and return its token.

        Generates a fresh capability token (replacing any existing one) and persists it.
        Refused when the user's domain disables the public link feature
        (``SOGO_D_CALENDAR_PUBLIC_LINK_ENABLED``); disabling an existing subscription stays
        allowed regardless of the setting.

        :param user: The acting user (calendar owner).
        :param key: Opaque key of the calendar.
        :param domain_settings: Typed domain settings of the acting user.
        :raises RequestException: ERROR_CALENDAR_PUBLIC_LINK_DISABLED when the domain setting
            is off; ERROR_CALENDAR_NOT_FOUND / ERROR_CALENDAR_ACCESS_DENIED from the lookup.
        """
        if not domain_settings.SOGO_D_CALENDAR_PUBLIC_LINK_ENABLED:
            raise RequestException(error=err.ERROR_CALENDAR_PUBLIC_LINK_DISABLED)
        # Owner-only: the public feed exposes the whole calendar to anyone holding the link, which
        # no share right (even modify) entitles a sharee to decide.
        source: CalendarSource = self._require_owned_calendar(user, key)
        # 64 alphanumeric chars (~381 bits): uniqueness is enforced by the UNIQUE constraint on
        # the share_token column, so no pre-check select is needed for a value this large.
        token: str = get_unique_token(SHARE_TOKEN_LENGTH)
        source.calendar.share_token = token
        source.update_calendar(source.calendar)
        return token

    def disable_subscription(self, user: User, key: str) -> None:
        """Revoke the public .ics subscription for a calendar (clears the token). Owner-only, like enabling it."""
        source: CalendarSource = self._require_owned_calendar(user, key)
        source.calendar.share_token = None
        source.update_calendar(source.calendar)

    def get_calendar_by_share_token(self, share_token: str) -> CalCalendar:
        """Return the calendar exposed by a public subscription token.

        No user scope: the token is the capability. Used by the anonymous fetch flow to learn
        the calendar owner before loading the owner's domain settings.

        :raises RequestException: ERROR_CALENDAR_NOT_FOUND when the token does not match an
            active subscription (so we never reveal whether a token ever existed).
        """
        source: CalendarSource | None = self._sources.get_by_share_token(share_token)
        if source is None:
            raise RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
        return source.calendar

    def export_by_share_token(self, share_token: str, domain_settings: CalendarContactSettingsObj) -> str:
        """Return the full VCALENDAR for the calendar exposed by a public subscription token.

        The calendar owner's domain must still allow public links: when
        ``SOGO_D_CALENDAR_PUBLIC_LINK_ENABLED`` is off, the URL goes dead (the token is kept,
        so re-enabling the setting revives existing URLs).

        :param share_token: The capability token from the public URL.
        :param domain_settings: Typed domain settings of the calendar OWNER's domain - the
            caller is anonymous, so the caller resolves the owner first (see
            ``get_calendar_by_share_token``) and loads that domain's settings.
        :raises RequestException: ERROR_CALENDAR_NOT_FOUND when the token does not match an
            active subscription, or when the owner's domain disables public links - the same
            error on purpose, so we never reveal whether a token ever existed.
        """
        source: CalendarSource | None = self._sources.get_by_share_token(share_token)
        if source is None:
            raise RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
        if not domain_settings.SOGO_D_CALENDAR_PUBLIC_LINK_ENABLED:
            raise RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
        return self._serialize_calendar_to_ics(source, refresh_interval=PUBLIC_SUBSCRIPTION_REFRESH)

    #
    # External calendar sync
    #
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
        source: CalendarSource = self._require_visible_calendar(user, key)
        if source.calendar.source_type != CalendarSourceType.ICS:
            raise RequestException(error=err.ERROR_CALENDAR_NOT_SUPPORTED)
        request: JobRequestSyncExternalManual = JobRequestSyncExternalManual(calendar_key=key)
        return self._agent.enqueue(request, user_uid=user.uid)

    def sync_external_calendar(self, user: User, key: str) -> CalSyncResult:
        """Run the sync of an external ICS calendar (worker-side counterpart of the manual enqueue)."""
        source: CalendarSource = self._require_visible_calendar(user, key)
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
        source: CalendarSource = self._require_visible_calendar(user, key)
        if source.calendar.source_type != CalendarSourceType.ICS:
            raise RequestException(error=err.ERROR_CALENDAR_NOT_SUPPORTED)
        config: dict = source.calendar.sync_config or {}
        return CalSyncStatus(
            sync_status=CalendarSyncStatus(config.get("sync_status", CalendarSyncStatus.UNDEFINED.value)),
            last_sync=config.get("last_sync"),
            sync_error=config.get("sync_error"),
        )

    #
    # Maintenance
    #
    # TODO: Implement in admin API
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
            keys: list[str] = [s.calendar.require_key for s in self._sources.get_all(user_uid)]
            total += sum(repo_event.purge_deleted(k) for k in keys)
            total += repo_reminder.purge_deleted()
        return total

    #
    # FreeBusy
    #
    def get_freebusy(
        self,
        target_uid: str,
        start: datetime,
        end: datetime,
        prefs: FreeBusyPrefs,
        calendar_key: str | None = None,
        addresses: frozenset[str] = frozenset(),
    ) -> list[CalFreeBusyPeriod]:
        """Return merged free/busy periods for target_uid in [start, end], of the calendar_key calendar only if given.

        addresses are the addresses of target_uid in lowercase, given by the caller: they find its events in the
        calendars shared with it and its answers to its invitations (see CalendarSources.get_freebusy_events and
        FreeBusyEngine.compute). Without them, only its own calendars count, its answers left out.

        prefs must be provided by the caller (loaded from user settings).

        IMPORTANT - timezone: the off-hours computation (when prefs.busy_off_hours is True)
        uses prefs.timezone, which must be the target user's IANA timezone (SOGO_U_TIMEZONE).
        This means that "working hours" (e.g. 09:00-17:00) are interpreted in that timezone,
        not in UTC or in the requester's timezone. The caller (interface layer) is responsible
        for loading SOGO_U_TIMEZONE and setting it on FreeBusyPrefs before calling this method.
        """
        if (end - start) > timedelta(days=MAX_FREEBUSY_DAYS):
            raise RequestException(error=err.ERROR_CALENDAR_FREEBUSY_DATE_RANGE_TOO_LARGE)
        try:
            events: list[CalEvent] = self._sources.get_freebusy_events(
                target_uid, start, end, calendar_key, addresses=addresses
            )
            return FreeBusyEngine().compute(events, start, end, prefs, addresses=addresses)
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Unexpected error computing freebusy for uid=%s", target_uid)
            raise RequestException(error=err.ERROR_UNKOWN) from exc
