from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from app.factory.share.RepositoryAcl import AclEntry
from app.factory.share.shareCalendar import FULL_MODIFY_RIGHTS, ShareCalendar
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.errors import ERROR_CALENDAR_ACCESS_DENIED, ERROR_SHARE_TARGET_USER_NOT_FOUND
from app.utils.exceptions import RequestException
from app.auth.User import User
from app.utils.logger.logger import logger_api
from app.utils import constants as cs
from app.interface.calendar.InterfaceApiCalendarBase import InterfaceApiCalendarBase

if TYPE_CHECKING:
    from app.module.calendar.source.CalendarSource import CalendarSource
    from app.utils.api.paginate_sort_filter import CollectionPaginateArgs, CustomPaginateResponse


class InterfaceApiCalendarCalendar(InterfaceApiCalendarBase):
    """Interface of the calendars of the REST API: the calendars of the user, their shares and the calendars shared
    with the user it subscribes to."""

    def get_all_calendars(self, source_type: str | None = None) -> tuple[dict[str, Any], int]:
        """List calendars for the current user, optionally filtered by source_type.

        Owned calendars plus the shared calendars the user subscribed to (folders.CALENDAR.SUBS).
        Shared calendars not subscribed to are only listed by GET /shared-calendars/{account_id}.
        """
        try:
            calendars: list[CalCalendar] = self.module.get_all_calendars(self.user)
            if source_type is not None:
                calendars = [c for c in calendars if c.source_type.value == source_type]
            serialized: list[dict[str, Any]] = self._calendars_serializer.serialize(calendars)
            # public_url is an API-level value (derived via url_for) injected after serialization;
            # the order matches since CalCalendarsSerializerList preserves the input order.
            for index, cal in enumerate(calendars):
                serialized[index]["public_url"] = self._public_url(cal.share_token)
            return create_api_base_response({"calendars": serialized, "total_count": len(calendars)})
        except RequestException as ex:
            logger_api.error("get_all_calendars failed for user %s: %s", self.user.uid, ex)
            return create_api_base_response(None, ex.error)

    def get_calendar(self, key: str) -> tuple[dict[str, Any], int]:
        """Get a single calendar by its key."""
        try:
            calendar: CalCalendar = self.module.get_displayed_calendar(self.user, key)
            cal_dict: dict[str, Any] = self._calendar_serializer.serialize(calendar)
            cal_dict["public_url"] = self._public_url(calendar.share_token)
            return create_api_base_response(cal_dict)
        except RequestException as ex:
            logger_api.error("get_calendar failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def create_calendar(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Create a new calendar.

        When the caller does not supply a timezone, the calendar inherits the user's own
        timezone (``SOGO_U_TIMEZONE``). This makes the calendar timezone a sensible default
        anchor for floating-time events imported later.
        """
        try:
            cal: CalCalendar = self._calendar_deserializer.deserialize(body)
            cal.source_type = CalendarSourceType.LOCAL
            if not body.get("timezone"):
                cal.timezone = self._user_timezone(self.user.uid)
            created: CalCalendar = self.module.create_calendar(self.user, cal)

            # Add the calendar key to the user's folders
            if created.key:
                self._user_module.add_folder_key(self.user.uid, "CALENDAR", created.key)

            return create_api_base_response(self._calendar_serializer.serialize(created), code=201)
        except RequestException as ex:
            logger_api.error("create_calendar failed for user %s: %s", self.user.uid, ex)
            return create_api_base_response(None, ex.error)

    def update_calendar(self, key: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Update an existing calendar.

        Only the owner changes the calendar row. On a calendar shared with the user, ``name`` and
        ``color`` are the user's own settings for it: ModuleUserProfile stores them in
        folders.CALENDAR.SUBS, the calendar row (seen by its owner and the other subscribers) is left
        untouched (see ModuleCalendar.split_personal_update). Its other fields are its owner's: sent unchanged, as by
        an edit form sending them all, they are no change; changing one is refused, never ignored. The row is written
        first, so that a refused update writes no personal setting either.
        """
        try:
            source: CalendarSource = self.module.get_calendar(self.user, key)
            owner_update, personal = self.module.split_personal_update(self.user, source.calendar, body)
            owner_fields: dict[str, Any] = {field: value for field, value in body.items() if field not in personal}
            if source.calendar.user_uid != self.user.uid and (
                self._calendar_deserializer.deserialize_with_update(source.calendar, owner_fields) != source.calendar
            ):
                raise RequestException(error=ERROR_CALENDAR_ACCESS_DENIED)
            updated: CalCalendar = source.calendar
            if owner_update:
                merged: CalCalendar = self._calendar_deserializer.deserialize_with_update(source.calendar, owner_update)
                updated = self.module.update_calendar(self.user, key, merged)
            if personal:
                self.user.profile.folders = self._user_module.update_folder_personal_settings(
                    self.user.uid, "CALENDAR", key, personal, owner_key="SUBS",
                )
            return create_api_base_response(self._calendar_serializer.serialize(self.module.with_personal_settings(self.user, updated)))
        except RequestException as ex:
            logger_api.error("update_calendar failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def delete_calendar(self, key: str) -> tuple[dict[str, Any], int]:
        """Delete a calendar."""
        try:
            shared_uids: list[str] = self.module.delete_calendar(self.user, key)
            self._remove_folder_subs_keys(shared_uids, key)
            return create_api_base_response(None)
        except RequestException as ex:
            logger_api.error("delete_calendar failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def get_shared_calendar_users(self, collection_param: CollectionPaginateArgs, search: str | None = None) -> CustomPaginateResponse:
        """List the users sharing at least one calendar with the user by name.

        The users sharing with "anyone" are not listed (it would take one check per owner): their calendars are
        listed per owner (get_shared_calendars_of).

        Each user is ``{"mail", "username"}``: ``username`` is the owner's complete name (US_FIELD_CN)
        resolved through the user sources - which is why the search and the pagination happen here and
        not in ModuleCalendar: the architecture rule forbids the calendar module calling the user source module.
        ``search`` keeps the users whose mail or username contains it (case-insensitive).
        The list is sorted (username, mail) so the pages are stable; the total count goes to
        the X-Pagination header.

        :return: A tuple (total_count, API response dict, status code).
        """
        try:
            owners: set[str] = {cal.user_uid for cal in self.module.get_shared_calendars(self.user)}
            users: list[dict[str, str]] = [{"mail": owner, "username": self._owner_username(owner)} for owner in owners]
            if search:
                needle: str = search.strip().casefold()
                users = [u for u in users if needle in u["mail"].casefold() or needle in u["username"].casefold()]
            users.sort(key=lambda u: (u["username"].casefold(), u["mail"].casefold()))
            page: list[dict[str, str]] = users[collection_param.first_item:collection_param.last_item + 1]
            return len(users), *create_api_base_response({"users": page})
        except RequestException as ex:
            logger_api.error("get_shared_calendar_users failed for user %s: %s", self.user.uid, ex)
            return 0, *create_api_base_response(None, ex.error)

    def get_shared_calendars_of(self, account_id: str) -> tuple[dict[str, Any], int]:
        """List every calendar account_id shares with the user, with its subscription state.

        Each calendar gets ``username``, the owner's complete name (US_FIELD_CN). account_id is the owner's uid as
        found in the address book (exact). The calendars shared with "anyone" are listed when they reach the user
        (one check of the owner, see Share.get_shared_by); an owner sharing nothing with the user gives an empty list.
        The list is sorted by calendar name.
        """
        try:
            calendars: list[CalCalendar] = self.module.get_shared_calendars(self.user, account_id)
            serialized: list[dict[str, Any]] = self._calendars_serializer.serialize(calendars)
            for cal_dict in serialized:
                cal_dict["username"] = self._owner_username(cal_dict["owner"])
            serialized.sort(key=lambda c: (c["name"] or "").casefold())
            return create_api_base_response({"calendars": serialized})
        except RequestException as ex:
            logger_api.error("get_shared_calendars_of failed for user %s account %s: %s", self.user.uid, account_id, ex)
            return create_api_base_response(None, ex.error)

    def _owner_username(self, owner_uid: str) -> str:
        """Return the owner's complete name (US_FIELD_CN) from the user sources, "" when no source knows them."""
        owner: User = self._resolve_share_target(owner_uid)
        return owner.cn if owner.user_class == cs.USER_CLASS_USER else ""

    def set_calendar_subscription(self, key: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Subscribe to, or unsubscribe from, a shared calendar according to ``body["subscribe"]``.

        ModuleCalendar checks the right, ModuleUserProfile owns folders.CALENDAR.SUBS.
        Subscribing requires VIEW and stores ``{"display": true, "name": <calendar name>}``; an existing
        subscription keeps its display toggle and the user's own name and color.
        Unsubscribing has no access check, so a subscription whose share was revoked can still
        be cleaned up. Neither touches the ACL: a subscription grants nothing.

        :return: API envelope with the calendar and ``subscribed: true`` on subscribe, or
            ``{"key", "subscribed": false}`` on unsubscribe (the calendar may no longer be visible).
        """
        try:
            if not body["subscribe"]:
                self._user_module.remove_folder_key(self.user.uid, "CALENDAR", key, owner_key="SUBS")
                return create_api_base_response({"key": key, "subscribed": False})
            calendar: CalCalendar = self.module.require_subscribable(self.user, key)
            self._user_module.add_folder_key(self.user.uid, "CALENDAR", key, owner_key="SUBS", keep_existing=True,
                                             value={"display": True, "name": calendar.name})
            return create_api_base_response(self._calendar_serializer.serialize(self.module.with_personal_settings(self.user, calendar)))
        except RequestException as ex:
            logger_api.error("set_calendar_subscription failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def get_calendar_share(self, key: str) -> tuple[dict[str, Any], int]:
        """Get all user permissions for a calendar.
        
        :param key: Calendar key.
        :return: API envelope with list of users and their permission levels.
        """
        try:
            entries: list[AclEntry] = self.module.get_calendar_share(self.user, key)
            return create_api_base_response(self._serialize_share_entries(entries))
        except RequestException as ex:
            logger_api.error("get_calendar_share failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def patch_calendar_share(self, key: str, body: list[dict[str, Any]]) -> tuple[dict[str, Any], int]:
        """Partially update user permissions for a calendar.

        Only the users specified in the request body are modified.
        Other existing permissions remain unchanged.

        :param key: Calendar key.
        :param body: List of users (uid and rights) to update.
        :return: API envelope with updated user permissions.
        """
        try:
            users: list[dict[str, Any]] = [self._share_user(entry) for entry in body]
            entries: list[AclEntry] = self.module.patch_calendar_share(self.user, key, users)
            self._grant_folder_subs_keys(users, key)
            return create_api_base_response(self._serialize_share_entries(entries))
        except RequestException as ex:
            logger_api.error("patch_calendar_share failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def put_calendar_share(self, key: str, body: list[dict[str, Any]]) -> tuple[dict[str, Any], int]:
        """Replace all user permissions for a calendar.

        All existing permissions are replaced by the users specified in the request body.

        :param key: Calendar key.
        :param body: List of users (uid and rights) that becomes the full set of shares.
        :return: API envelope with new user permissions.
        """
        try:
            previous_uids: set[str] = {entry.to_user for entry in self.module.get_calendar_share(self.user, key)}
            users: list[dict[str, Any]] = [self._share_user(entry) for entry in body]
            entries: list[AclEntry] = self.module.put_calendar_share(self.user, key, users)
            new_uids: set[str] = {u["uid"] for u in users}
            self._grant_folder_subs_keys(users, key)
            self._remove_folder_subs_keys(previous_uids - new_uids, key)
            return create_api_base_response(self._serialize_share_entries(entries))
        except RequestException as ex:
            logger_api.error("put_calendar_share failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def post_calendar_share(self, key: str, body: list[dict[str, Any]]) -> tuple[dict[str, Any], int]:
        """Grant full modify permissions to one or several users.

        :param key: Calendar key.
        :param body: List of users (UIDs) to grant full permissions to.
        :return: API envelope with updated user permissions.
        """
        try:
            users: list[dict[str, Any]] = [self._share_user(entry, FULL_MODIFY_RIGHTS) for entry in body]
            entries: list[AclEntry] = self.module.grant_calendar_share(self.user, key, [u["uid"] for u in users])
            self._grant_folder_subs_keys(users, key)
            return create_api_base_response(self._serialize_share_entries(entries))
        except RequestException as ex:
            logger_api.error("post_calendar_share failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def _share_user(self, entry: dict[str, Any], rights: dict[str, Any] | None = None) -> dict[str, Any]:
        """Build the ``{"uid", "rights", "subscribe"}`` share entry from a request body item.

        ``rights`` overrides the body's rights (POST always grants full modify, whatever is sent).
        """
        return {
            "uid": self._resolve_to_user(entry),
            "rights": rights if rights is not None else entry["rights"],
            "subscribe": bool(entry.get("subscribe", False)),
        }

    def _resolve_to_user(self, entry: dict[str, Any]) -> str:
        """Resolve the ACL to_user for a share entry.

        A "anyone" user_class always collapses to the SOGo pseudo-user "<default>" in
        sogo6_acl.to_user, regardless of whatever uid the caller may have supplied. Any other
        uid is looked up in the user sources right away (raising ERROR_SHARE_TARGET_USER_NOT_FOUND
        when no source knows it), so the serialization of the response reuses the result.
        """
        if entry.get("user_class") == cs.USER_CLASS_ANY:
            return cs.ANYONE_TO_USER
        target: User = self._resolve_share_target(entry["uid"])
        if target.user_class != cs.USER_CLASS_USER:
            # Reject before any sogo6_acl write: an unknown uid must never be granted rights.
            raise RequestException(error=ERROR_SHARE_TARGET_USER_NOT_FOUND)
        return target.uid

    def _resolve_share_target(self, to_user: str) -> User:
        """Look up an ACL to_user in the user sources, memoized for the whole request.

        The returned User carries its user_class: USER when a user source knows it, ANON otherwise.
        """
        target: User | None = self._share_targets.get(to_user)
        if target is None:
            target = User(uid=to_user)
            self._user_source_module.get_contact_info_for_user(self.user, target)
            # source_id is only set by the user source when the uid was found.
            target.user_class = cs.USER_CLASS_USER if target.source_id else cs.USER_CLASS_ANON
            self._share_targets[to_user] = target
        return target

    def _grant_folder_subs_keys(self, users: Iterable[dict[str, Any]], key: str) -> None:
        """Subscribe the share targets the owner asked to subscribe (``"subscribe": true``).

        A share only offers the calendar: the recipient subscribes on their own through
        PUT /shared-calendars/{key} ({"subscribe": 1}). The owner may still force it
        per user, as SOGo's "subscribe user" does - but never for the "anyone" pseudo-user (it has no folders, and
        subscribing a whole domain is not the owner's call), nor for rights showing nothing.
        The subscription starts with the calendar's current name, which each subscriber may then rename;
        an existing subscription is left untouched so its display toggle and personal name are kept.
        """
        targets: list[str] = [
            user["uid"] for user in users
            if user["subscribe"] and user["uid"] != cs.ANYONE_TO_USER and ShareCalendar.grants_view(user["rights"])
        ]
        if not targets:
            return
        name: str = self.module.get_calendar(self.user, key).calendar.name
        for target_uid in targets:
            self._user_module.add_folder_key(target_uid, "CALENDAR", key, owner_key="SUBS", keep_existing=True,
                                             value={"display": True, "name": name})

    def _remove_folder_subs_keys(self, uids: Iterable[str], key: str) -> None:
        """Unsubscribe the given users from a calendar they lost access to (folders.CALENDAR.SUBS).

        Best-effort: the share is already gone, and a subscription without its share grants nothing.
        The "anyone" pseudo-user has no folders, and a user who never logged in has no profile yet.
        """
        for uid in uids:
            if uid == cs.ANYONE_TO_USER:
                continue
            try:
                self._user_module.remove_folder_key(uid, "CALENDAR", key, owner_key="SUBS")
            except RequestException as ex:
                logger_api.warning("Could not unsubscribe user %s from calendar %s: %s", uid, key, ex)

    def _serialize_share_entries(self, entries: list[AclEntry]) -> list[dict[str, Any]]:
        """Resolve each ACL entry's to_user into the API's CalendarShareUserSchema shape.

        A to_user not known by any user source is still returned (user_class ANON) so the caller
        can see the raw grant instead of silently losing it. The "<default>" pseudo to_user is
        the "anyone" share and is never resolved through the user source.
        """
        result: list[dict[str, Any]] = []
        for entry in entries:
            if entry.to_user == cs.ANYONE_TO_USER:
                result.append({
                    "c_email": "",
                    "uid": "",
                    "user_class": cs.USER_CLASS_ANY,
                    "rights": entry.rights,
                })
                continue
            target: User = self._resolve_share_target(entry.to_user)
            result.append({
                "c_email": target.uid, #TODO provisoire pour l'UI, target.mail if not target.anonymous else "", #TODO : return empty string for unknown users?
                "uid": entry.to_user,
                "user_class": target.user_class,
                "rights": entry.rights,
            })
        return result
