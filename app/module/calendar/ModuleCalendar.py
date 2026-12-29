from __future__ import annotations  # pylint: disable=too-many-lines

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from app.module.calendar.CalendarConst import (
    ADMIN_EVENTS_MAX_DAYS, IMPORT_REMOVES_ATTENDEES, IMPORT_REWRITES_OWNERSHIP, MAX_EVENT_FETCH_DAYS, MAX_FREEBUSY_DAYS,
    MAX_IMPORT_ICS_BYTES, MAX_TASK_FETCH_DAYS, PUBLIC_SUBSCRIPTION_REFRESH, SHARE_TOKEN_LENGTH,
    DEFAULT_CALENDAR_NAME, RESOURCE_LOCK_KEY_PREFIX, RESOURCE_LOCK_TTL_SECONDS, RESOURCE_LOCK_WAIT_SECONDS
)
from app.module.calendar.serializer.CalEventSerializerIcal import CalEventSerializerIcal
from app.module.calendar.serializer.CalEventsSerializerIcal import CalEventsSerializerIcal
from app.module.calendar.serializer.CalCalendarSerializerIcal import CalCalendarSerializerIcal
from app.module.calendar.freebusy.FreeBusyEngine import FreeBusyEngine, FreeBusyPrefs
from app.module.calendar.imip.ImipMethod import ImipMethod
from app.module.calendar.imip.ImipParser import ImipParser
from app.module.calendar.imip.ImipProcessor import ImipProcessor
from app.module.calendar.acl.CalendarAclEngine import CalendarAclEngine
from app.factory.share.RepositoryAcl import AclEntry
from app.factory.share.shareCalendar import FULL_MODIFY_RIGHTS, ShareCalendar
from app.module.calendar.attendance.AttendanceProcessor import AttendanceProcessor
from app.module.calendar.booking.ResourceBookingEngine import ResourceBookingEngine
from app.module.calendar.booking.ResourceBookingException import ResourceBookingException
from app.module.calendar.booking.ResourceConflict import ResourceConflict
from app.module.calendar.model.CalResource import CalResource
from app.module.calendar.model.enums.CalUserType import CalUserType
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
from app.manager.cache.RedisLock import with_redis_lock
from app.module.common_module import get_sogo6_database
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.exceptions import BugException, RequestException
from app.utils.logger.logger import logger_calendar
from app.utils.maths.sogo_hash import generate_uuid, get_unique_token
from app.utils.strings import strip_accents
from app.auth.User import User

if TYPE_CHECKING:
    from app.config.settings.DomainSettings import CalendarContactSettingsObj
    from app.factory.share.anyone_scope import AnyoneScope
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.manager.agent.ClientAgent import ClientAgent
    from app.manager.cache.ClientRedis import ClientRedis
    from app.manager.db.ClientSQL import ClientSQL

    from app.module.calendar.model.CalAttendee import CalAttendee
    from app.module.calendar.model.CalFreeBusyPeriod import CalFreeBusyPeriod
    from app.module.calendar.source.CalendarSource import CalendarSource


#: Calendar fields a sharee sets for themself only (folders.CALENDAR.SUBS.{key}), never on the calendar row.
PERSONAL_CALENDAR_FIELDS: tuple[str, ...] = ("name", "color")


def _resource_lock_keys(args: dict[str, Any]) -> list[str]:
    """Booking lock keys of a call with a ``resources`` argument: one per resource, so only the bookings of the
    same resource wait for each other; none (no lock, no call to Redis) for an event without resource.

    The key is the resource uid, not the address invited: a resource with several addresses is still one lock."""
    resources: list[CalResource] = args.get("resources") or []
    return sorted({f"{RESOURCE_LOCK_KEY_PREFIX}{resource.uid}" for resource in resources})


#: Lock held by every call booking resources, from the check of their bookings until the event is copied in
#: their calendars: without it, two requests could both see the last slot free and both take it.
_lock_resources = with_redis_lock(keys=_resource_lock_keys, ttl=RESOURCE_LOCK_TTL_SECONDS,
                                  wait=RESOURCE_LOCK_WAIT_SECONDS, error=err.ERROR_CALENDAR_RESOURCE_LOCKED)


