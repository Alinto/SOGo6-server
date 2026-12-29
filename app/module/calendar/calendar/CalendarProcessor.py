from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from app.module.calendar.CalendarConst import DEFAULT_CALENDAR_NAME, PERSONAL_CALENDAR_FIELDS
from app.module.calendar.acl.CalendarAclEngine import CalendarAclEngine
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.enums.CalendarPermissionAction import CalendarPermissionAction
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.module.calendar.source.CalendarSources import CalendarSources
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.maths.sogo_hash import generate_uuid
from app.auth.User import User

if TYPE_CHECKING:
    from app.module.calendar.source.CalendarSource import CalendarSource


class CalendarProcessor:
    """The calendars of a user: created, read, renamed and deleted, the calendars shared with the user and
    the settings it gives them, and the checks of the reading and the ownership of a calendar."""

    def __init__(self, sources: CalendarSources, acl: CalendarAclEngine) -> None:
        self._sources: CalendarSources = sources
        self._acl: CalendarAclEngine = acl

    def create_personal_calendar(
        self, user_uid: str, name: str = DEFAULT_CALENDAR_NAME, tz: str = "UTC", is_resource: bool = False
    ) -> CalCalendar:
        """Create and persist the default personal calendar for a user, flagged is_resource for a resource (see
        ResourceProcessor.ensure_resource_calendar).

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

    @staticmethod
    def subscribed_shared_keys(user: User) -> list[str]:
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
        personal: dict = CalendarProcessor._subscription_settings(user, calendar.key)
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
        sources: list[CalendarSource] = self._sources.get_listed(user.uid, self.subscribed_shared_keys(user))
        calendars: list[CalCalendar] = self._with_visible_permissions(user, [source.calendar for source in sources])
        return [self.with_personal_settings(user, cal) for cal in calendars]

    def get_all_owned_calendars(self, user: User) -> list[CalCalendar]:
        """Same as get_all_calendars for the calendars owned by the user only, without reading the shared ones."""
        calendars: list[CalCalendar] = [source.calendar for source in self._sources.get_all_owned(user.uid)]
        self._acl.populate_permissions(user, calendars)
        return calendars

    def get_shared_calendars(self, user: User, owner_uid: str | None = None) -> list[CalCalendar]:
        """Return the calendars shared with the user that they can see: the ones shared by name, or with
        owner_uid the ones of that owner, shared by name or with "anyone" (see CalendarSources.get_shared_calendars).

        Each calendar carries the user's permissions and ``subscribed``: whether it is in the user's
        subscriptions (folders.CALENDAR.SUBS).
        """
        subscribed: set[str] = set(self.subscribed_shared_keys(user))
        calendars: list[CalCalendar] = self._with_visible_permissions(
            user, self._sources.get_shared_calendars(user_uid=user.uid, owner_uid=owner_uid)
        )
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
        return self.with_personal_settings(user, self.require_visible_calendar(user, key).calendar)

    def require_visible_calendar(self, user: User, key: str) -> CalendarSource:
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
        """Persist a new calendar, under its key or a generated one, with a ctag of 0.

        :raises RequestException: ERROR_CALENDAR_DUPLICATE for a key another calendar has
        """
        cal.user_uid = user.uid
        cal.key = cal.key or generate_uuid()
        cal.ctag = 0
        source: CalendarSource = self._sources.get(cal)
        return source.save_calendar(cal)

    def update_calendar(self, user: User, key: str, calendar: CalCalendar) -> CalCalendar:
        """Persist an updated calendar, for a user who edits it: its owner (CalendarPermissions.can_edit_calendar). The
        source lookup also enforces existence. The default calendar keeps its name.

        :raises RequestException: ERROR_CALENDAR_ACCESS_DENIED for a calendar shared with the user,
            ERROR_CALENDAR_DEFAULT_NOT_RENAMABLE for another name of the default calendar
        """
        source: CalendarSource = self.get_calendar(user, key)
        self._acl.check_permission(source.calendar.permissions, CalendarPermissionAction.EDIT_CALENDAR)
        if source.calendar.is_default and calendar.name != source.calendar.name:
            raise RequestException(error=err.ERROR_CALENDAR_DEFAULT_NOT_RENAMABLE)
        calendar.is_resource = source.calendar.is_resource  # Internal, never changed by an update
        source.update_calendar(calendar)
        return calendar

    def delete_calendar(self, user: User, key: str) -> list[str]:
        """Delete a calendar and all its events (owner-only), but the default calendar.

        A sharee, even holding can_erase_objects, may delete the calendar's events but never the
        calendar itself. Also cleans up any sogo6_acl rows granting other users access to this calendar.

        :return: the list of uids that had a share on this calendar (so the interface layer can
            clean up their folders.CALENDAR.SUBS entry too).
        :raises RequestException: ERROR_CALENDAR_ACCESS_DENIED for a user the calendar is merely shared with,
            ERROR_CALENDAR_DEFAULT_NOT_DELETABLE for the default calendar
        """
        source: CalendarSource = self.require_owned_calendar(user, key)
        if source.calendar.is_default:
            raise RequestException(error=err.ERROR_CALENDAR_DEFAULT_NOT_DELETABLE)
        source.delete_calendar()
        return self._acl.remove_all_shares(source.calendar)

    def require_owned_calendar(self, user: User, key: str) -> CalendarSource:
        """Return the calendar source, raising ACCESS_DENIED if user is not its owner.

        Sharing management (list / grant / patch / put) and deleting the calendar are owner-only operations:
        get_calendar also resolves calendars merely shared with user, so the ownership is checked here
        (CalendarAclEngine.check_owner) to prevent a sharee from managing the resource's ACL or deleting it.
        """
        source: CalendarSource = self.get_calendar(user, key)
        self._acl.check_owner(user, source.calendar)
        return source
