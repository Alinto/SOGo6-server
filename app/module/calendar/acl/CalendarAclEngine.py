from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from app.auth.User import User
from app.factory.share.shareCalendar import FULL_MODIFY_RIGHTS, ShareCalendar
from app.module.calendar.model.CalendarPermissions import CalendarPermissions
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.enums.CalendarPermissionAction import CalendarPermissionAction
from app.module.calendar.model.enums.CalendarShareLevel import CalendarShareLevel
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.exceptions import BugException, RequestException

if TYPE_CHECKING:
    from app.factory.share.RepositoryAcl import AclEntry
    from app.factory.share.anyone_scope import AnyoneScope
    from app.module.calendar.model.CalCalendar import CalCalendar
    from app.module.calendar.model.CalEvent import CalEvent

_BUSY_TITLE = "Busy"


class CalendarAclEngine:
    """Resolves and enforces calendar permissions.

    Centralizes all ACL logic: permission resolution, action checks, event sanitization, the shares of a calendar
    and the discovery of the calendars shared with a user. Owner gets full access; a non-owner's permissions are
    resolved from the sogo6_acl-backed ``ShareCalendar``, which the engine alone holds.
    """

    def __init__(self, share: ShareCalendar) -> None:
        self._share: ShareCalendar = share

    def set_anyone_scope(self, scope: AnyoneScope | None) -> None:
        """Give the scope of the user of the request: the "anyone" shares of the owners they can see in the address
        book apply to them (see Share.set_anyone_scope). Without it, "anyone" grants nothing."""
        self._share.set_anyone_scope(scope)

    def get_permissions(self, calendar: CalCalendar, calendar_user: CalendarUser) -> CalendarPermissions:
        """Resolve the permissions for a user on a specific calendar.

        Owner gets full access on local calendars, and edits the calendar itself whatever its source.
        Non-owner's permissions come from the sogo6_acl entry granted on this calendar (see ShareCalendar),
        or denied when none exists.
        ICS calendars can be shared with overridden permissions, but events are never
        writable: levels are capped at VIEW_ALL and create/modify are always denied.
        """
        is_owner: bool = calendar_user.user.uid == calendar_user.owner.uid
        if calendar.source_type == CalendarSourceType.ICS:
            if is_owner:
                base: CalendarPermissions = CalendarPermissions(
                    public_level=CalendarShareLevel.VIEW_ALL,
                    confidential_level=CalendarShareLevel.VIEW_ALL,
                    private_level=CalendarShareLevel.VIEW_ALL,
                    can_create=False,
                    can_delete=False,
                    can_edit_calendar=True,
                )
            else:
                base = self._resolve_shared_permissions(calendar, calendar_user)
            return self._cap_ics_permissions(base)
        if is_owner:
            return CalendarPermissions.owner()
        return self._resolve_shared_permissions(calendar, calendar_user)

    def _resolve_shared_permissions(self, calendar: CalCalendar, calendar_user: CalendarUser) -> CalendarPermissions:
        """Look up calendar_user.user's sogo6_acl entry on this calendar, or deny if none.

        Falls back to the "anyone" share ("<default>") when calendar_user.user can see the calendar
        owner in the address book, user or resource - see Share.get_user_or_anyone.
        """
        if calendar.key is None:
            return CalendarPermissions.denied()
        entry: AclEntry | None = self._share.get_user_or_anyone(calendar_user.user.uid, calendar.key)
        if entry is None:
            return CalendarPermissions.denied()
        return self._share.to_calendar_permissions(entry.rights)

    def get_keys_shared_with(self, user_uid: str, owner_uid: str | None = None) -> list[str]:
        """Return the keys of the calendars shared with a user: without owner_uid, the ones shared with them by name
        (see Share.get_shared_with); with owner_uid, the ones of that owner, shared by name or with "anyone" when it
        reaches the user (see Share.get_shared_by)."""
        entries: list[AclEntry] = (
            self._share.get_shared_with(user_uid)
            if owner_uid is None
            else self._share.get_shared_by(owner_uid, user_uid)
        )
        return [entry.key for entry in entries]

    def is_shared_with(self, user_uid: str, key: str) -> bool:
        """True when a calendar is shared with a user, by a share of their own or with "anyone" when it reaches them
        (see ShareCalendar.get_user_or_anyone), whatever the rights it gives."""
        return self._share.get_user_or_anyone(user_uid, key) is not None

    def sees_by_name_or_anyone(self, user_uid: str, calendar: CalCalendar) -> bool:
        """True when a user sees a calendar (any level) through a share of their own or, failing that, the "anyone"
        one, whatever the scope of the request: the calendar of a resource found in the user sources of the domain of
        the user, whose "anyone" share applies whatever their mail domain."""
        entry: AclEntry | None = self._share.get_entry(user_uid, calendar.require_key)
        if entry is None:
            entry = self._share.get_entry(cs.ANYONE_TO_USER, calendar.require_key)
        return entry is not None and ShareCalendar.grants_view(entry.rights)

    def share_with_anyone(self, calendar: CalCalendar, rights: dict) -> None:
        """Grant rights on a calendar to "anyone" (<default>)."""
        self._share.add_permissions(cs.ANYONE_TO_USER, calendar.require_key, calendar.user_uid, rights)

    @staticmethod
    def check_owner(user: User, calendar: CalCalendar) -> None:
        """Raise ERROR_CALENDAR_ACCESS_DENIED unless the user owns the calendar: only its owner manages its shares."""
        if calendar.user_uid != user.uid:
            raise RequestException(error=err.ERROR_CALENDAR_ACCESS_DENIED)

    def get_shares(self, calendar: CalCalendar) -> list[AclEntry]:
        """Return the entries (one per user) granted on a calendar."""
        return self._share.get_permissions(calendar.require_key)

    def grant_full_shares(self, calendar: CalCalendar, target_uids: list[str]) -> list[AclEntry]:
        """Grant full modify rights on a calendar to each user, and return its entries.

        :raises RequestException: ERROR_SHARE_CANNOT_SHARE_WITH_SELF for the owner of the calendar
        """
        key: str = calendar.require_key
        for target_uid in target_uids:
            self._share.add_permissions(
                for_user=target_uid, on_key=key, owner=calendar.user_uid, rights=dict(FULL_MODIFY_RIGHTS)
            )
        return self._share.get_permissions(key)

    def upsert_shares(self, calendar: CalCalendar, users: list[dict]) -> list[AclEntry]:
        """Grant or update the rights of each user (``{"uid": ..., "rights": {...}}``) on a calendar, leaving the
        other shares untouched, and return its entries.

        :raises RequestException: ERROR_SHARE_CANNOT_SHARE_WITH_SELF for the owner of the calendar
        """
        key: str = calendar.require_key
        for entry in users:
            self._share.add_permissions(
                for_user=entry["uid"], on_key=key, owner=calendar.user_uid, rights=entry["rights"]
            )
        return self._share.get_permissions(key)

    def replace_shares(self, calendar: CalCalendar, users: list[dict]) -> list[AclEntry]:
        """Make the given rights the only shares of a calendar: a user left out loses their share (see
        upsert_shares).

        :raises RequestException: ERROR_SHARE_CANNOT_SHARE_WITH_SELF for the owner of the calendar
        """
        key: str = calendar.require_key
        new_uids: set[str] = {entry["uid"] for entry in users}
        for existing in self._share.get_permissions(key):
            if existing.to_user not in new_uids:
                self._share.remove_permissions(existing.to_user, key)
        return self.upsert_shares(calendar, users)

    def remove_all_shares(self, calendar: CalCalendar) -> list[str]:
        """Remove every share of a calendar and return the users that had one: "anyone" is no user, it has no
        subscription to clean up."""
        key: str = calendar.require_key
        shared_uids: list[str] = [
            entry.to_user for entry in self._share.get_permissions(key) if entry.to_user != cs.ANYONE_TO_USER
        ]
        self._share.remove_all_permissions_for_key(key)
        return shared_uids

    def populate_permissions(self, user: User, calendars: list[CalCalendar]) -> None:
        """Set on each calendar the permissions of the user, resolved from the owner of the calendar."""
        for calendar in calendars:
            calendar_user: CalendarUser = CalendarUser(user=user, owner=User(uid=calendar.user_uid))
            calendar.permissions = self.get_permissions(calendar, calendar_user)

    def can_view(self, permissions: CalendarPermissions) -> bool:
        """Return True if permissions let the user see at least one visibility class (VIEW)."""
        return self._any_level_at_least(permissions, CalendarShareLevel.VIEW_DATETIME)

    def check_permission(self, permissions: CalendarPermissions | None, action: CalendarPermissionAction,
                         event: CalEvent | None = None, calendar_user: CalendarUser | None = None) -> None:
        """Raise ERROR_CALENDAR_ACCESS_DENIED if the action is not allowed.

        VIEW, RESPOND and MODIFY need the level on the class of ``event`` (an event-level action), the best level of
        any class without one (a calendar-level action): an event the user sees masked is never answered nor written
        over. CREATE, DELETE and EDIT_CALENDAR check their calendar-wide flag; CREATE and DELETE also need the class of
        ``event`` seen whole (VIEW_ALL): the user creates no event it would see masked, and deletes none it sees so.

        MODIFY_IF_ORG is conditional: it satisfies a MODIFY check only when ``event`` and
        ``calendar_user`` are provided and the acting user is the event's ORGANIZER. Event-level
        callers (update event/task) pass both; calendar-level MODIFY checks (no event) are
        never satisfied by MODIFY_IF_ORG alone.

        ``permissions`` must have been resolved beforehand (get_permissions); a None here
        is a flow bug, not a denial.
        """
        if permissions is None:
            raise BugException("check_permission called before permissions were resolved")
        if action == CalendarPermissionAction.VIEW:
            if not self._level_at_least(permissions, CalendarShareLevel.VIEW_DATETIME, event):
                raise RequestException(error=err.ERROR_CALENDAR_ACCESS_DENIED)
        elif action == CalendarPermissionAction.RESPOND:
            if not self._level_at_least(permissions, CalendarShareLevel.RESPOND, event):
                raise RequestException(error=err.ERROR_CALENDAR_ACCESS_DENIED)
        elif action == CalendarPermissionAction.MODIFY:
            has_full_modify: bool = self._level_at_least(permissions, CalendarShareLevel.MODIFY, event)
            # MODIFY_IF_ORG only grants MODIFY with an event context where the acting user is the
            # organizer; without that context (calendar-level checks) it is never enough.
            has_conditional_modify: bool = (
                event is not None and calendar_user is not None
                and self._level_at_least(permissions, CalendarShareLevel.MODIFY_IF_ORG, event)
                and event.is_organized_by(calendar_user.user.mail)
            )
            if not has_full_modify and not has_conditional_modify:
                raise RequestException(error=err.ERROR_CALENDAR_ACCESS_DENIED)
        else:
            # The actions granted by a calendar-wide flag
            flags: dict[CalendarPermissionAction, bool] = {
                CalendarPermissionAction.CREATE: permissions.can_create,
                CalendarPermissionAction.DELETE: permissions.can_delete,
                CalendarPermissionAction.EDIT_CALENDAR: permissions.can_edit_calendar,
            }
            seen_whole: bool = (
                action == CalendarPermissionAction.EDIT_CALENDAR
                or event is None
                or permissions.level_for_visibility(event.visibility) >= CalendarShareLevel.VIEW_ALL
            )
            if not flags[action] or not seen_whole:
                raise RequestException(error=err.ERROR_CALENDAR_ACCESS_DENIED)

    def sanitize_events(self, events: list[CalEvent], permissions: CalendarPermissions) -> list[CalEvent]:
        """Mask event fields based on the user's permission level per visibility class.

        - NONE: event is excluded entirely
        - VIEW_DATETIME: only date_start, date_end, all_day visible; title replaced with "Busy"
        - VIEW_ALL and above: all fields visible
        """
        result: list[CalEvent] = []
        for event in events:
            level: CalendarShareLevel = permissions.level_for_visibility(event.visibility)
            if level == CalendarShareLevel.NONE:
                continue
            if level == CalendarShareLevel.VIEW_DATETIME:
                result.append(self._mask_event(event))
            else:
                result.append(event)
        return result

    def sanitize_listing(
        self, calendar_user: CalendarUser, items: list[CalEvent], calendars: dict[str, CalCalendar],
        drop_masked: bool = False,
    ) -> list[CalEvent]:
        """Apply per-calendar ACL masking to a flat, order-preserving list of events or tasks.

        Resolves each source calendar's permissions once (cached) and runs the sanitizer, hiding or
        masking entries the acting user may only partially see (a shared calendar granting
        VIEW_DATETIME only, etc.). Items whose calendar is not in ``calendars`` are passed through
        unchanged. Input order is preserved (sanitize is applied per item).

        With ``drop_masked``, entries that would be masked are left out instead: a text search
        matches the hidden fields, so returning a masked match would reveal what they contain.
        """
        if not items:
            return items
        permissions_cache: dict[str, CalendarPermissions] = {}
        result: list[CalEvent] = []
        for item in items:
            calendar_key: str | None = item.calendar_key
            calendar: CalCalendar | None = calendars.get(calendar_key) if calendar_key else None
            if calendar is None or calendar_key is None:
                result.append(item)
                continue
            if calendar_key not in permissions_cache:
                owner_calendar_user: CalendarUser = (
                    calendar_user if calendar.user_uid == calendar_user.owner.uid
                    else CalendarUser(user=calendar_user.user, owner=User(uid=calendar.user_uid))
                )
                permissions_cache[calendar_key] = self.get_permissions(calendar, owner_calendar_user)
            permissions: CalendarPermissions = permissions_cache[calendar_key]
            if drop_masked and permissions.level_for_visibility(item.visibility) == CalendarShareLevel.VIEW_DATETIME:
                continue
            result.extend(self.sanitize_events([item], permissions))
        return result

    @staticmethod
    def _mask_event(event: CalEvent) -> CalEvent:
        """Return a copy of the event with sensitive fields masked."""
        masked: CalEvent = dataclasses.replace(event)
        masked.title = _BUSY_TITLE
        masked.description = None
        masked.location = None
        masked.attendees = []
        masked.organizer = None
        masked.reminders = []
        masked.categories = []
        masked.attachments = []
        masked.files = []
        masked.conference_data = None
        masked.url = None
        masked.extra_properties = {}
        return masked

    @staticmethod
    def _cap_ics_permissions(permissions: CalendarPermissions) -> CalendarPermissions:
        """Cap permission levels at VIEW_ALL for ICS calendars (events are never writable)."""
        return CalendarPermissions(
            public_level=min(permissions.public_level, CalendarShareLevel.VIEW_ALL),
            confidential_level=min(permissions.confidential_level, CalendarShareLevel.VIEW_ALL),
            private_level=min(permissions.private_level, CalendarShareLevel.VIEW_ALL),
            can_create=False,
            can_delete=permissions.can_delete,
            can_edit_calendar=permissions.can_edit_calendar,
        )

    @staticmethod
    def _level_at_least(permissions: CalendarPermissions, minimum: CalendarShareLevel, event: CalEvent | None) -> bool:
        """Return True if the class of the event has a level >= minimum, any class without an event."""
        if event is None:
            return CalendarAclEngine._any_level_at_least(permissions, minimum)
        return permissions.level_for_visibility(event.visibility) >= minimum

    @staticmethod
    def _any_level_at_least(permissions: CalendarPermissions, minimum: CalendarShareLevel) -> bool:
        """Return True if any visibility class has a level >= minimum.

        CalendarShareLevel is an IntEnum ordered by capability:
        NONE(0) < VIEW_DATETIME(1) < VIEW_ALL(2) < RESPOND(3) < MODIFY_IF_ORG(4) < MODIFY(5)
        """
        return (permissions.public_level >= minimum
                or permissions.confidential_level >= minimum
                or permissions.private_level >= minimum)
