from __future__ import annotations

from typing import TYPE_CHECKING

from app.module.calendar.acl.CalendarAclEngine import CalendarAclEngine
from app.factory.share.RepositoryAcl import AclEntry
from app.auth.User import User

if TYPE_CHECKING:
    from app.module.calendar.calendar.CalendarProcessor import CalendarProcessor


class CalendarShareProcessor:
    """The shares of a calendar its owner grants."""

    def __init__(self, acl: CalendarAclEngine, calendars: CalendarProcessor) -> None:
        self._acl: CalendarAclEngine = acl
        self._calendars: CalendarProcessor = calendars

    def get_calendar_share(self, user: User, key: str) -> list[AclEntry]:
        """Return all ACL entries (one per user) granted on the calendar identified by key.

        The caller must be the owner of the calendar.
        """
        return self._acl.get_shares(self._calendars.require_owned_calendar(user, key).calendar)

    def grant_calendar_share(self, user: User, key: str, target_uids: list[str]) -> list[AclEntry]:
        """Grant full modify permissions on the calendar to one or several users.

        :param user: the acting user, must own the calendar.
        :param key: opaque key of the calendar to share.
        :param target_uids: uids to grant full modify permissions to.
        :raises RequestException: ERROR_CALENDAR_NOT_FOUND if the calendar does not exist;
            ERROR_CALENDAR_ACCESS_DENIED if user does not own it;
            ERROR_SHARE_CANNOT_SHARE_WITH_SELF if a target uid is the owner itself.
        """
        return self._acl.grant_full_shares(self._calendars.require_owned_calendar(user, key).calendar, target_uids)

    def patch_calendar_share(self, user: User, key: str, users: list[dict]) -> list[AclEntry]:
        """Grant or update rights for one or several users, leaving other existing shares untouched.

        :param user: the acting user, must own the calendar.
        :param key: opaque key of the calendar to share.
        :param users: list of ``{"uid": ..., "rights": {...}}`` entries to upsert.
        :raises RequestException: ERROR_CALENDAR_NOT_FOUND if the calendar does not exist;
            ERROR_CALENDAR_ACCESS_DENIED if user does not own it;
            ERROR_SHARE_CANNOT_SHARE_WITH_SELF if a target uid is the owner itself.
        """
        return self._acl.upsert_shares(self._calendars.require_owned_calendar(user, key).calendar, users)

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
        return self._acl.replace_shares(self._calendars.require_owned_calendar(user, key).calendar, users)
