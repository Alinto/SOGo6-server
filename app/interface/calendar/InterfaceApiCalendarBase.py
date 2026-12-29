from __future__ import annotations

from typing import TYPE_CHECKING

from app.utils.api.external_url import build_external_url
from app.config.settings.DomainSettings import (
    CalendarContactSettings, CalendarContactSettingsObj, MailSettings, MailSettingsObj,
)
from app.config.settings.UserSettings import UserGeneralSettings
from app.interface.share.AnyoneChecker import AnyoneChecker
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.module.mail.ModuleMailOutgoing import ModuleMailOutgoing
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.serializer.CalCalendarDeserializerDict import CalCalendarDeserializerDict
from app.module.calendar.serializer.CalEventDeserializerDict import CalEventDeserializerDict
from app.module.calendar.serializer.CalEventFileSerializerDict import CalEventFileSerializerDict
from app.module.calendar.serializer.CalEventSerializerDict import CalEventSerializerDict
from app.module.calendar.serializer.CalEventSerializerDictApi import CalEventSerializerDictApi
from app.module.calendar.serializer.CalEventsSerializerDict import CalEventsSerializerDict
from app.module.calendar.serializer.CalTaskDeserializerDict import CalTaskDeserializerDict
from app.module.calendar.serializer.CalTaskSerializerDict import CalTaskSerializerDict
from app.module.calendar.serializer.CalCalendarSerializerDict import CalCalendarSerializerDict
from app.module.calendar.serializer.CalendarPermissionsSerializerDict import CalendarPermissionsSerializerDict
from app.module.calendar.serializer.CalCalendarsSerializerList import CalCalendarsSerializerList
from app.module.calendar.serializer.CalEventReminderSerializerDict import CalEventReminderSerializerDict
from app.module.calendar.serializer.CalFreeBusyResultSerializerDict import CalFreeBusyResultSerializerDict
from app.module.calendar.serializer.CalSyncStatusSerializerDict import CalSyncStatusSerializerDict
from app.module.user.ModuleUserProfile import ModuleUserProfile
from app.service import sogo_agent, sogo_cache
from app.auth.User import User

if TYPE_CHECKING:
    from app.config.settings.ProcessSetting import ProcessSetting


