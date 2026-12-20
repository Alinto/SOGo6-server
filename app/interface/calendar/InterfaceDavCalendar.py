"""Calendar interface of the DAV server.

Like ``InterfaceAgentCalendar``: no Flask context, no HTTP response formatting. The ``RequestException`` of the
module goes up to the DAV dispatcher, which answers its HTTP status.
"""

from __future__ import annotations  # pylint: disable=too-many-lines

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from app.auth.User import User
from app.config.settings.DomainSettings import (
    CalendarContactSettings,
    CalendarContactSettingsObj,
    MailSettings,
    MailSettingsObj,
)
from app.config.settings.UserSettings import UserCalendarGeneralSettings, UserGeneralSettings
from app.manager.cache.CacheLock import CacheLock
from app.manager.dav.protocol.DavPropertyException import DavPropertyException
from app.manager.dav.protocol.DavProtocolConst import (
    SCHEDULE_STATUS_INVALID_USER,
    SCHEDULE_STATUS_SUCCESS,
    SCHEDULE_STATUS_UNAVAILABLE,
)
from app.manager.dav.protocol.model.DavFile import DavFile
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavScheduleRecipient import DavScheduleRecipient
from app.manager.dav.protocol.model.DavScheduleResponse import DavScheduleResponse
from app.manager.dav.protocol.model.enums.DavComponent import DavComponent
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.module.calendar.CalendarConst import CALENDAR_EVENT_LOCK_PREFIX, MAX_FREEBUSY_DAYS
from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.module.calendar.freebusy.FreeBusyEngine import FreeBusyPrefs
from app.module.calendar.imip.ImipBuilder import ImipBuilder
from app.module.calendar.imip.ImipSender import ImipSender
from app.module.calendar.model.CalFreeBusyResult import CalFreeBusyResult
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.serializer.CalCalendarTimezoneDeserializerIcal import CalCalendarTimezoneDeserializerIcal
from app.module.calendar.serializer.CalEventDeserializerIcal import CalEventDeserializerIcal
from app.module.calendar.serializer.CalEventFileSerializerIcal import CalEventFileSerializerIcal
from app.module.calendar.serializer.CalEventSerializerIcal import CalEventSerializerIcal
from app.module.calendar.serializer.CalEventsDeserializerIcal import CalEventsDeserializerIcal
from app.module.calendar.serializer.CalEventsSerializerIcal import CalEventsSerializerIcal
from app.module.calendar.serializer.CalFreeBusyPeriodsSerializerIcal import CalFreeBusyPeriodsSerializerIcal
from app.module.calendar.serializer.CalFreeBusyPublicationSerializerIcal import CalFreeBusyPublicationSerializerIcal
from app.module.calendar.serializer.CalFreeBusyRequestDeserializerIcal import CalFreeBusyRequestDeserializerIcal
from app.module.calendar.serializer.CalFreeBusyResultSerializerIcal import CalFreeBusyResultSerializerIcal
from app.module.calendar.serializer.CalObjectDeserializerIcal import CalObjectDeserializerIcal
from app.module.calendar.serializer.CalObjectInstancesSerializerIcal import CalObjectInstancesSerializerIcal
from app.module.calendar.serializer.CalObjectSerializerIcal import CalObjectSerializerIcal
from app.module.mail.ModuleMailOutgoing import ModuleMailOutgoing
from app.module.user.ModuleUserProfile import ModuleUserProfile
from app.utils import errors as err
from app.utils.datetime.DateTimeUtils import to_utc
from app.utils.exceptions import BugException, RequestException
from app.utils.logger.logger import logger_dav
from app.utils.strings import get_domain_from_mail, lower_addresses, sogo5_identifier

if TYPE_CHECKING:
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.manager.cache.ClientRedis import ClientRedis
    from app.manager.dav.protocol.model.CalendarFilter import CalendarFilter
    from app.manager.dav.protocol.model.DavName import DavName
    from app.module.calendar.model.CalAttendee import CalAttendee
    from app.module.calendar.model.CalCalendar import CalCalendar
    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.model.CalEventFile import CalEventFile
    from app.module.calendar.imip.ImipMessage import ImipMessage
    from app.module.calendar.model.CalFreeBusyPeriod import CalFreeBusyPeriod
    from app.module.calendar.model.CalFreeBusyRequest import CalFreeBusyRequest
    from app.utils.serializer.Deserializer import Deserializer
    from app.utils.serializer.Serializer import Serializer


