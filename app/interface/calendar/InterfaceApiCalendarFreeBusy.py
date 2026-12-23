from __future__ import annotations

from datetime import datetime
from typing import Any

from app.config.settings.UserSettings import UserCalendarGeneralSettings
from app.module.calendar.freebusy.FreeBusyEngine import FreeBusyPrefs
from app.module.calendar.model.CalFreeBusyRequest import CalFreeBusyRequest
from app.module.calendar.model.CalFreeBusyResult import CalFreeBusyResult
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.exceptions import RequestException
from app.utils.strings import lower_addresses
from app.auth.User import User
from app.utils.logger.logger import logger_api
from app.interface.calendar.InterfaceApiCalendarBase import InterfaceApiCalendarBase


class InterfaceApiCalendarFreeBusy(InterfaceApiCalendarBase):
    """Interface of the free/busy of the REST API."""

    def get_freebusy(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Compute free/busy periods for a list of target users and return them as JSON.

        :param body: Validated request body with ``target_uids`` (list of user UIDs), ``start`` and ``end`` datetimes.
        :type body: dict
        :return: API envelope with free/busy periods keyed by UID, plus HTTP status code: 400 with
            ERROR_CALENDAR_FREEBUSY_TOO_MANY_ATTENDEES for more than MAX_FREEBUSY_ATTENDEES targets.
        :rtype: tuple[dict, int]
        """
        try:
            target_uids: list[str] = body["target_uids"]
            start: datetime = body["start"]
            end: datetime = body["end"]
            CalFreeBusyRequest(start=start, end=end, attendees=target_uids).validate()
            periods_by_uid = self._compute_freebusy(target_uids, start, end)
            result = CalFreeBusyResult(periods_by_uid=periods_by_uid, start=start, end=end)
            return create_api_base_response(self._freebusy_serializer.serialize(result))
        except RequestException as ex:
            logger_api.error("get_freebusy failed for user %s: %s", self.user.uid, ex)
            return create_api_base_response(None, ex.error)

    def _load_freebusy_prefs(self, target_uid: str) -> FreeBusyPrefs:
        """Load FreeBusy preferences for target_uid from user settings."""
        raw_cal: dict = self._user_module.get_partial_user_preferences(target_uid, UserCalendarGeneralSettings.subparent.lower())
        cal_prefs: dict = raw_cal.get(UserCalendarGeneralSettings.subparent, {})
        return FreeBusyPrefs(
            busy_off_hours=cal_prefs.get("SOGO_U_BUSY_OFF_HOURS", False),
            workday_start=cal_prefs.get("SOGO_U_WORKDAY_START_TIME", "09:00"),
            workday_end=cal_prefs.get("SOGO_U_WORKDAY_END_TIME", "18:00"),
            timezone=self._user_timezone(target_uid),
        )

    def _target_addresses(self, uid: str) -> frozenset[str]:
        """Return the addresses of the account of uid in lowercase, found in the user sources, the user's own for its
        uid: none for an account they do not know."""
        target: User = self.user
        if uid != self.user.uid:
            target = User(uid=uid)
            self._user_source_module.get_contact_info_for_user(self.user, target)
            # source_id is only set by the user source when the uid was found
            if not target.source_id:
                return frozenset()
        return lower_addresses(target.mail, *target.extra_mail)

    def _compute_freebusy(self, target_uids: list[str], start: datetime, end: datetime) -> dict:
        """Compute free/busy periods for each uid and return a dict keyed by uid."""
        periods_by_uid = {}
        for uid in target_uids:
            periods_by_uid[uid] = self.module.get_freebusy(
                uid, start=start, end=end, prefs=self._load_freebusy_prefs(uid), addresses=self._target_addresses(uid)
            )
        return periods_by_uid