class InterfaceApiCalendarBase:  # pylint: disable=too-many-instance-attributes
    """Base of the calendar interfaces of the REST API: the user, the settings, the modules and the serializers of a
    request, and the resolution of the owner of a calendar or an event."""

    _PUBLIC_SUBSCRIPTION_ENDPOINT: str = "user#Calendar.v1_Calendar.Calendar.ApiCalendarPublicSubscription"

    def __init__(self, process_setting: ProcessSetting, user_domain_settings: dict, user: User) -> None:
        self.user: User = user
        self._process_setting: ProcessSetting = process_setting
        self._user_domain_settings: dict = user_domain_settings
        self.settings: CalendarContactSettingsObj = CalendarContactSettingsObj(user_domain_settings[CalendarContactSettings.subparent])
        self.module: ModuleCalendar = ModuleCalendar(process_setting, cache=sogo_cache(), agent=sogo_agent())
        # iMIP is sent through the mail module: cross-module collaboration lives in the interface.
        self._mail_outgoing: ModuleMailOutgoing = ModuleMailOutgoing(
            user, MailSettingsObj(user_domain_settings[MailSettings.subparent]), process_setting,
        )
        self._user_module: ModuleUserProfile = ModuleUserProfile(process_setting, user_domain_settings)
        self._user_source_module: ModuleUserSource = ModuleUserSource.init_from_domain_settings(user_domain_settings)
        # "anyone" shares apply to the user of the request when they can see the owner (checked per owner, cached)
        self.module.set_anyone_scope(AnyoneChecker(process_setting, user_domain_settings, user, self._user_source_module,
                                                   "calendar", sogo_cache()).scope())
        self._share_targets: dict[str, User] = {}
        self._event_serializer: CalEventSerializerDict = CalEventSerializerDictApi()
        self._events_serializer: CalEventsSerializerDict = CalEventsSerializerDict(self._event_serializer)
        self._event_deserializer: CalEventDeserializerDict = CalEventDeserializerDict()
        self._file_serializer: CalEventFileSerializerDict = CalEventFileSerializerDict()
        self._task_serializer: CalTaskSerializerDict = CalTaskSerializerDict()
        self._task_deserializer: CalTaskDeserializerDict = CalTaskDeserializerDict()
        self._calendar_deserializer: CalCalendarDeserializerDict = CalCalendarDeserializerDict()
        self._calendar_serializer: CalCalendarSerializerDict = CalCalendarSerializerDict()
        self._calendars_serializer: CalCalendarsSerializerList = CalCalendarsSerializerList()
        self._permissions_serializer: CalendarPermissionsSerializerDict = CalendarPermissionsSerializerDict()
        self._freebusy_serializer: CalFreeBusyResultSerializerDict = CalFreeBusyResultSerializerDict()
        self._reminder_serializer: CalEventReminderSerializerDict = CalEventReminderSerializerDict()
        self._sync_status_serializer: CalSyncStatusSerializerDict = CalSyncStatusSerializerDict()

    def _calendar_user_from_owner_uid(self, owner_uid: str) -> CalendarUser:
        """Build the (acting user, owner) pair from a calendar owner uid, loading the owner profile.

        We need the owner's email. The uid is not necessarily the email - it has to be resolved
        through the user module (ModuleUserProfile). The architecture rule forbids a module calling
        another module, so this resolution cannot live in ModuleCalendar; it stays here in the
        interface, which is why the caller pays a second lookup (the calendar/event looks the
        calendar/event up again to operate on it). When the owner is the acting user (personal
        calendar) we skip the profile fetch entirely - it would be pointless.
        """
        if owner_uid == self.user.uid:
            return CalendarUser(user=self.user, owner=self.user)
        owner: User = User(uid=owner_uid)
        owner.mail = owner_uid
        self._user_module.get_user_profile(owner)
        return CalendarUser(user=self.user, owner=owner)

    def _calendar_user_for(self, calendar_key: str) -> CalendarUser:
        """Resolve the (acting user, owner) pair for a calendar identified by its key.

        We need the owner's email. The uid is not necessarily the email - it has to be resolved
        through the user module (ModuleUserProfile). The architecture rule forbids a module calling
        another module, so this resolution stays in the interface, not in ModuleCalendar - hence the
        unavoidable second lookup (the calendar module looks the calendar up again to operate on it).
        """
        owner_uid: str = self.module.get_calendar(self.user, calendar_key).calendar.user_uid
        return self._calendar_user_from_owner_uid(owner_uid)

    def _event_user_for(self, event_key: str) -> CalendarUser:
        """Resolve the (acting user, owner) pair for an event or task identified by its key.

        We need the owner's email. The uid is not necessarily the email - it has to be resolved
        through the user module (ModuleUserProfile). The architecture rule forbids a module calling
        another module, so this resolution stays in the interface, not in ModuleCalendar - hence the
        unavoidable second lookup (the calendar module looks the event up again to operate on it).
        """
        owner_uid: str = self.module.get_event_calendar(self.user, event_key).user_uid
        return self._calendar_user_from_owner_uid(owner_uid)

    def _public_url(self, share_token: str | None) -> str | None:
        """Build the absolute public subscription URL for a calendar, or None when inactive."""
        if not share_token:
            return None
        return build_external_url(
            self._PUBLIC_SUBSCRIPTION_ENDPOINT,
            self._process_setting.SOGO_P_PUBLIC_BASE_URL,
            token=share_token,
        )

    def _user_timezone(self, uid: str) -> str:
        """Return the user's IANA timezone (``SOGO_U_TIMEZONE``), defaulting to UTC."""
        raw_gen: dict = self._user_module.get_partial_user_preferences(uid, UserGeneralSettings.subparent.lower())
        return raw_gen.get(UserGeneralSettings.subparent, {}).get("SOGO_U_TIMEZONE", "UTC")