class InterfaceDavCalendar:  # pylint: disable=too-many-instance-attributes
    """Calendars of the user of a DAV request and their events, as the properties of their resources.

    An event here is a calendar object (RFC 4791 section 4.1): the components of one UID as the calendar module stores
    them, a recurring master with its detached occurrences, a single event or a task. Its name in the path is the name
    of its object, shared by its components (CalEvent.object_name): the one its client gave it when creating it
    (RFC 4791 section 5.3.2), or its UID followed by ".ics". The interface lives for one request: what it reads is
    kept until the end of the request.
    """

    # Types of a filter
    _COMPONENTS: dict[DavComponent | None, ComponentType] = {
        DavComponent.VEVENT: ComponentType.EVENT,
        DavComponent.VTODO: ComponentType.TASK,
    }

    def __init__(
        self,
        process_setting: ProcessSetting,
        user: User,
        user_domain_settings: dict,
        cache: ClientRedis,
        calendar_serializer: Serializer[CalCalendar, DavProps],
        calendar_deserializer: Deserializer[DavProps, CalCalendar],
        events_serializer: Serializer[list[CalEvent], DavProps],
        default_calendar_name: str,
    ) -> None:
        """The choices of the DAV server are given by DavResourceResolver, so that the interface does not depend on
        it. ``user_domain_settings`` are the settings of the user and its domain, as for the REST API: the outgoing
        mails of the iMIP messages, the preferences of the user. ``calendar_serializer`` converts a calendar into the
        properties of its collection (CalCalendarSerializerDavProps), ``calendar_deserializer`` applies to it the
        properties a PROPPATCH sets and removes (CalCalendarDeserializerDavProps), ``events_serializer`` converts the
        components of an event into the properties of its resource (CalEventsSerializerDavProps),
        ``default_calendar_name`` is the name of the default calendar in the paths. This class serves the clients that
        write the iCalendar of the RFCs; the client of a vendor that does not is served by its subclass, which
        DavResourceResolver builds (see InterfaceDavCalendarApple, InterfaceDavCalendarOutlook,
        InterfaceDavCalendarThunderbird).
        """
        self.user: User = user
        self.module: ModuleCalendar = ModuleCalendar(process_setting, cache=cache)
        self._cache: ClientRedis = cache
        self._mail_outgoing: ModuleMailOutgoing = ModuleMailOutgoing(
            user, MailSettingsObj(user_domain_settings[MailSettings.subparent]), process_setting
        )
        self._user_module: ModuleUserProfile = ModuleUserProfile(process_setting, user_domain_settings)
        # The user sources are read only to find the calendar users of a busy time request
        self._user_domain_settings: dict = user_domain_settings
        self._calendar_settings: CalendarContactSettingsObj = CalendarContactSettingsObj(
            user_domain_settings[CalendarContactSettings.subparent]
        )
        self._schedules: bool | None = None
        # The acting user and the owner of the calendars, by owner: the user on its own calendars, and on the calendar
        # of another user, that user, read once in the request (see _calendar_user_for)
        self._calendar_users: dict[str, CalendarUser] = {user.uid: CalendarUser(user=user, owner=user)}
        self._calendar_serializer: Serializer[CalCalendar, DavProps] = calendar_serializer
        self._calendar_deserializer: Deserializer[DavProps, CalCalendar] = calendar_deserializer
        self._events_serializer: Serializer[list[CalEvent], DavProps] = events_serializer
        self._timezone_deserializer: CalCalendarTimezoneDeserializerIcal = CalCalendarTimezoneDeserializerIcal()
        self._free_busy_serializer: CalFreeBusyPeriodsSerializerIcal = CalFreeBusyPeriodsSerializerIcal()
        # Not CalCalendarSerializerIcal, which writes a whole calendar: its header, its METHOD, forbidden in a calendar
        # object (RFC 4791 section 4.1), and the time of writing as DTSTAMP, which would change the content of an
        # object while its entity tag stays the same
        self._ics_serializer: CalObjectSerializerIcal = CalObjectSerializerIcal(
            CalEventsSerializerIcal(CalEventSerializerIcal())
        )
        self._default_calendar_name: str = default_calendar_name
        # The calendars the user owns, the ones of the home (see get_all_calendars), then the ones shared with the user
        # it does not list, each read once and only when needed
        self._owned_calendars: list[CalCalendar] | None = None
        self._listed_calendars: list[CalCalendar] | None = None
        self._unlisted_calendars: list[CalCalendar] | None = None
        # Components of each event found, by name of its calendar and name of the event in the path
        self._events_by_name: dict[tuple[str, str], list[CalEvent]] = {}
        # Instances read for an expand, by name of the calendar and time range, then by name of their event: each event
        # read has its entry, empty without instance in the range
        self._instances: dict[tuple[str, datetime, datetime], dict[str, list[CalEvent]]] = {}

    def get_all_calendars(self) -> dict[str, DavProps]:
        """Return the properties of the calendars of the home, by name in the path: the ones the user owns, whatever
        their source, then the ones shared with the user and subscribed to, under the name the user gave them (see
        ModuleCalendar.get_all_calendars and _calendar_name)."""
        return {
            self._calendar_name(calendar): self._calendar_serializer.serialize(calendar) for calendar in self._listed()
        }

    def get_calendar(self, name: str) -> DavProps:
        """Return the properties of a calendar from its name in the path (see _require_calendar)."""
        return self._calendar_serializer.serialize(self._require_calendar(name))

    def update_calendar(self, calendar_name: str, props: DavProps) -> None:
        """Write the properties of a calendar, the ones a PROPPATCH sets and removes: all of them, or none when one is
        refused (see ``calendar_deserializer``). On a calendar shared with the user and subscribed to, only its name
        changes, the name the user gives it for itself, kept with its subscription as by the REST API
        (InterfaceApiCalendarCalendar.update_calendar): a property changing anything else is its owner's, refused
        alone, one sent unchanged is accepted (RFC 4918 section 9.2.1), as one the client writes at each synchronization
        whatever the calendar (see _accepted_without_being_kept): the subscription keeps only a name.

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown calendar, ERROR_CALENDAR_ACCESS_DENIED
            for a shared calendar not subscribed to, or the error of the writing
        :raises DavPropertyException: naming each property refused, before anything is written
        """
        calendar: CalCalendar = self._require_calendar(calendar_name)
        updated: CalCalendar = self._calendar_deserializer.deserialize_with_update(calendar, props)
        if calendar.user_uid == self.user.uid:
            self.module.update_calendar(user=self.user, key=calendar.require_key, calendar=updated)
            return
        if not calendar.subscribed:
            raise RequestException(error=err.ERROR_CALENDAR_ACCESS_DENIED)
        refused: dict[DavName, err.E] = {
            name: err.ERROR_DAV_PROPERTY_NOT_WRITABLE
            for name in [*props.values, *props.removed]
            if not self._accepted_without_being_kept(name)
            and self._changes_more_than_name(calendar=calendar, props=props, name=name)
        }
        if refused:
            raise DavPropertyException(refused=refused)
        if updated.name != calendar.name:
            self._user_module.update_folder_personal_settings(
                uid=self.user.uid,
                resource="CALENDAR",
                folder_id=calendar.require_key,
                settings={"name": updated.name},
                owner_key="SUBS",
            )

    def get_all_events(self, calendar_name: str, object_names: list[str] | None = None) -> dict[str, DavProps]:
        """
        Return the properties of the events and the tasks of a calendar, by name of the event in the path.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param object_names: The names of the events asked, or None for all the events of the calendar, read at once.
            An unknown name is left out
        :type object_names: list[str] | None
        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown calendar
        :return: The properties of the events, by name
        :rtype: dict[str, DavProps]
        """
        calendar: CalCalendar = self._require_calendar(calendar_name)
        calendar_key: str = calendar.require_key
        calendar_user: CalendarUser = self._calendar_user_for(calendar)
        names: list[str] | None = None if object_names is None else sorted(set(object_names))
        events: list[CalEvent] = self.module.get_all_events(
            calendar_user,
            start=None,
            end=None,
            search=None,
            calendar_key=calendar_key,
            expand=False,
            object_names=names,
        )
        tasks: list[CalEvent] = self.module.get_all_tasks(
            calendar_user,
            start=None,
            end=None,
            search=None,
            calendar_key=calendar_key,
            expand=False,
            object_names=names,
        )
        return self._keep_found(calendar_name=calendar_name, events=events + tasks)

    def get_all_events_matching(
        self,
        calendar_name: str,
        calendar_filter: CalendarFilter,
        timezone_ics: str | None,
        object_names: list[str] | None = None,
    ) -> dict[str, DavProps]:
        """
        Return the properties of the events a filter selects in a calendar, by name of the event, as get_all_events
        (RFC 4791 section 9.7): the ones of the type asked overlapping its time range (see
        ModuleCalendar.get_all_events_overlapping). The dates are compared in UTC, as the calendar module stores them:
        the time zone of the report, which reads the floating dates (RFC 4791 section 9.8), is checked but not used,
        the dates of SOGo never being floating.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param calendar_filter: The type of the events and their time range
        :type calendar_filter: CalendarFilter
        :param timezone_ics: The VCALENDAR of the time zone of the report, or None
        :type timezone_ics: str | None
        :param object_names: The names of the events to select from, or None for all the events of the calendar
        :type object_names: list[str] | None
        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown calendar, the error of
            CalCalendarTimezoneDeserializerIcal for a time zone that is not one VCALENDAR holding one VTIMEZONE
        :return: The properties of the events, by name
        :rtype: dict[str, DavProps]
        """
        calendar: CalCalendar = self._require_calendar(calendar_name)
        calendar_key: str = calendar.require_key
        calendar_user: CalendarUser = self._calendar_user_for(calendar)
        if timezone_ics is not None:
            self._timezone_deserializer.deserialize(timezone_ics)
        component_type: ComponentType | None = InterfaceDavCalendar._COMPONENTS.get(calendar_filter.component)
        names: list[str] | None = None if object_names is None else sorted(set(object_names))
        events: list[CalEvent] = []
        tasks: list[CalEvent] = []
        if component_type != ComponentType.TASK:
            events = self.module.get_all_events_overlapping(
                calendar_user,
                calendar_key=calendar_key,
                start=calendar_filter.start,
                end=calendar_filter.end,
                expand=False,
                object_names=names,
            )
        if component_type != ComponentType.EVENT:
            tasks = self.module.get_all_tasks_overlapping(
                calendar_user,
                calendar_key=calendar_key,
                start=calendar_filter.start,
                end=calendar_filter.end,
                expand=False,
                object_names=names,
            )
        return self._keep_found(calendar_name=calendar_name, events=events + tasks)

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

    def get_event(self, calendar_name: str, object_name: str) -> DavProps | None:
        """Return the properties of an event of a calendar, from the names of the calendar and of the event in the
        path, or None for an unknown event (see get_all_events)."""
        return self.get_all_events(calendar_name=calendar_name, object_names=[object_name]).get(object_name)

    def lock_event(self, calendar_name: str, object_name: str) -> CacheLock:
        """Return the lock of an event found in the request, by its UID (see CALENDAR_EVENT_LOCK_PREFIX), held while a
        client reads it again, checks its entity tag and writes it: the answers of its attendees write its copies
        too."""
        events: list[CalEvent] = self._found_events(calendar_name=calendar_name, object_name=object_name)
        return CacheLock(self._cache, CALENDAR_EVENT_LOCK_PREFIX + events[0].require_uid)

    def get_event_ics(self, calendar_name: str, object_name: str, object_url: str | None = None) -> str:
        """Return an event found by get_all_events or get_event in the request, as a VCALENDAR holding its
        components, from the ones already read. With ``object_url``, the absolute URL of the event, its files are
        written as ATTACH under it (RFC 8607 section 4)."""
        events: list[CalEvent] = self._found_events(calendar_name=calendar_name, object_name=object_name)
        if object_url is None:
            return self._ics_serializer.serialize(events)
        return CalObjectSerializerIcal(
            CalEventsSerializerIcal(CalEventSerializerIcal()), file_serializer=CalEventFileSerializerIcal(object_url)
        ).serialize(events)

    def get_event_instances_ics(  # pylint: disable=too-many-locals
        self, calendar_name: str, object_name: str, start: datetime, end: datetime, object_url: str | None = None
    ) -> str | None:
        """
        Return an event found in the request as a VCALENDAR holding its instances over a time range, without
        recurrence rule (RFC 4791 section 9.6.5), or None without instance in the range: a VCALENDAR holds at least
        one component (RFC 5545 section 3.6).

        The instances are the ones overlapping the range (see ModuleCalendar.get_all_events_overlapping), every date
        in UTC. They are read with the ones of all the events found in the calendar, on the first event asked.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param object_name: The name of the event in the path
        :type object_name: str
        :param start: The start of the time range
        :type start: datetime
        :param end: The end of the time range
        :type end: datetime
        :param object_url: The absolute URL of the event, under which the files of its instances are written as ATTACH,
            or None to write none
        :type object_url: str | None
        :raises RequestException: ERROR_CALENDAR_DATE_RANGE_TOO_LARGE for a range longer than the calendar module
            expands
        :raises BugException: for an event not found in the request
        :return: The VCALENDAR of the instances, or None
        :rtype: str | None
        """
        first_event: CalEvent = self._found_events(calendar_name=calendar_name, object_name=object_name)[0]
        instances: dict[str, list[CalEvent]] | None = self._instances.get((calendar_name, start, end))
        if instances is None or object_name not in instances:
            calendar: CalCalendar = self._require_calendar(calendar_name)
            calendar_key: str = calendar.require_key
            calendar_user: CalendarUser = self._calendar_user_for(calendar)
            names: list[str] = sorted(found_name for name, found_name in self._events_by_name if name == calendar_name)
            instances = {name: [] for name in names}
            for instance in self.module.get_all_events_overlapping(
                calendar_user,
                calendar_key=calendar_key,
                start=start,
                end=end,
                expand=True,
                object_names=names,
            ) + self.module.get_all_tasks_overlapping(
                calendar_user,
                calendar_key=calendar_key,
                start=start,
                end=end,
                expand=True,
                object_names=names,
            ):
                instances.setdefault(instance.require_object_name, []).append(instance)
            self._instances[(calendar_name, start, end)] = instances
        found: list[CalEvent] | None = instances.get(object_name)
        if not found:
            return None
        # The first component of the event is the master, or an occurrence of an unknown series
        series_all_day: bool | None = bool(first_event.all_day) if first_event.recurrence_id is None else None
        serializer: CalObjectInstancesSerializerIcal = CalObjectInstancesSerializerIcal(
            CalObjectSerializerIcal(
                CalEventsSerializerIcal(CalEventSerializerIcal(), series_all_day=series_all_day),
                file_serializer=CalEventFileSerializerIcal(object_url) if object_url is not None else None,
            )
        )
        return serializer.serialize(found)

    def get_event_file(self, calendar_name: str, object_name: str, file_key: str) -> DavFile:
        """Return a file of an event found in the request (RFC 8607 managed attachment), as the user sees the event:
        through the series, or its first component (see ModuleCalendar.get_event_file).

        :raises RequestException: ERROR_CALENDAR_EVENT_FILE_NOT_FOUND for a key the event does not show to the user,
            ERROR_CALENDAR_EVENT_FILE_GONE when its bytes are no longer stored
        """
        event: CalEvent = self._found_events(calendar_name=calendar_name, object_name=object_name)[0]
        calendar_user: CalendarUser = self._calendar_user_for(self._require_calendar(calendar_name))
        file: CalEventFile
        data: bytes
        file, data = self.module.get_event_file(
            calendar_user=calendar_user, event_key=event.require_key, file_key=file_key
        )
        return DavFile(key=file.key, filename=file.filename, content_type=file.mime_type, body=data)

    def create_event_file(
        self, calendar_name: str, object_name: str, data: bytes, filename: str, mime_type: str
    ) -> str:
        """Add a file to an event found in the request, for its organizer (see ModuleCalendar.create_event_file), and
        return its key, then send its invitation again with all its files, when the server sends the invitations of the
        user."""
        event: CalEvent = self._event_with_files(calendar_name=calendar_name, object_name=object_name)
        calendar_user: CalendarUser = self._calendar_user_for(self._require_calendar(calendar_name))
        stored: CalEventFile
        _, stored = self.module.create_event_file(
            calendar_user=calendar_user,
            event_key=event.require_key,
            data=data,
            filename=filename,
            mime_type=mime_type,
        )
        del self._events_by_name[(calendar_name, object_name)]
        # The invitation goes again with all the files (RFC 8607 section 3.12.6), one mail per attendee
        for message in self.module.get_imip_builder().build_request(
            calendar_user, event.require_key, self._calendar_settings
        ):
            self._send(message)
        return stored.key

    def update_event_file(
        self, calendar_name: str, object_name: str, file_key: str, data: bytes, filename: str, mime_type: str
    ) -> str:
        """Replace a file of an event found in the request by a new one, under a new key it returns (see
        ModuleCalendar.update_event_file)."""
        event: CalEvent = self._event_with_files(calendar_name=calendar_name, object_name=object_name)
        calendar_user: CalendarUser = self._calendar_user_for(self._require_calendar(calendar_name))
        stored: CalEventFile
        _, stored = self.module.update_event_file(
            calendar_user=calendar_user,
            event_key=event.require_key,
            file_key=file_key,
            data=data,
            filename=filename,
            mime_type=mime_type,
        )
        del self._events_by_name[(calendar_name, object_name)]
        # The invitation goes again with all the files (RFC 8607 section 3.12.6), one mail per attendee
        for message in self.module.get_imip_builder().build_request(
            calendar_user, event.require_key, self._calendar_settings
        ):
            self._send(message)
        return stored.key

    def delete_event_file(self, calendar_name: str, object_name: str, file_key: str) -> None:
        """Remove a file from an event found in the request (see ModuleCalendar.delete_event_file)."""
        event: CalEvent = self._event_with_files(calendar_name=calendar_name, object_name=object_name)
        calendar_user: CalendarUser = self._calendar_user_for(self._require_calendar(calendar_name))
        self.module.delete_event_file(calendar_user=calendar_user, event_key=event.require_key, file_key=file_key)
        del self._events_by_name[(calendar_name, object_name)]
        # The invitation goes again with all the files (RFC 8607 section 3.12.6), one mail per attendee
        for message in self.module.get_imip_builder().build_request(
            calendar_user, event.require_key, self._calendar_settings
        ):
            self._send(message)

    def schedules(self) -> bool:
        """Return whether the server sends the iMIP messages of the writes of the user over DAV (RFC 6638): unless
        the user lets its DAV client send them (SOGO_U_DO_NOT_SEND_INVIT_FROM_DAV). Read once in the request."""
        if self._schedules is None:
            preferences: dict = self._user_module.get_partial_user_preferences(
                self.user.uid, UserCalendarGeneralSettings.subparent.lower()
            )
            self._schedules = not preferences.get(UserCalendarGeneralSettings.subparent, {}).get(
                "SOGO_U_DO_NOT_SEND_INVIT_FROM_DAV", False
            )
        return self._schedules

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

    def create_event(self, calendar_name: str, object_name: str, body: str) -> None:
        """
        Create an event or a task in a calendar from the VCALENDAR of a client, as the REST API does: the series, then
        each of its modified occurrences as "this occurrence" (see CalObjectDeserializerIcal). Its floating dates are
        read in the time zone of the calendar. When the server schedules (see schedules), an event the user organizes
        sends its REQUEST once written, the series and its occurrences in one message per attendee.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param object_name: The name the client gives the event in the path
        :type object_name: str
        :param body: The VCALENDAR of the event
        :type body: str
        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown calendar,
            ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED for an invitation with occurrences, the errors of the
            deserializer, of CalEvent.validate for an occurrence or of _require_owner_organizer, before anything is
            written, or of the calendar module
        """
        calendar: CalCalendar = self._require_calendar(calendar_name)
        calendar_user: CalendarUser = self._calendar_user_for(calendar)
        deserializer: CalObjectDeserializerIcal = CalObjectDeserializerIcal(
            CalEventsDeserializerIcal(CalEventDeserializerIcal(default_timezone=calendar.timezone))
        )
        series: CalEvent
        occurrences: list[CalEvent]
        series, *occurrences = deserializer.deserialize(body)
        # The calendar module writes the series then each occurrence: they are checked before the first write
        for occurrence in occurrences:
            occurrence.validate()
        InterfaceDavCalendar._require_owner_organizer(calendar_user=calendar_user, events=[series, *occurrences])
        series.object_name = object_name
        if series.component_type == ComponentType.TASK:
            self.module.create_task(calendar_user, calendar.require_key, series)
            return
        # The occurrences of an invitation are not written: refused before its series is
        if occurrences and series.organizer is not None and not calendar_user.organizes(series):
            raise RequestException(error=err.ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED)
        organizer: CalOrganizer = CalOrganizer(email=calendar_user.owner.mail)
        created: CalEvent = self.module.create_event(
            calendar_user=calendar_user, calendar_key=calendar.require_key, event=series, organizer=organizer
        )
        for occurrence in deserializer.deserialize_with_update([created], body)[1:]:
            self.module.update_event(
                calendar_user=calendar_user,
                event_key=occurrence.require_key,
                event_update=occurrence,
                organizer=organizer,
            )
        # The series and its occurrences in one REQUEST per attendee
        for message in self.module.get_imip_builder().build_request(
            calendar_user, created.require_key, self._calendar_settings
        ):
            self._send(message)

    def update_event(  # pylint: disable=too-many-locals,too-many-branches
        self, calendar_name: str, object_name: str, body: str, keep_answers: bool = False
    ) -> None:
        """
        Replace an event or a task found in the request (see get_event) by the VCALENDAR of a client, as the REST API
        does (see CalObjectDeserializerIcal.deserialize_with_update): the detached occurrences it no longer holds are
        deleted, but the ones an attendee excludes from the series, which it declines (RFC 6638 section 3.2.2.3), then
        the series and each of its occurrences are updated, a new one as "this occurrence". The calendar module writes
        only what changed, and takes from an attendee only what an attendee may change, or what its client keeps (see
        _client_keeps_attendee_changes), on each component, once given back what the client of an attendee rewrites
        (see _object_deserializer). Its floating dates are read in the time zone of the event replaced.
        When the server schedules (see schedules), the iMIP messages are sent as by the REST
        API: the CANCEL of an occurrence deleted and the REPLY of a new answer of the user, or the COUNTER of a new time
        it proposes, by component, and for a new
        revision of an event the user organizes, or files it no longer cites removed (see _files_left_out), the whole
        object once written, in one REQUEST per attendee with the files left.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param object_name: The name of the event in the path
        :type object_name: str
        :param body: The VCALENDAR of the event
        :type body: str
        :param keep_answers: Whether the client writes on the version of its schedule tag: the answers of the other
            attendees the server applied since are kept (see _keep_answers)
        :type keep_answers: bool
        :raises RequestException: the errors of the deserializer, of CalEvent.validate for the components of their
            organizer or of _require_owner_organizer, before anything is written, or of the calendar module
        :raises BugException: for an event not found in the request
        """
        stored: list[CalEvent] = self._found_events(calendar_name=calendar_name, object_name=object_name)
        calendar: CalCalendar = self._require_calendar(calendar_name)
        calendar_user: CalendarUser = self._calendar_user_for(calendar)
        deserializer: CalObjectDeserializerIcal = self._object_deserializer(
            default_timezone=stored[0].timezone, calendar_user=calendar_user
        )
        events: list[CalEvent] = deserializer.deserialize_with_update(stored, body)
        if keep_answers:
            InterfaceDavCalendar._keep_answers(calendar_user=calendar_user, stored=stored, events=events)
        # The calendar module writes each component in turn: the ones of their organizer are checked before the first
        # write. The attendee of an invitation received by mail answers it whatever its content; the changes its
        # client keeps in its copy are checked by the module as each component is written
        for event in events:
            if event.organizer is None or calendar_user.organizes(event):
                event.validate()
        InterfaceDavCalendar._require_owner_organizer(calendar_user=calendar_user, events=events)
        if events[0].component_type == ComponentType.TASK:
            self.module.update_task(calendar_user, events[0].require_key, events[0])
        else:
            # Read before the writes: the calendar module resolves what the components cite
            left_out: list[CalEventFile] = InterfaceDavCalendar._files_left_out(
                calendar_user=calendar_user, stored=stored, events=events
            )
            slots: set[datetime | None] = {event.recurrence_id for event in events}
            for occurrence in stored:
                if occurrence.recurrence_id is None or occurrence.recurrence_id in slots:
                    continue
                # An attendee who removes an occurrence and excludes it from the series received declines it (RFC 6638
                # section 3.2.2.3), as an occurrence not detached (see ModuleCalendar.update_event)
                if (
                    events[0].recurrence_id is None
                    and occurrence.recurrence_id in events[0].recurrence_exceptions
                    and occurrence.organizer is not None
                    and not calendar_user.organizes(occurrence)
                ):
                    declined: CalEvent = self.module.set_attendance_status(
                        calendar_user=calendar_user,
                        event_key=occurrence.require_key,
                        status=AttendeeStatus.DECLINED,
                        sequence=occurrence.sequence,
                    )
                    self._send(
                        InterfaceDavCalendar._reply(calendar_user=calendar_user, stored=occurrence, written=declined)
                    )
                    continue
                cancelled: CalEvent | None = self.module.delete_event(
                    calendar_user=calendar_user, event_key=occurrence.require_key
                )
                self._send(None if cancelled is None else ImipBuilder.build_cancel(cancelled))
            by_slot: dict[datetime | None, CalEvent] = {component.recurrence_id: component for component in stored}
            organizer: CalOrganizer = CalOrganizer(email=calendar_user.owner.mail)
            # Files removed or a new revision: the whole object goes once written, its files removed
            revised: bool = bool(left_out)
            for event in events:
                written: CalEvent = self.module.update_event(
                    calendar_user=calendar_user,
                    event_key=event.require_key,
                    event_update=event,
                    organizer=organizer,
                    keep_attendee_changes=self._client_keeps_attendee_changes(),
                )
                # A new occurrence is compared with its series
                previous: CalEvent = by_slot.get(event.recurrence_id, stored[0])
                if not calendar_user.organizes(written):
                    self._send(
                        InterfaceDavCalendar._reply(calendar_user=calendar_user, stored=previous, written=written)
                    )
                elif written.sequence > previous.sequence:
                    # A client sends its whole object back on any change: a REQUEST for a new revision only
                    revised = True
            for file in left_out:
                self.module.delete_event_file(
                    calendar_user=calendar_user, event_key=stored[0].require_key, file_key=file.key
                )
            if revised:
                # One REQUEST per attendee, with the whole object and its files (RFC 8607 section 3.12.6)
                for message in self.module.get_imip_builder().build_request(
                    calendar_user, stored[0].require_key, self._calendar_settings
                ):
                    self._send(message)
        del self._events_by_name[(calendar_name, object_name)]

    def delete_event(self, calendar_name: str, object_name: str, reply: bool = True) -> None:
        """
        Delete an event found in the request (see get_event), with all its components: the master of a series, which
        takes its detached occurrences along, a task, or each occurrence of an invitation to some occurrences only.
        The calendar module propagates the deletion to the copies of the attendees when the user organizes the
        event, but for one its client moves to another calendar of the user (see CalendarSources.reaches_copies),
        which is neither cancelled nor declined. An invitation the user deletes is declined first (RFC 6638 section
        3.2.2.4), as an answer written by PUT: the organizer reads it on its event, as Outlook declines an invitation by
        removing it. When the server schedules (see schedules), it sends the CANCEL of an event the user organizes, else
        the REPLY declining the invitation.
        Neither the answer nor the REPLY when the client asks for no reply, nor the REPLY for a client that sends it
        itself (see _client_sends_its_replies).

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param object_name: The name of the event in the path
        :type object_name: str
        :param reply: False when the client asks for no reply (Schedule-Reply: F, RFC 6638 section 8.1)
        :type reply: bool
        :raises RequestException: the error of the calendar module, as ERROR_CALENDAR_ACCESS_DENIED
        :raises BugException: for an event not found in the request
        """
        events: list[CalEvent] = self._found_events(calendar_name=calendar_name, object_name=object_name)
        calendar: CalCalendar = self._require_calendar(calendar_name)
        calendar_user: CalendarUser = self._calendar_user_for(calendar)
        # A delegate not allowed to delete answers nothing: its deletion is refused below
        declines: bool = reply and (calendar.permissions is None or calendar.permissions.can_delete)
        # The components of a task are all deleted with its first one; the master of an event comes first
        if events[0].component_type == ComponentType.TASK:
            self.module.delete_task(calendar_user, events[0].require_key)
        else:
            for event in events[:1] if events[0].recurrence_id is None else events:
                if declines and InterfaceDavCalendar._declines(calendar_user=calendar_user, event=event):
                    self._decline(calendar_user=calendar_user, event=event)
                cancelled: CalEvent | None = self.module.delete_event(calendar_user, event.require_key)
                if cancelled is not None:
                    self._send(ImipBuilder.build_cancel(cancelled))
                # An event the user organizes, moved by its client to another of its calendars, is neither cancelled
                # nor declined
                elif reply and not calendar_user.organizes(event) and not self._client_sends_its_replies():
                    self._send(ImipBuilder.build_decline(event, calendar_user))
        del self._events_by_name[(calendar_name, object_name)]

    def _decline(self, calendar_user: CalendarUser, event: CalEvent) -> None:
        """Record the answer declining an invitation the user removes, as an answer written by PUT. A delegate allowed
        to delete the event but not to answer for its owner deletes it without answering."""
        try:
            self.module.set_attendance_status(
                calendar_user=calendar_user,
                event_key=event.require_key,
                status=AttendeeStatus.DECLINED,
                sequence=event.sequence,
            )
        except RequestException as ex:
            if ex.error is not err.ERROR_CALENDAR_ACCESS_DENIED:
                raise

    @staticmethod
    def _declines(calendar_user: CalendarUser, event: CalEvent) -> bool:
        """Return whether removing an event declines it: an invitation of another organizer the owner of the calendar
        has not declined yet. Whatever the SCHEDULE-AGENT of the organizer on the copy, as the answer an attendee writes
        by PUT, which the calendar module records on the event of an organizer of the same server whatever this
        parameter: a client handling its own scheduling, as Outlook does, still has its answer read by the organizer."""
        answer: AttendeeStatus | None = event.attendance_status_for(calendar_user.owner.mail)
        return (
            event.organizer is not None
            and not calendar_user.organizes(event)
            and answer is not None
            and answer != AttendeeStatus.DECLINED
        )

    @staticmethod
    def _keep_answers(calendar_user: CalendarUser, stored: list[CalEvent], events: list[CalEvent]) -> None:
        """Give back to each component the answers of its attendees but the owner of the calendar, as the server applied
        them: a client writing on the version of its schedule tag has not read the answers arrived since (RFC 6638
        section 3.2.10.1). A component is compared with the stored one of its RECURRENCE-ID, or the series for a new
        occurrence; an attendee the client adds keeps the answer written.

        :param calendar_user: The user writing the object and the owner of its calendar
        :type calendar_user: CalendarUser
        :param stored: The stored components of the object
        :type stored: list[CalEvent]
        :param events: The components the client writes, changed in place
        :type events: list[CalEvent]
        """
        owner: frozenset[str] = lower_addresses(calendar_user.owner.mail, *calendar_user.owner.extra_mail)
        by_slot: dict[datetime | None, CalEvent] = {component.recurrence_id: component for component in stored}
        for event in events:
            replaced: CalEvent = by_slot.get(event.recurrence_id, stored[0])
            for attendee in event.attendees:
                kept: CalAttendee | None = replaced.attendee_for(attendee.email)
                if kept is not None and attendee.email.lower() not in owner:
                    attendee.status = kept.status

    def _client_keeps_attendee_changes(self) -> bool:
        """Return whether the client keeps in the copy of an attendee the changes its user makes to the content of the
        organizer: the calendar module then writes them instead of refusing them (see ModuleCalendar.update_event).
        False for a client of the RFCs, refused with 403 (RFC 6638 section 3.2.4.4)."""
        return False

    def _object_deserializer_class(self) -> type[CalObjectDeserializerIcal]:
        """Return the class that reads the objects the client writes: the one of the iCalendar of the RFCs, which gives
        back nothing to the copy of an attendee. The subclass of a vendor whose client rewrites it overrides this."""
        return CalObjectDeserializerIcal

    # pylint: disable-next=unused-argument
    def _accepted_without_being_kept(self, name: DavName) -> bool:
        """Return whether a property a PROPPATCH sets on a calendar shared with the user is accepted without being kept:
        none from a client of the RFCs. The subclass of a vendor whose client writes one on every calendar at each
        synchronization overrides this."""
        return False

    def _client_sends_its_replies(self) -> bool:
        """Return whether the client sends the answers of its user by mail itself, even when it removes an invitation:
        the server then sends none for it. False for a client of the RFCs, which leaves the scheduling to the server."""
        return False

    def _object_deserializer(self, default_timezone: str, calendar_user: CalendarUser) -> CalObjectDeserializerIcal:
        """Return the reader of an object the client of the request writes: the class of its vendor, which gives back to
        the copy of an attendee what this client rewrites, or the generic one.

        :param default_timezone: The time zone of the floating dates, the one of the event replaced
        :type default_timezone: str
        :param calendar_user: The user writing the object and the owner of its calendar
        :type calendar_user: CalendarUser
        :return: The reader of the object
        :rtype: CalObjectDeserializerIcal
        """
        return self._object_deserializer_class()(
            CalEventsDeserializerIcal(CalEventDeserializerIcal(default_timezone=default_timezone)),
            calendar_user=calendar_user,
        )

    @staticmethod
    def _require_owner_organizer(calendar_user: CalendarUser, events: list[CalEvent]) -> None:
        """Refuse an object the user organizes in a calendar shared with it: only an address of the owner of a calendar
        organizes a scheduling object of it (RFC 6638 section 3.1). A client of the user sets the user as organizer of
        the invitations it sends, whatever the calendar.

        :raises RequestException: ERROR_DAV_ORGANIZER_NOT_OWNER for a component organized by the user and not by the
            owner of the calendar
        """
        for event in events:
            if event.is_organized_by(calendar_user.user.mail) and not event.is_organized_by(calendar_user.owner.mail):
                raise RequestException(error=err.ERROR_DAV_ORGANIZER_NOT_OWNER)

    @staticmethod
    def _reply(calendar_user: CalendarUser, stored: CalEvent, written: CalEvent) -> ImipMessage | None:
        """Return the message of a component of an invitation written in a calendar: the COUNTER of a start the user
        proposes, which carries its answer, else the REPLY when the answer of the user changed from the one it
        replaced."""
        mail: str = calendar_user.owner.mail
        proposed: datetime | None = written.proposed_start_for(mail)
        if proposed is not None and proposed != stored.proposed_start_for(mail):
            return ImipBuilder.build_proposal(written, calendar_user)
        if written.attendance_status_for(mail) == stored.attendance_status_for(mail):
            return None
        return ImipBuilder.build_reply(written, calendar_user)

    def _send(self, message: ImipMessage | None) -> None:
        """Send the iMIP message of a write, when the server schedules (see schedules), once the write releases the
        lock of its event (see CacheLock.after_release): the answers of the attendees, which wait for the lock, never
        wait for the mail server."""
        if message is not None and self.schedules():
            CacheLock.after_release(lambda: ImipSender.send(self._mail_outgoing, message))

    def _require_calendar(self, name: str) -> CalCalendar:
        """Return the calendar named in a path: one the user owns by its name or its key, else one shared with the user
        by its name, subscribed to, or not and found while the user sees it (ModuleCalendar.get_shared_calendars): the
        rights give the access, the subscription only the listing. The name is case-sensitive. The calendars shared
        with the user are read only for a name no owned calendar has.

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown calendar
        """
        if self._owned_calendars is None:
            self._owned_calendars = self.module.get_all_owned_calendars(self.user)
        for calendar in self._owned_calendars:
            if name in (self._calendar_name(calendar), calendar.key):
                return calendar
        for calendar in self._listed():
            if calendar.user_uid != self.user.uid and name == self._calendar_name(calendar):
                return calendar
        if self._unlisted_calendars is None:
            self._unlisted_calendars = [
                calendar for calendar in self.module.get_shared_calendars(self.user) if not calendar.subscribed
            ]
        for calendar in self._unlisted_calendars:
            if name == self._calendar_name(calendar):
                return calendar
        raise RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND)

    def _listed(self) -> list[CalCalendar]:
        """Return the calendars of the home, read once: the shared ones are the ones the user subscribed to, marked
        so (the calendar module only marks the shared calendars it offers, see get_shared_calendars)."""
        if self._listed_calendars is None:
            self._listed_calendars = [
                calendar if calendar.user_uid == self.user.uid else replace(calendar, subscribed=True)
                for calendar in self.module.get_all_calendars(self.user)
            ]
        return self._listed_calendars

    def _changes_more_than_name(self, calendar: CalCalendar, props: DavProps, name: DavName) -> bool:
        """True when a property of a PROPPATCH, applied alone, changes a calendar shared with the user beyond its
        name (see update_calendar)."""
        single: DavProps = (
            DavProps(values={name: props.values[name]}) if name in props.values else DavProps(removed=frozenset({name}))
        )
        changed: CalCalendar = self._calendar_deserializer.deserialize_with_update(calendar, single)
        return replace(changed, name=calendar.name) != calendar

    def _calendar_name(self, calendar: CalCalendar) -> str:
        """Return the name of a calendar in its path: the default name for the default calendar, its key otherwise. The
        name of a calendar shared with the user starts with its owner, as SOGo 5 names a subscribed folder: a client
        set up on SOGo 5 finds its subscriptions again."""
        name: str = self._default_calendar_name if calendar.is_default else calendar.require_key
        if calendar.user_uid == self.user.uid:
            return name
        return f"{sogo5_identifier(calendar.user_uid)}_{name}"

    def _calendar_user_for(self, calendar: CalCalendar) -> CalendarUser:
        """Return the acting user and the owner of a calendar: the calendar module reads a calendar shared with the
        user for its owner, masks the events the rights of the user do not show whole and checks each write, and an
        event created there is organized by the owner, as by the REST API (InterfaceApiCalendarCalendar
        ._calendar_user_for). The owner needs its mail, from its profile, read once in the request."""
        owner_uid: str = calendar.user_uid
        if owner_uid not in self._calendar_users:
            owner: User = User(uid=owner_uid)
            owner.mail = owner_uid
            self._user_module.get_user_profile(owner)
            self._calendar_users[owner_uid] = CalendarUser(user=self.user, owner=owner)
        return self._calendar_users[owner_uid]

    def _keep_found(self, calendar_name: str, events: list[CalEvent]) -> dict[str, DavProps]:
        """Keep the components of the events of a calendar read for the request, by name of their event, the master
        first then the detached occurrences by recurrence id, and return the properties of each event by name."""
        by_name: dict[str, list[CalEvent]] = {}
        for event in events:
            by_name.setdefault(event.require_object_name, []).append(event)
        for object_name, components in by_name.items():
            # The master has no recurrence id: it sorts before its occurrences, whose ISO dates in UTC sort by time
            components.sort(key=lambda event: event.recurrence_id.isoformat() if event.recurrence_id else "")
            self._events_by_name[(calendar_name, object_name)] = components
        return {
            object_name: self._events_serializer.serialize(components) for object_name, components in by_name.items()
        }

    @staticmethod
    def _files_left_out(
        calendar_user: CalendarUser, stored: list[CalEvent], events: list[CalEvent]
    ) -> list[CalEventFile]:
        """Return the files of an event the user organizes that its series, or its only component, about to be written
        cites no longer, by MANAGED-ID nor by their URL: Apple Calendar and Thunderbird remove a file that way (RFC 8607
        section 3.9). A file belongs to the series, whose occurrences take it: an occurrence written without it removes
        nothing, and one still citing it keeps nothing the series no longer cites."""
        series: CalEvent = stored[0]
        written: CalEvent = events[0]
        if written.recurrence_id is not None:
            return []
        if series.organizer is not None and not calendar_user.organizes(series):
            return []
        cited: set[str] = {file.key for file in written.files_cited}
        cited |= {
            urlsplit(attachment.url).path.rstrip("/").rsplit("/", 1)[-1]
            for attachment in written.attachments
            if attachment.url
        }
        return [file for file in series.files if file.key not in cited]

    def _event_with_files(self, calendar_name: str, object_name: str) -> CalEvent:
        """Return the first component of an event found in the request, whose files are written: a task has none.

        :raises RequestException: ERROR_DAV_ACTION_INVALID for a task
        """
        event: CalEvent = self._found_events(calendar_name=calendar_name, object_name=object_name)[0]
        if event.component_type == ComponentType.TASK:
            raise RequestException(error=err.ERROR_DAV_ACTION_INVALID)
        return event

    def _found_events(self, calendar_name: str, object_name: str) -> list[CalEvent]:
        """Return the components of an event found by get_all_events or get_event in the request, never empty.

        :raises BugException: for an event the request has not found: its path is resolved before it is read
        """
        events: list[CalEvent] | None = self._events_by_name.get((calendar_name, object_name))
        if not events:
            raise BugException(f"Event {object_name} of {calendar_name} read before being found")
        return events