class ModuleCalendar:  # pylint: disable=too-many-public-methods
    """Module for calendar and event operations."""

    def __init__(
        self, process_settings: ProcessSetting,
        cache: ClientRedis | None = None, agent: ClientAgent | None = None,
    ) -> None:
        self._db: ClientSQL = get_sogo6_database(process_settings)
        self._db.connect()
        self._cache: ClientRedis | None = cache
        self._agent: ClientAgent | None = agent
        self._share: ShareCalendar = ShareCalendar(self._db)
        self._sources: CalendarSources = CalendarSources(self._db, share=self._share)
        self._imip: ImipProcessor = ImipProcessor(self._sources)
        self._acl: CalendarAclEngine = CalendarAclEngine(share=self._share)

    def __del__(self) -> None:
        if hasattr(self, "_db"):
            self._db.close()

    def set_anyone_scope(self, scope: AnyoneScope | None) -> None:
        """
        Give the scope of the user of the request: the "anyone" shares of the owners they can see in the
        address book apply to them (see Share.set_anyone_scope). Without it, "anyone" grants nothing.

        :param scope: The scope of the user of the request
        :type scope: AnyoneScope | None
        """
        self._share.set_anyone_scope(scope)

    def create_personal_calendar(self, user_uid: str, name: str = DEFAULT_CALENDAR_NAME, tz: str = "UTC",
                                 is_resource: bool = False) -> CalCalendar:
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
            is_default=True, source_type=CalendarSourceType.LOCAL, is_resource=is_resource,
        )
        cal.key = generate_uuid()
        cal.ctag = 0
        source = self._sources.get(cal)
        return source.save_calendar(cal)

    #
    # Resources
    #
    def ensure_resource_calendar(self, resource: CalResource) -> tuple[CalCalendar, bool]:
        """Return the personal calendar of a resource, creating it the first time it is needed.

        A resource never logs in, so its calendar is created on its first booking (or any first need).
        On creation only, "anyone" (<default>) gets resource.default_acl on every class: seeing the
        calendar is what allows booking it. An existing calendar is returned as is: changing the
        default ACL setting never touches it. The calendar is flagged is_resource (its "anyone" share
        then means anyone who finds the resource); a calendar created before the flag gets it here.

        :return: The calendar, and True when it was just created
        """
        existing: CalendarSource | None = self._sources.get_default(resource.uid)
        if existing is not None:
            if not existing.calendar.is_resource:
                existing.calendar.is_resource = True
                existing.update_calendar(existing.calendar)
            return existing.calendar, False
        calendar: CalCalendar = self.create_personal_calendar(resource.uid, name=resource.name or DEFAULT_CALENDAR_NAME,
                                                              is_resource=True)
        if resource.default_acl != "none":
            self._share.add_permissions(cs.ANYONE_TO_USER, calendar.require_key, resource.uid, {
                "public": resource.default_acl,
                "confidential": resource.default_acl,
                "private": resource.default_acl,
                "can_create_objects": False,
                "can_erase_objects": False,
            })
        logger_calendar.info("Created the personal calendar of resource %s (default share: %s)", resource.uid, resource.default_acl)
        return calendar, True

    def _can_book(self, booker_uid: str, resource: CalResource, calendar: CalCalendar) -> bool:
        """True if the user of the request (organizer or delegate) may book the resource: they can see its personal
        calendar (any level).

        As in SOGo 5 booking is not a right of its own. The user's own share wins; failing that the
        "anyone" (<default>) share counts. The resource was found in the user sources of the user's
        domain, so the <default> share applies whatever their mail domain.
        """
        if booker_uid == resource.uid:
            return True
        entry: AclEntry | None = self._share.get_entry(booker_uid, calendar.require_key)
        if entry is None:
            entry = self._share.get_entry(cs.ANYONE_TO_USER, calendar.require_key)
        return entry is not None and ShareCalendar.grants_view(entry.rights)

    def _book_resources(self, booker_uid: str, event: CalEvent, resources: list[CalResource], force: bool) -> None:
        """Book the resources invited to the event, before it is saved: accept them or raise.

        Each resource in the attendee list is checked against its calendar (ResourceBookingEngine).
        When every resource can be booked, its attendee entry is set to ACCEPTED (RSVP removed) in the
        event, so the copies propagated to every attendee carry it. Otherwise nothing is saved:
        - ERROR_CALENDAR_RESOURCE_ACCESS_DENIED: the user of the request cannot see a resource's calendar;
        - ERROR_CALENDAR_RESOURCE_MAX_BOOKINGS: a resource with max_bookings > 0 is full (never forced);
        - ERROR_CALENDAR_RESOURCE_BUSY: a resource with max_bookings = -1 is booked, unless force is set.
        A cancelled or transparent event holds no slot: its resources are not checked again.

        :param booker_uid: Uid of the user of the request: the organizer, or their delegate writing in the organizer's
            calendar. The resources were found as this user sees them (find_calendar_resources binds with their
            credentials, and "anyone" follows their scope), so the right to book is checked for them too.
        :param event: New state of the event, modified in place
        :param resources: Resources found among the attendees (others are ignored)
        :param force: The organizer forces a booking in conflict (max_bookings = -1 only)
        """
        if not resources or not event.attendees:
            return
        by_email: dict[str, CalResource] = {resource.email_key: resource for resource in resources}
        invited: list[tuple[CalAttendee, CalResource]] = [
            (attendee, by_email[attendee.email.lower()])
            for attendee in event.attendees if attendee.email.lower() in by_email
        ]
        if not invited or not ResourceBookingEngine.books_resource(event):
            return

        engine: ResourceBookingEngine = ResourceBookingEngine()
        window_start, window_end = engine.booking_window(event)
        conflicts: list[ResourceConflict] = []
        for _, resource in invited:
            calendar, _ = self.ensure_resource_calendar(resource)
            if not self._can_book(booker_uid, resource, calendar):
                logger_calendar.info("User %s cannot book resource %s: no access to its calendar", booker_uid, resource.uid)
                raise RequestException(error=err.ERROR_CALENDAR_RESOURCE_ACCESS_DENIED)
            if resource.max_bookings == 0:
                continue  # No limit: nothing to read, the bookings never prevent it
            bookings: list[CalEvent] = self._sources.get(calendar).get_all_events(window_start, window_end)
            conflicts.extend(engine.check(event, resource, bookings))

        if any(not conflict.forceable for conflict in conflicts):
            raise ResourceBookingException(err.ERROR_CALENDAR_RESOURCE_MAX_BOOKINGS, conflicts)
        if conflicts and not force:
            raise ResourceBookingException(err.ERROR_CALENDAR_RESOURCE_BUSY, conflicts)

        for attendee, _ in invited:
            attendee.status = AttendeeStatus.ACCEPTED
            attendee.rsvp = False
            if attendee.cutype in (CalUserType.INDIVIDUAL, CalUserType.UNKNOWN):
                attendee.cutype = CalUserType.RESOURCE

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

    def get_shared_calendars(self, user: User, owner_uid: str | None = None) -> list[CalCalendar]:
        """Return the calendars shared with the user that they can see: the ones shared by name, or with
        owner_uid the ones of that owner, shared by name or with "anyone" (see CalendarSources.get_shared_calendars).

        Each calendar carries the user's permissions and ``subscribed``: whether it is in the user's
        subscriptions (folders.CALENDAR.SUBS).
        """
        subscribed: set[str] = set(self._subscribed_shared_keys(user))
        calendars: list[CalCalendar] = self._with_visible_permissions(user, self._sources.get_shared_calendars(user.uid, owner_uid))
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
        """Persist an updated calendar (owner-only).

        The calendar row is seen by its owner and every subscriber, so only the owner may change it,
        whatever rights a share grants. A sharee's own name and color go to folders.CALENDAR.SUBS
        instead (see split_personal_update).

        :raises RequestException: ERROR_CALENDAR_NOT_FOUND, or ERROR_CALENDAR_ACCESS_DENIED when
            user does not own the calendar.
        """
        source: CalendarSource = self._require_owned_calendar(user, key)
        calendar.is_resource = source.calendar.is_resource  # Internal, never changed by an update
        source.update_calendar(calendar)
        return calendar

    def delete_calendar(self, user: User, key: str) -> list[str]:
        """Delete a calendar and all its events (owner-only).

        A sharee, even holding can_erase_objects, may delete the calendar's events but never the
        calendar itself. Also cleans up any sogo6_acl rows granting other users access to this calendar.

        :return: the list of uids that had a share on this calendar (so the interface layer can
            clean up their folders.CALENDAR.SUBS entry too).
        :raises RequestException: ERROR_CALENDAR_NOT_FOUND, or ERROR_CALENDAR_ACCESS_DENIED when
            user does not own the calendar.
        """
        source: CalendarSource = self._require_owned_calendar(user, key)
        shared_uids: list[str] = [entry.to_user for entry in self._share.get_permissions(key)]
        source.delete_calendar()
        self._share.remove_all_permissions_for_key(key)
        return shared_uids

    #
    # Calendar sharing
    #
    def _require_owned_calendar(self, user: User, key: str) -> CalendarSource:
        """Return the calendar source, raising ACCESS_DENIED if user is not its owner.

        Sharing management (list / grant / patch / put), updating and deleting the calendar and its
        public link are owner-only: get_calendar also resolves calendars merely shared with user, so
        an explicit ownership check is required here to keep a sharee off the calendar itself.
        """
        source: CalendarSource = self.get_calendar(user, key)
        if source.calendar.user_uid != user.uid:
            raise RequestException(error=err.ERROR_CALENDAR_ACCESS_DENIED)
        return source

    def get_calendar_share(self, user: User, key: str) -> list[AclEntry]:
        """Return all ACL entries (one per user) granted on the calendar identified by key.

        The caller must be the owner of the calendar.
        """
        self._require_owned_calendar(user, key)
        return self._share.get_permissions(key)

    def grant_calendar_share(self, user: User, key: str, target_uids: list[str]) -> list[AclEntry]:
        """Grant full modify permissions on the calendar to one or several users.

        :param user: the acting user, must own the calendar.
        :param key: opaque key of the calendar to share.
        :param target_uids: uids to grant full modify permissions to.
        :raises RequestException: ERROR_CALENDAR_NOT_FOUND if the calendar does not exist;
            ERROR_CALENDAR_ACCESS_DENIED if user does not own it;
            ERROR_SHARE_CANNOT_SHARE_WITH_SELF if a target uid is the owner itself.
        """
        source: CalendarSource = self._require_owned_calendar(user, key)
        owner_uid: str = source.calendar.user_uid
        for target_uid in target_uids:
            self._share.add_permissions(target_uid, key, owner_uid, dict(FULL_MODIFY_RIGHTS))
        return self._share.get_permissions(key)

    def patch_calendar_share(self, user: User, key: str, users: list[dict]) -> list[AclEntry]:
        """Grant or update rights for one or several users, leaving other existing shares untouched.

        :param user: the acting user, must own the calendar.
        :param key: opaque key of the calendar to share.
        :param users: list of ``{"uid": ..., "rights": {...}}`` entries to upsert.
        :raises RequestException: ERROR_CALENDAR_NOT_FOUND if the calendar does not exist;
            ERROR_CALENDAR_ACCESS_DENIED if user does not own it;
            ERROR_SHARE_CANNOT_SHARE_WITH_SELF if a target uid is the owner itself.
        """
        source: CalendarSource = self._require_owned_calendar(user, key)
        owner_uid: str = source.calendar.user_uid
        for entry in users:
            self._share.add_permissions(entry["uid"], key, owner_uid, entry["rights"])
        return self._share.get_permissions(key)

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
        source: CalendarSource = self._require_owned_calendar(user, key)
        owner_uid: str = source.calendar.user_uid
        new_uids: set[str] = {entry["uid"] for entry in users}
        for existing in self._share.get_permissions(key):
            if existing.to_user not in new_uids:
                self._share.remove_permissions(existing.to_user, key)
        for entry in users:
            self._share.add_permissions(entry["uid"], key, owner_uid, entry["rights"])
        return self._share.get_permissions(key)

    #
    # Events - CRUD
    #
    @_lock_resources
    def create_event(self, calendar_user: CalendarUser, calendar_key: str, event: CalEvent, organizer: CalOrganizer,
                     resources: list[CalResource] | None = None, force: bool = False) -> CalEvent:
        """Persist a new event in the calendar and propagate it to local attendees.

        resources are the attendees found to be resources (by the interface): they are booked before
        anything is saved (see _book_resources), force lets the organizer override a forceable conflict.
        """
        # get_calendar must resolve as the acting user, not the owner: passing the owner would make
        # get_calendar see "owner accessing their own calendar" and grant full owner permissions,
        # bypassing the acting user's actual ACL rights (see update_event/delete_event, which
        # resolve permissions from the full calendar_user and don't have this issue).
        source: CalendarSource = self.get_calendar(calendar_user.user, calendar_key)
        self._acl.check_permission(source.calendar.permissions, CalendarPermissionAction.CREATE)
        calendar: CalCalendar = source.calendar
        event.apply_defaults(
            default_visibility=calendar.default_type,
            default_duration_min=calendar.default_event_duration_min,
        )
        event.calendar_key = source.calendar.key
        if not event.uid:
            event.uid = generate_uuid()
        if not event.organizer:
            event.organizer = organizer
        event.validate()
        if resources:
            self._sources.register_attendee_owners({resource.email: resource.uid for resource in resources})
            self._book_resources(calendar_user.user.uid, event, resources, force)
        try:
            created: CalEvent = source.insert_event(event)
            # Propagate changes to attendees
            self._sources.propagate(scope_result=ScopeResult(
                result=created, touched=[(created, EventAction.INSERT)],
            ))
            return created
        except Exception as exc:
            logger_calendar.exception("Unexpected error creating event in calendar %s", calendar_key)
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_INSERT_FAILED) from exc

    def get_event(self, calendar_user: CalendarUser, event_key: str) -> CalEvent:
        """Return a single event by key across the user's calendars, as the acting user may see it.

        Same ACL as listings: masked when the user's level on the event's class is VIEW_DATETIME,
        reported as not found (ERROR_CALENDAR_EVENT_NOT_FOUND) when it is NONE.
        """
        source, event = self._sources.require_event(calendar_user.owner.uid, event_key)
        return self._readable_or_raise(self._acl.get_permissions(source.calendar, calendar_user), event, err.ERROR_CALENDAR_EVENT_NOT_FOUND)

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

    @_lock_resources
    def update_event(self, calendar_user: CalendarUser, event_key: str, event_update: CalEvent, organizer: CalOrganizer,
                     resources: list[CalResource] | None = None, force: bool = False) -> CalEvent:
        """Update an event, handling recurrence scope and attendee propagation.

        On an organizer update, the resources still invited are booked again on the new state of the
        event (time moved, recurrence changed, resource added), before anything is saved. resources may
        also hold resources removed from the attendees, so their copy is found and deleted.
        """
        source, event = self._sources.require_event(calendar_user.owner.uid, event_key)
        perms: CalendarPermissions = self._acl.get_permissions(source.calendar, calendar_user)
        self._check_modify(perms, event, event_update, calendar_user)
        event_update.validate()

        # Organizer-controlled content is editable only by the organizer - either the calendar owner
        # (delegated edit on the owner's own events) or the acting user (MODIFY_IF_ORG on a shared
        # calendar). An attendee on a received invitation cannot touch those (RFC 6638 §3.2.2.1; iTIP
        # RFC 5546) but still owns their personal fields (their VALARM/reminders, conference data) on
        # their own copy, applied here without any propagation.
        is_organizer: bool = (not event.organizer
                              or event.is_organized_by(calendar_user.owner.mail)
                              or event.is_organized_by(calendar_user.user.mail))
        if not is_organizer:
            # An attendee edits only their personal fields, on the row they target (master or an
            # existing detached occurrence). Organizer-content changes are rejected; scope handling
            # lives in the processor, not here.
            return RecurrenceScopeProcessor.process_attendee_edit(source=source, original=event, event_update=event_update)

        if resources:
            self._sources.register_attendee_owners({resource.email: resource.uid for resource in resources})
            self._book_resources(calendar_user.user.uid, event_update, resources, force)

        try:
            scope_result: ScopeResult = RecurrenceScopeProcessor.process(source=source, original=event, event_update=event_update)

            if not scope_result.result.organizer:
                scope_result.result.organizer = organizer

            # Propagate changes to attendeees
            self._sources.propagate(scope_result=scope_result, original=event)

            return scope_result.result
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Unexpected error updating event %s", event_key)
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_UPDATE_FAILED) from exc

    def delete_event(self, calendar_user: CalendarUser, event_key: str,
                     resources: list[CalResource] | None = None) -> CalEvent | None:
        """Soft-delete an event by key and propagate the deletion to attendees.

        resources are the attendees found to be resources, so their copy is found and soft-deleted too:
        the slot is freed and the row stays as booking history.

        If the event is a detached occurrence, only that row is deleted and its
        recurrence_id is added to the master's EXDATE.
        If the user is the organizer, the deletion is propagated to all attendees.
        If the user is an attendee, only their own copy is deleted.

        Returns the deleted event when the acting user is its organizer, so the caller can announce
        the cancellation to attendees (iMIP CANCEL); returns None otherwise (nothing to announce).
        """
        source, event = self._sources.require_event(calendar_user.owner.uid, event_key)
        permissions: CalendarPermissions = self._acl.get_permissions(source.calendar, calendar_user)
        # An event the user cannot see is reported as unknown, whatever erase right they hold.
        self._readable_or_raise(permissions, event, err.ERROR_CALENDAR_EVENT_NOT_FOUND)
        self._acl.check_permission(permissions, CalendarPermissionAction.DELETE)
        if resources:
            self._sources.register_attendee_owners({resource.email: resource.uid for resource in resources})
        try:
            scope_result: ScopeResult = RecurrenceScopeProcessor.process_delete(source=source, event=event)
            # Propagate deletion to attendees if the user is the organizer
            is_organizer: bool = event.is_organized_by(calendar_user.owner.mail)
            if is_organizer:
                self._sources.propagate(scope_result=scope_result)
            return event if is_organizer else None
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Unexpected error deleting event %s", event_key)
            raise RequestException(error=err.ERROR_UNKOWN) from exc

    def _sanitize_listing(self, calendar_user: CalendarUser, items: list[CalEvent], search: str | None) -> list[CalEvent]:
        """Resolve the user's calendars and delegate per-calendar ACL masking to the ACL engine.

        On a text search, the items the user only sees masked are dropped (see sanitize_listing).
        """
        if not items:
            return items
        uid: str = calendar_user.owner.uid
        calendars: dict[str, CalCalendar] = {
            source.calendar.key: source.calendar
            for source in self._sources.get_all(uid)
            if source.calendar.key is not None
        }
        # get_all has the named shares only: a calendar reached through "anyone" (subscribed) is resolved here,
        # else its events would pass unmasked.
        for key in {item.calendar_key for item in items if item.calendar_key and item.calendar_key not in calendars}:
            source: CalendarSource | None = self._sources.get_by_key(uid, key)
            if source is not None:
                calendars[key] = source.calendar
        return self._acl.sanitize_listing(calendar_user, items, calendars, drop_masked=bool(search))

    def get_all_events(
        self,
        calendar_user: CalendarUser,
        start: datetime | None,
        end: datetime | None,
        search: str | None,
        key: str | None = None,
        subscribed_keys: set[str] | None = None,
        categories: list[str] | None = None,
    ) -> list[CalEvent]:
        """Return events within [start, end], optionally restricted to a single calendar.

        When key is None, events from the user's listed calendars are merged: the owned ones plus
        the shared ones the acting user subscribed to (a single calendar only needs the ACL).
        The date-range limit is bypassed when a search query is present.
        When subscribed_keys is not None, only events whose calendar is in that set are returned.
        When categories is not empty, only events with at least one of these labels are returned
        (see :meth:`filter_by_categories`).
        """
        if search is None and start is not None and end is not None:
            if (end - start) > timedelta(days=MAX_EVENT_FETCH_DAYS):
                raise RequestException(error=err.ERROR_CALENDAR_DATE_RANGE_TOO_LARGE)
        try:
            listed_shared_keys: list[str] | None = None if key else self._subscribed_shared_keys(calendar_user.user)
            events: list[CalEvent] = self._sources.get_all_events(calendar_user.owner.uid, start, end, search, key,
                                                                  subscribed_keys, listed_shared_keys)
            logger_calendar.debug("returned %d events (calendar=%s)", len(events), key or "all")
            # After the ACL pass: a masked event has no label left, so it can never match.
            return self.filter_by_categories(self._sanitize_listing(calendar_user, events, search), categories)
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Unexpected error fetching events (calendar=%s)", key)
            raise RequestException(error=err.ERROR_UNKOWN) from exc

    @staticmethod
    def filter_by_categories(events: list[CalEvent], categories: list[str] | None) -> list[CalEvent]:
        """Keep the events (or tasks) having at least one of the given labels (OR).

        Labels compare without case, accents or surrounding spaces (a label stored by an import or
        a CalDAV client may keep them). An empty or None list keeps every event.
        """
        wanted: set[str] = {strip_accents(label.strip()) for label in categories or [] if label.strip()}
        if not wanted:
            return events
        return [
            event for event in events
            if any(strip_accents(label.strip()) in wanted for label in event.categories)
        ]

    #
    # Attendance
    #
    def set_attendance_status(
        self, calendar_user: CalendarUser, event_key: str, status: AttendeeStatus, sequence: int,
        recurrence_id: datetime | None = None,
    ) -> CalEvent:
        """Update the current user's attendance status (PARTSTAT) for an event.

        The answer never books a resource: only a local organizer saving the event does.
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
        :return: The updated event or occurrence.
        :raises RequestException: ERROR_CALENDAR_EVENT_REVISION_OBSOLETE when sequence is older than
            the stored revision - the event moved after the caller read it.
        :raises RequestException: ERROR_CALENDAR_NOT_ATTENDEE when the owner is not on the guest list.
        """
        source, event = self._sources.require_event(calendar_user.owner.uid, event_key)
        self._acl.check_permission(
            self._acl.get_permissions(source.calendar, calendar_user), CalendarPermissionAction.RESPOND, event=event,
        )
        try:
            applied: CalEvent | None = AttendanceProcessor.apply_response(
                source=source,
                event=event,
                attendee_email=calendar_user.owner.mail,
                status=status,
                recurrence_id=recurrence_id,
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

    #
    # iMIP - thin wrappers delegating to ImipProcessor
    #
    def process_imip(self, calendar_user: CalendarUser, ical_bytes: bytes, from_email: str) -> CalEvent | None:
        """Process an incoming iMIP message, dispatching on its iTIP method.

        Reads METHOD from the iCalendar payload and routes to the matching handler: REQUEST adds or
        updates the event, REPLY records an attendee's response, CANCEL removes it. Returns the
        affected event for REQUEST and REPLY, None for CANCEL or when the payload is not a recognized
        iMIP message (so the caller can safely hand any opened mail's calendar part here).

        Resources are booked only by a local organizer saving the event (see _book_resources). In an
        invitation from outside SOGo a resource is a plain attendee: the message never touches its
        calendar, whatever the local attendees answer.
        """
        method: ImipMethod | None = ImipParser.detect_method(ical_bytes)
        if method == ImipMethod.REQUEST:
            return self.process_imip_request(calendar_user, ical_bytes, from_email)
        if method == ImipMethod.REPLY:
            return self.process_imip_reply(calendar_user, ical_bytes, from_email)
        if method == ImipMethod.CANCEL:
            self.process_imip_cancel(calendar_user, ical_bytes, from_email)
        return None

    def process_imip_reply(self, calendar_user: CalendarUser, ical_bytes: bytes, from_email: str) -> CalEvent | None:
        """Process an incoming iMIP REPLY. Delegates to ImipProcessor (acts on the calendar owner)."""
        return self._imip.process_reply(calendar_user.owner, ical_bytes, from_email)

    def process_imip_request(self, calendar_user: CalendarUser, ical_bytes: bytes, from_email: str) -> CalEvent:
        """Process an incoming iMIP REQUEST. Delegates to ImipProcessor (acts on the calendar owner)."""
        #TODO : If no calendar provided, use default one
        return self._imip.process_request(calendar_user.owner, ical_bytes, from_email)

    def process_imip_cancel(self, calendar_user: CalendarUser, ical_bytes: bytes, from_email: str) -> None:
        """Process an incoming iMIP CANCEL. Delegates to ImipProcessor (acts on the calendar owner)."""
        self._imip.process_cancel(calendar_user.owner, ical_bytes, from_email)

    #
    # Tasks
    #
    def create_task(self, calendar_user: CalendarUser, calendar_key: str, task: CalEvent) -> CalEvent:
        """Persist a new VTODO in the calendar and return it."""
        # See create_event: resolve as the acting user, not the owner, or the ACL check is bypassed.
        source: CalendarSource = self.get_calendar(calendar_user.user, calendar_key)
        self._acl.check_permission(source.calendar.permissions, CalendarPermissionAction.CREATE)
        # Mark it a task before defaulting so the calendar default duration never forces a due date.
        task.component_type = ComponentType.TASK
        calendar: CalCalendar = source.calendar
        task.apply_defaults(
            default_visibility=calendar.default_type,
            default_duration_min=calendar.default_event_duration_min,
        )
        task.calendar_key = source.calendar.key
        if not task.uid:
            task.uid = generate_uuid()
        try:
            created: CalEvent = source.insert_event(task)
            return created
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Unexpected error creating task in calendar %s", calendar_key)
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_INSERT_FAILED) from exc

    def get_task(self, calendar_user: CalendarUser, task_key: str) -> CalEvent:
        """Return a single VTODO by key as the acting user may see it (see get_event), or raise TASK_NOT_FOUND."""
        source, task = self._sources.require_event(calendar_user.owner.uid, task_key)
        if task.component_type != ComponentType.TASK:
            raise RequestException(error=err.ERROR_CALENDAR_TASK_NOT_FOUND)
        return self._readable_or_raise(self._acl.get_permissions(source.calendar, calendar_user), task, err.ERROR_CALENDAR_TASK_NOT_FOUND)

    def update_task(self, calendar_user: CalendarUser, task_key: str, task_update: CalEvent) -> CalEvent:
        """Persist an already-merged VTODO update."""
        source, task = self._sources.require_event(calendar_user.owner.uid, task_key)
        if task.component_type != ComponentType.TASK:
            raise RequestException(error=err.ERROR_CALENDAR_TASK_NOT_FOUND)
        self._check_modify(self._acl.get_permissions(source.calendar, calendar_user), task, task_update, calendar_user)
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
        self._acl.check_permission(permissions, CalendarPermissionAction.DELETE)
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
        key: str | None = None,
        subscribed_keys: set[str] | None = None,
        categories: list[str] | None = None,
    ) -> list[CalEvent]:
        """Return VTODO tasks within [start, end], optionally restricted to a single calendar.

        When key is None, tasks from the user's listed calendars are merged, as in get_all_events.
        The date-range limit is bypassed when a search query is present.
        When subscribed_keys is not None, only tasks whose calendar is in that set are returned.
        When categories is not empty, only tasks with at least one of these labels are returned
        (see :meth:`filter_by_categories`).
        """
        if search is None and start is not None and end is not None:
            if (end - start) > timedelta(days=MAX_TASK_FETCH_DAYS):
                raise RequestException(error=err.ERROR_CALENDAR_DATE_RANGE_TOO_LARGE)
        try:
            listed_shared_keys: list[str] | None = None if key else self._subscribed_shared_keys(calendar_user.user)
            tasks: list[CalEvent] = self._sources.get_all_tasks(calendar_user.owner.uid, start, end, search, key,
                                                                subscribed_keys, listed_shared_keys)
            logger_calendar.debug("returned %d tasks (calendar=%s)", len(tasks), key or "all")
            # After the ACL pass: a masked task has no label left, so it can never match.
            return self.filter_by_categories(self._sanitize_listing(calendar_user, tasks, search), categories)
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Unexpected error fetching tasks (calendar=%s)", key)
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
    # Administration - the caller is a SOGo administrator: no ACL check, every row is shown in full
    #
    def admin_list_calendars(self, owner_uid: str) -> list[CalCalendar]:
        """Calendars owned by owner_uid (not the ones shared with them)."""
        return [source.calendar for source in self._sources.get_owned(owner_uid)]

    def admin_resource_calendar_keys(self, resource_uids: list[str]) -> dict[str, str]:
        """Key of the calendar of each resource already booked once (its default calendar), by uid, in one query."""
        return {uid: calendar.require_key
                for uid, calendar in RepositoryCalendar(self._db).find_default_calendars(resource_uids).items()}

    def _admin_require_calendar(self, owner_uid: str, calendar_key: str) -> CalendarSource:
        """The source of a calendar owned by owner_uid, or ERROR_CALENDAR_NOT_FOUND."""
        for source in self._sources.get_owned(owner_uid):
            if source.calendar.key == calendar_key:
                return source
        raise RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)

    def admin_list_events(self, owner_uid: str, calendar_key: str, start: datetime, end: datetime,
                          include_deleted: bool = False) -> list[tuple[CalEvent, bool]]:
        """Stored rows of a calendar overlapping [start, end] with their deleted flag, never masked.

        Rows are not expanded (a series is its master plus its detached occurrences): this is the
        history of a calendar, e.g. who booked a resource, cancelled and deleted bookings included.
        The range is at most ADMIN_EVENTS_MAX_DAYS (ERROR_CALENDAR_DATE_RANGE_TOO_LARGE above).
        """
        if end <= start:
            raise RequestException(error=err.ERROR_CALENDAR_INVALID_DATE_RANGE)
        if end - start > timedelta(days=ADMIN_EVENTS_MAX_DAYS):
            raise RequestException(error=err.ERROR_CALENDAR_DATE_RANGE_TOO_LARGE)
        source: CalendarSource = self._admin_require_calendar(owner_uid, calendar_key)
        return RepositoryEvent(self._db).find_rows_for_admin(source.calendar.require_key, start, end, include_deleted)

    def admin_delete_event(self, owner_uid: str, calendar_key: str, event_key: str) -> CalEvent:
        """Soft-delete an event (the whole series, its detached occurrences included) from one calendar.

        Only this calendar's copy is removed: on a resource calendar it frees the slot, the copies of the
        organizer and of the attendees are left as they are (see admin_remove_resource to also update them).
        """
        source: CalendarSource = self._admin_require_calendar(owner_uid, calendar_key)
        event: CalEvent | None = source.get_event(event_key)
        if event is None:
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_NOT_FOUND)
        source.delete_event(event.require_uid)
        logger_calendar.info("Administrator deleted event uid=%s from calendar %s of %s", event.uid, calendar_key, owner_uid)
        return event

    def admin_clean(self, owner_uid: str, calendar_key: str | None = None) -> int:
        """Purge the soft-deleted rows of one calendar of owner_uid, or of all their calendars."""
        if calendar_key is not None:
            self._admin_require_calendar(owner_uid, calendar_key)
            return self.clean(calendar_key=calendar_key)
        return self.clean(user_uid=owner_uid)

    def admin_remove_resource(self, resource: CalResource, event_key: str) -> tuple[CalEvent, str | None]:
        """Take a resource off an event: its booking is deleted and it leaves the attendee list of every
        local copy (organizer and attendees), whose SEQUENCE is increased as for an organizer change.

        event_key is the key of the event in the resource calendar.
        Returns the event without the resource (the organizer's copy when local) and the uid owning that
        copy (None when the organizer is not local), so the caller can send the update to the attendees.
        """
        calendar, _ = self.ensure_resource_calendar(resource)
        resource_source: CalendarSource = self._sources.get(calendar)
        booked: CalEvent | None = resource_source.get_event(event_key)
        if booked is None:
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_NOT_FOUND)
        uid: str = booked.require_uid
        resource_source.delete_event(uid)

        emails: list[str] = [attendee.email for attendee in booked.attendees if attendee.email.lower() != resource.email_key]
        organizer_email: str | None = booked.organizer.email if booked.organizer else None
        result: CalEvent = replace(booked)
        organizer_uid: str | None = None
        for email in ([organizer_email] if organizer_email else []) + emails:
            source: CalendarSource | None = self._sources._resolve_attendee_source(  # pylint: disable=protected-access
                email, any_resource=True)
            if source is None:
                continue
            copy: CalEvent | None = source.get_master_event_by_uid(uid)
            if copy is None:
                continue
            rows: list[CalEvent] = [copy] + RepositoryEvent(self._db).find_detached_occurrences(source.calendar.require_key, uid)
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

    #
    # FreeBusy
    #
    def get_freebusy(
        self,
        target_uid: str,
        start: datetime,
        end: datetime,
        prefs: FreeBusyPrefs,
        resource: CalResource | None = None,
    ) -> list[CalFreeBusyPeriod]:
        """Return merged free/busy periods for target_uid in [start, end].

        prefs must be provided by the caller (loaded from user settings).
        When target_uid is a resource (resource given), its busy periods follow its maximum
        simultaneous bookings instead (FreeBusyEngine.compute_resource): always free with no limit,
        busy once the limit is reached.

        IMPORTANT - timezone: the off-hours computation (when prefs.busy_off_hours is True)
        uses prefs.timezone, which must be the target user's IANA timezone (SOGO_U_TIMEZONE).
        This means that "working hours" (e.g. 09:00-17:00) are interpreted in that timezone,
        not in UTC or in the requester's timezone. The caller (interface layer) is responsible
        for loading SOGO_U_TIMEZONE and setting it on FreeBusyPrefs before calling this method.
        """
        if (end - start) > timedelta(days=MAX_FREEBUSY_DAYS):
            raise RequestException(error=err.ERROR_CALENDAR_FREEBUSY_DATE_RANGE_TOO_LARGE)
        try:
            if resource is not None:
                if resource.max_bookings == 0:
                    return []
                resource_events: list[CalEvent] = self._sources.get_freebusy_events(resource.uid, start, end)
                return FreeBusyEngine().compute_resource(resource_events, start, end, resource.max_bookings,
                                                         resource.email_key)
            events: list[CalEvent] = self._sources.get_freebusy_events(target_uid, start, end)
            return FreeBusyEngine().compute(events, start, end, prefs)
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Unexpected error computing freebusy for uid=%s", target_uid)
            raise RequestException(error=err.ERROR_UNKOWN) from exc
