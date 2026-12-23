"""Busy time of the calendar interface of the DAV server (see InterfaceDavCalendar)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from app.auth.User import User
from app.config.settings.UserSettings import UserCalendarGeneralSettings, UserGeneralSettings
from app.manager.dav.protocol.DavProtocolConst import (
    SCHEDULE_STATUS_INVALID_USER, SCHEDULE_STATUS_SUCCESS, SCHEDULE_STATUS_UNAVAILABLE,
)
from app.manager.dav.protocol.model.DavScheduleRecipient import DavScheduleRecipient
from app.manager.dav.protocol.model.DavScheduleResponse import DavScheduleResponse
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.module.calendar.CalendarConst import MAX_FREEBUSY_DAYS
from app.module.calendar.freebusy.FreeBusyEngine import FreeBusyPrefs
from app.module.calendar.model.CalFreeBusyResult import CalFreeBusyResult
from app.module.calendar.serializer.CalFreeBusyPublicationSerializerIcal import CalFreeBusyPublicationSerializerIcal
from app.module.calendar.serializer.CalFreeBusyRequestDeserializerIcal import CalFreeBusyRequestDeserializerIcal
from app.module.calendar.serializer.CalFreeBusyResultSerializerIcal import CalFreeBusyResultSerializerIcal
from app.utils import errors as err
from app.utils.datetime.DateTimeUtils import to_utc
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_dav
from app.utils.strings import get_domain_from_mail, lower_addresses
from app.interface.calendar.InterfaceDavCalendarBase import InterfaceDavCalendarBase

if TYPE_CHECKING:
    from app.module.calendar.model.CalCalendar import CalCalendar
    from app.module.calendar.model.CalFreeBusyPeriod import CalFreeBusyPeriod
    from app.module.calendar.model.CalFreeBusyRequest import CalFreeBusyRequest


class InterfaceDavCalendarFreeBusy(InterfaceDavCalendarBase):
    """Busy time of the calendar interface of the DAV server: the free-busy-query of a calendar (RFC 4791
    section 7.10), the busy time the scheduling outbox answers (RFC 6638 section 5) and the one of an address
    (freebusy.ifb)."""

    def get_freebusy_ics(self, calendar_name: str, start: datetime | None, end: datetime | None, objects: bool) -> str:
        """
        Return the VCALENDAR of the busy time of a calendar over a time range (RFC 4791 section 7.10): its events as
        the free/busy of the calendar module counts them, without the working hours.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param start: The start of the time range, None for an open one
        :type start: datetime | None
        :param end: The end of the time range, None for an open one
        :type end: datetime | None
        :param objects: False to target the calendar alone (Depth 0): no busy time
        :type objects: bool
        :raises RequestException: ERROR_CALENDAR_FREEBUSY_DATE_RANGE_TOO_LARGE for a range longer than
            MAX_FREEBUSY_DAYS, open ones included, ERROR_DAV_RESOURCE_NOT_FOUND for an unknown calendar
        :return: The VCALENDAR holding one VFREEBUSY
        :rtype: str
        """
        if start is None or end is None:
            # Longer than the free/busy of the calendar module accepts
            raise RequestException(error=err.ERROR_CALENDAR_FREEBUSY_DATE_RANGE_TOO_LARGE)
        calendar: CalCalendar = self._require_calendar(calendar_name)
        periods: list[CalFreeBusyPeriod] = []
        if objects:
            periods = self.module.get_freebusy(
                calendar.user_uid, start=start, end=end, prefs=FreeBusyPrefs(), calendar_key=calendar.require_key
            )
        return self._free_busy_serializer.serialize(
            CalFreeBusyResult(periods_by_uid={calendar.user_uid: periods}, start=start, end=end)
        )

    def get_busy_times(self, text: str) -> DavScheduleResponse:
        """
        Answer a busy time request posted to the scheduling outbox of the user (RFC 6638 section 5): the busy time of
        each calendar user asked, once per address, in the order of the request, over at most MAX_FREEBUSY_DAYS. A
        calendar user is the user itself, or an account of the user sources holding the address or whose login it
        is, with at least a calendar: anyone else, or an address that is not a mailto, is an invalid calendar user.
        The busy time of an account follows its own preferences and its own addresses (ModuleCalendar.get_freebusy).

        :param text: The VCALENDAR of the request, a VFREEBUSY of METHOD REQUEST
        :type text: str
        :raises RequestException: ERROR_CALENDAR_FREEBUSY_INVALID_REQUEST for a request that is not a VFREEBUSY
            REQUEST with an organizer, attendees and a range ending after its start,
            ERROR_DAV_ORGANIZER_NOT_OUTBOX_OWNER for an organizer that is not an address of the user,
            ERROR_CALENDAR_FREEBUSY_TOO_MANY_ATTENDEES for more than MAX_FREEBUSY_ATTENDEES, before any lookup
        :return: The scheduling status of each calendar user asked, with its busy time when there is one
        :rtype: DavScheduleResponse
        """
        request: CalFreeBusyRequest = CalFreeBusyRequestDeserializerIcal().deserialize(text)
        request.validate()
        if request.organizer is None or request.end <= request.start:
            raise RequestException(error=err.ERROR_CALENDAR_FREEBUSY_INVALID_REQUEST)
        own_addresses: frozenset[str] = lower_addresses(self.user.mail, *self.user.extra_mail)
        if request.organizer.lower() not in own_addresses:
            raise RequestException(error=err.ERROR_DAV_ORGANIZER_NOT_OUTBOX_OWNER)
        end: datetime = min(request.end, request.start + timedelta(days=MAX_FREEBUSY_DAYS))
        user_sources: ModuleUserSource | None = None
        recipients: list[DavScheduleRecipient] = []
        asked: set[str] = set()
        for address in request.attendees:
            if address.lower() in asked:
                continue
            asked.add(address.lower())
            if ":" in address:
                # Another scheme than mailto, which the deserializer removes
                recipients.append(DavScheduleRecipient(address=address, status=SCHEDULE_STATUS_INVALID_USER))
                continue
            account: tuple[str, frozenset[str], str] | None = (self.user.uid, own_addresses, self.user.mail)
            if address.lower() not in own_addresses:
                if user_sources is None:
                    user_sources = ModuleUserSource.init_from_domain_settings(self._user_domain_settings)
                account = self._account_of(user_sources=user_sources, address=address)
            recipients.append(
                self._busy_time(
                    address=address, account=account, organizer=request.organizer, start=request.start, end=end
                )
            )
        return DavScheduleResponse(recipients=tuple(recipients))

    def get_account_freebusy_ics(self, address: str) -> str:
        """Return the busy time of the account holding an address, or whose login it is, as the VCALENDAR of one
        VFREEBUSY that Outlook reads at its Internet free/busy address (freebusy.ifb, as SOGo 5 served it): from the
        start of the current day in UTC over MAX_FREEBUSY_DAYS, with the preferences and the addresses of the account
        (ModuleCalendar.get_freebusy). Any user reads the busy time of an account of the server, as through its
        scheduling outbox (see get_busy_times), and so does the anonymous user of a domain opening its public access
        (see DavPublicHandler): it holds no address, the account is found in the user sources of its domain. The
        VFREEBUSY names the account by its address (CalFreeBusyPublicationSerializerIcal).

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an address of no account or of an account without
            calendar, without saying which
        """
        own_addresses: frozenset[str] = lower_addresses(self.user.mail, *self.user.extra_mail)
        account: tuple[str, frozenset[str], str] | None = (
            (self.user.uid, own_addresses, self.user.mail)
            if address.lower() in own_addresses or address.lower() == self.user.uid.lower()
            else self._account_of(
                user_sources=ModuleUserSource.init_from_domain_settings(self._user_domain_settings), address=address
            )
        )
        if account is None or not self.module.get_all_owned_calendars(User(uid=account[0])):
            raise RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND)
        uid, addresses, mail = account
        start: datetime = to_utc(datetime.now(timezone.utc).date())
        end: datetime = start + timedelta(days=MAX_FREEBUSY_DAYS)
        periods: list[CalFreeBusyPeriod] = self.module.get_freebusy(
            uid, start=start, end=end, prefs=self._freebusy_prefs(uid), addresses=addresses
        )
        return CalFreeBusyPublicationSerializerIcal(organizer=mail).serialize(
            CalFreeBusyResult(periods_by_uid={uid: periods}, start=start, end=end)
        )

    def _account_of(self, user_sources: ModuleUserSource, address: str) -> tuple[str, frozenset[str], str] | None:
        """Return the uid, the addresses in lowercase and the address of the account of the user sources holding an
        address, or whose login it is, whatever its case, or None. The anonymous user of a domain (see
        DavPublicHandler) only finds the accounts of that domain, the domain of their address: an alias in it does not
        open an account of another domain."""
        for entry in user_sources.search_for_all_us(search=address, user=self.user):
            addresses: frozenset[str] = lower_addresses(*entry["emails"])
            mail: str = next(iter(entry["emails"]), "")
            if self.user.anonymous and (get_domain_from_mail(mail) or "").lower() != self.user.domain.lower():
                continue
            if address.lower() in addresses or address.lower() == entry["uid"].lower():
                return entry["uid"], addresses, mail
        return None

    def _busy_time(
        self,
        *,
        address: str,
        account: tuple[str, frozenset[str], str] | None,
        organizer: str,
        start: datetime,
        end: datetime,
    ) -> DavScheduleRecipient:
        """Return the answer of a busy time request for the account found for an address: invalid for no account or
        an account without calendar, unavailable when the calendar module fails for it."""
        href: str = f"mailto:{address}"
        if account is None or not self.module.get_all_owned_calendars(User(uid=account[0])):
            return DavScheduleRecipient(address=href, status=SCHEDULE_STATUS_INVALID_USER)
        uid, addresses, _ = account
        try:
            periods: list[CalFreeBusyPeriod] = self.module.get_freebusy(
                uid, start=start, end=end, prefs=self._freebusy_prefs(uid), addresses=addresses
            )
        except RequestException as ex:
            logger_dav.warning("Busy time of %s not computed: %s %s", uid, ex.error.c, ex.error.m)
            return DavScheduleRecipient(address=href, status=SCHEDULE_STATUS_UNAVAILABLE)
        calendar_data: str = CalFreeBusyResultSerializerIcal(organizer_uid=organizer).serialize(
            CalFreeBusyResult(periods_by_uid={address: periods}, start=start, end=end)
        )
        return DavScheduleRecipient(address=href, status=SCHEDULE_STATUS_SUCCESS, calendar_data=calendar_data)

    def _freebusy_prefs(self, uid: str) -> FreeBusyPrefs:
        """Return the free/busy preferences of a user, read in its own preferences: its working hours, whether the
        time out of them is busy, and its time zone."""
        general: dict = self._user_module.get_partial_user_preferences(uid, UserGeneralSettings.subparent.lower())
        calendar: dict = self._user_module.get_partial_user_preferences(
            uid, UserCalendarGeneralSettings.subparent.lower()
        )
        calendar_prefs: dict = calendar.get(UserCalendarGeneralSettings.subparent, {})
        return FreeBusyPrefs(
            busy_off_hours=calendar_prefs.get("SOGO_U_BUSY_OFF_HOURS", False),
            workday_start=calendar_prefs.get("SOGO_U_WORKDAY_START_TIME", "09:00"),
            workday_end=calendar_prefs.get("SOGO_U_WORKDAY_END_TIME", "18:00"),
            timezone=general.get(UserGeneralSettings.subparent, {}).get("SOGO_U_TIMEZONE", "UTC"),
        )
