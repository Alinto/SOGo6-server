"""Base of the calendar interface of the DAV server (see InterfaceDavCalendar)."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING

from app.auth.User import User
from app.config.settings.DomainSettings import (
    CalendarContactSettings, CalendarContactSettingsObj, MailSettings, MailSettingsObj,
)
from app.config.settings.UserSettings import UserCalendarGeneralSettings, UserGeneralSettings
from app.interface.share.AnyoneChecker import AnyoneChecker
from app.manager.cache.CacheLock import CacheLock
from app.manager.dav.protocol.model.DavProps import DavProps
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.module.calendar.imip.ImipSender import ImipSender
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.serializer.CalCalendarTimezoneDeserializerIcal import CalCalendarTimezoneDeserializerIcal
from app.module.calendar.serializer.CalEventSerializerIcal import CalEventSerializerIcal
from app.module.calendar.serializer.CalEventsSerializerIcal import CalEventsSerializerIcal
from app.module.calendar.serializer.CalFreeBusyPeriodsSerializerIcal import CalFreeBusyPeriodsSerializerIcal
from app.module.calendar.serializer.CalObjectSerializerIcal import CalObjectSerializerIcal
from app.module.mail.ModuleMailOutgoing import ModuleMailOutgoing
from app.module.user.ModuleUserProfile import ModuleUserProfile
from app.utils import errors as err
from app.utils.exceptions import BugException, RequestException
from app.utils.strings import sogo5_identifier

if TYPE_CHECKING:
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.manager.cache.ClientRedis import ClientRedis
    from app.module.calendar.model.CalCalendar import CalCalendar
    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.imip.ImipMessage import ImipMessage
    from app.utils.serializer.Deserializer import Deserializer
    from app.utils.serializer.Serializer import Serializer


class InterfaceDavCalendarBase:  # pylint: disable=too-many-instance-attributes
    """Base of the calendar interface of the DAV server: the user, the modules and the serializers of a request,
    the calendars and the events it reads once, and the iMIP messages it sends."""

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
        ``default_calendar_name`` is the name of the default calendar in the paths. InterfaceDavCalendar, which inherits
        this base, serves the clients that write the iCalendar of the RFCs; the client of a vendor that does not is
        served by its subclass, which DavResourceResolver builds (see InterfaceDavCalendarApple,
        InterfaceDavCalendarOutlook, InterfaceDavCalendarThunderbird).
        """
        self.user: User = user
        self.module: ModuleCalendar = ModuleCalendar(process_setting, cache=cache)
        # "anyone" shares apply to the user of the request when they can see the owner (checked per owner, cached)
        self.module.set_anyone_scope(
            AnyoneChecker(
                process_setting,
                user_domain_settings,
                user,
                ModuleUserSource.init_from_domain_settings(user_domain_settings),
                "calendar",
                cache,
            ).scope()
        )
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

    def _user_timezone(self, uid: str) -> str:
        """Return the IANA time zone of a user (SOGO_U_TIMEZONE), UTC without it."""
        general: dict = self._user_module.get_partial_user_preferences(uid, UserGeneralSettings.subparent.lower())
        return general.get(UserGeneralSettings.subparent, {}).get("SOGO_U_TIMEZONE", "UTC")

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
        event created there is organized by the owner, as by the REST API (InterfaceApiCalendarBase
        ._calendar_user_for). The owner needs its mail, from its profile, read once in the request."""
        owner_uid: str = calendar.user_uid
        if owner_uid not in self._calendar_users:
            owner: User = User(uid=owner_uid)
            owner.mail = owner_uid
            self._user_module.get_user_profile(owner)
            self._calendar_users[owner_uid] = CalendarUser(user=self.user, owner=owner)
        return self._calendar_users[owner_uid]

    def _found_events(self, calendar_name: str, object_name: str) -> list[CalEvent]:
        """Return the components of an event found by get_all_events or get_event in the request, never empty.

        :raises BugException: for an event the request has not found: its path is resolved before it is read
        """
        events: list[CalEvent] | None = self._events_by_name.get((calendar_name, object_name))
        if not events:
            raise BugException(f"Event {object_name} of {calendar_name} read before being found")
        return events

    def _listed(self) -> list[CalCalendar]:
        """Return the calendars of the home, read once: the shared ones are the ones the user subscribed to, marked
        so (the calendar module only marks the shared calendars it offers, see get_shared_calendars)."""
        if self._listed_calendars is None:
            self._listed_calendars = [
                calendar if calendar.user_uid == self.user.uid else replace(calendar, subscribed=True)
                for calendar in self.module.get_all_calendars(self.user)
            ]
        return self._listed_calendars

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

    def _send(self, message: ImipMessage | None) -> None:
        """Send the iMIP message of a write, when the server schedules (see schedules), once the write releases the
        lock of its event (see CacheLock.after_release): the answers of the attendees, which wait for the lock, never
        wait for the mail server."""
        if message is not None and self.schedules():
            CacheLock.after_release(lambda: ImipSender.send(self._mail_outgoing, message))
