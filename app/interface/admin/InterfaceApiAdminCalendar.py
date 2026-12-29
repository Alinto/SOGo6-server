from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from app.auth.User import User
from app.config.init_config import init_get_domain_settings
from app.config.settings.DomainSettings import (
    CalendarContactSettings, CalendarContactSettingsObj, MailSettings, MailSettingsObj,
)
from app.interface.calendar.InterfaceApiCalendarCalendar import InterfaceApiCalendarCalendar
from app.interface.calendar.calendarResources import to_calendar_resource
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.module.calendar.imip.ImipSender import ImipSender
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.mail.ModuleMailOutgoing import ModuleMailOutgoing
from app.module.calendar.serializer.CalCalendarsSerializerList import CalCalendarsSerializerList
from app.module.calendar.serializer.CalEventSerializerDict import CalEventSerializerDict
from app.module.user.ModuleUserProfile import ModuleUserProfile
from app.service import sogo_agent, sogo_cache
from app.utils import errors as err
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_api

if TYPE_CHECKING:
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.module.auth.model.UserSourceResource import UserSourceResource
    from app.module.calendar.imip.ImipMessage import ImipMessage
    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.model.CalResource import CalResource


class InterfaceApiAdminCalendar:
    """
    Interface for the calendar administration API (ApiAdminCalendar): resources, history of any calendar,
    removal of events and bookings, purge of deleted events and sharing (ACL) of any calendar.

    The administrator has no account in the domains: the settings of the domain concerned are loaded per call,
    and the user sources are read with their bind DN (a user source binding as the user cannot be read here).
    """

    def __init__(self, process_setting: ProcessSetting, default_domain_settings: dict) -> None:
        """
        :param process_setting: the process settings
        :type process_setting: ProcessSetting
        :param default_domain_settings: the default domain settings, the base of every domain's settings
        :type default_domain_settings: dict
        """
        self.process_setting = process_setting
        self._default_domain_settings = default_domain_settings
        self.module: ModuleCalendar = ModuleCalendar(process_setting, cache=sogo_cache(), agent=sogo_agent())
        self._event_serializer: CalEventSerializerDict = CalEventSerializerDict()
        self._calendars_serializer: CalCalendarsSerializerList = CalCalendarsSerializerList()

    def _domain_settings(self, domain: str) -> dict:
        """Settings of a domain, merged on top of the default domain settings."""
        return init_get_domain_settings(domain, self._default_domain_settings)

    @staticmethod
    def _admin_user(domain: str) -> User:
        """The user the user sources are queried as: nobody of the domain (bind DN of the user source)."""
        return User(uid="", domain=domain)

    #
    # Resources
    #
    def list_resources(self, domain: str) -> tuple[dict[str, Any], int]:
        """
        Every resource of the user sources of the domain with US_HAS_RESOURCE.

        :param domain: The domain
        :type domain: str
        :return: API response with the resources and the key of their calendar (None until first booked)
        :rtype: tuple[dict, int]
        """
        try:
            user_sources = ModuleUserSource.init_from_domain_settings(self._domain_settings(domain))
            resources: list[UserSourceResource] = user_sources.list_all_resources(self._admin_user(domain))
            calendar_keys: dict[str, str] = self.module.admin_resource_calendar_keys([resource.uid for resource in resources])
            data: list[dict[str, Any]] = []
            for resource in resources:
                data.append({
                    "uid": resource.uid,
                    "name": resource.cn,
                    "email": resource.email,
                    "us_uid": resource.source_id,
                    "max_bookings": resource.max_bookings,
                    "calendar_key": calendar_keys.get(resource.uid),
                })
            return create_api_base_response({"resources": data})
        except RequestException as ex:
            logger_api.error("Admin list_resources failed for domain %s: %s", domain, ex)
            return create_api_base_response(None, ex.error)

    def _require_resource(self, domain: str, resource_uid: str) -> tuple[CalResource, dict]:
        """The resource with this uid in the user sources of the domain, with the domain settings."""
        domain_settings: dict = self._domain_settings(domain)
        user_sources = ModuleUserSource.init_from_domain_settings(domain_settings)
        found = user_sources.find_resources_by_uid(self._admin_user(domain), [resource_uid], apply_visibility=False)
        if resource_uid not in found:
            raise RequestException(error=err.ERROR_CALENDAR_RESOURCE_NOT_FOUND)
        return to_calendar_resource(found[resource_uid]), domain_settings

    def remove_resource_from_event(self, domain: str, resource_uid: str, event_key: str) -> tuple[dict[str, Any], int]:
        """
        Take a resource off an event: its booking is deleted, it leaves the attendee list of the local copies,
        and the attendees get the update from the organizer when the organizer is local. The resource
        is never notified.

        :param domain: Domain of the resource
        :type domain: str
        :param resource_uid: Uid of the resource
        :type resource_uid: str
        :param event_key: Key of the event in the resource calendar
        :type event_key: str
        :return: API response with the event without the resource and whether the attendees were notified
        :rtype: tuple[dict, int]
        """
        try:
            resource, domain_settings = self._require_resource(domain, resource_uid)
            event, organizer_uid = self.module.admin_remove_resource(resource, event_key)
            notified: bool = False
            if organizer_uid is not None:
                notified = self._notify_as_organizer(organizer_uid, domain_settings, event)
            else:
                logger_api.info("Resource %s removed from event uid=%s: organizer not local, attendees not notified",
                                resource_uid, event.uid)
            return create_api_base_response({"event": self._event_serializer.serialize(event), "notified": notified})
        except RequestException as ex:
            logger_api.error("Admin remove_resource_from_event failed for %s event %s: %s", resource_uid, event_key, ex)
            return create_api_base_response(None, ex.error)

    def _notify_as_organizer(self, organizer_uid: str, domain_settings: dict, event: CalEvent) -> bool:
        """
        Send the updated event to its attendees from the organizer's account, best-effort.

        As for the reminders of the agent, there is no password: this relies on the domain relay
        accepting the submission (or on the SMTP master credentials).
        """
        try:
            organizer: User = User(uid=organizer_uid)
            organizer.mail = organizer_uid
            ModuleUserProfile(self.process_setting, domain_settings).get_user_profile(organizer)
            # The organizer's copy is read again, as for any REQUEST of an organizer (see ImipBuilder.build_request)
            messages: list[ImipMessage] = self.module.build_imip_requests(
                CalendarUser(user=organizer, owner=organizer),
                event.require_key,
                CalendarContactSettingsObj(domain_settings[CalendarContactSettings.subparent]),
            )
            if not messages:
                return False
            mail_outgoing: ModuleMailOutgoing = ModuleMailOutgoing(
                organizer, MailSettingsObj(domain_settings[MailSettings.subparent]), self.process_setting
            )
            ImipSender.send_all(mail_outgoing, messages)
            return True
        except Exception:  # pylint: disable=broad-exception-caught
            logger_api.exception("Could not notify the attendees of event uid=%s", event.uid)
            return False

    #
    # Calendars and events of anyone
    #
    def list_calendars(self, owner_uid: str) -> tuple[dict[str, Any], int]:
        """
        Calendars owned by a user or a resource.

        :param owner_uid: Owner uid
        :type owner_uid: str
        :return: API response with the calendars
        :rtype: tuple[dict, int]
        """
        try:
            return create_api_base_response(self._calendars_serializer.serialize(self.module.admin_list_calendars(owner_uid)))
        except RequestException as ex:
            logger_api.error("Admin list_calendars failed for %s: %s", owner_uid, ex)
            return create_api_base_response(None, ex.error)

    def list_events(self, admin_uid: str, owner_uid: str, calendar_key: str, start: datetime, end: datetime,  # pylint: disable=too-many-arguments,too-many-positional-arguments
                    include_deleted: bool) -> tuple[dict[str, Any], int]:
        """
        Every stored event of a calendar in [start, end], in full (never masked), deleted ones on demand.
        Private events included: each read is logged at info level (who read whose calendar, over which range).

        :return: API response with the events, each with ``is_deleted``
        :rtype: tuple[dict, int]
        """
        try:
            rows = self.module.admin_list_events(owner_uid, calendar_key, start, end, include_deleted)
            logger_api.info("Administrator %s read the events of calendar %s of %s from %s to %s (deleted included: %s)",
                            admin_uid, calendar_key, owner_uid, start.isoformat(), end.isoformat(), include_deleted)
            events: list[dict[str, Any]] = []
            for event, is_deleted in rows:
                event_dict: dict[str, Any] = self._event_serializer.serialize(event)
                event_dict["is_deleted"] = is_deleted
                events.append(event_dict)
            return create_api_base_response({"events": events})
        except RequestException as ex:
            logger_api.error("Admin list_events failed for %s calendar %s: %s", owner_uid, calendar_key, ex)
            return create_api_base_response(None, ex.error)

    def delete_event(self, owner_uid: str, calendar_key: str, event_key: str) -> tuple[dict[str, Any], int]:
        """
        Delete an event from one calendar only (e.g. free a resource), nobody is notified.

        :return: API response with the deleted event
        :rtype: tuple[dict, int]
        """
        try:
            event: CalEvent = self.module.admin_delete_event(owner_uid, calendar_key, event_key)
            return create_api_base_response(self._event_serializer.serialize(event))
        except RequestException as ex:
            logger_api.error("Admin delete_event failed for %s calendar %s event %s: %s", owner_uid, calendar_key, event_key, ex)
            return create_api_base_response(None, ex.error)

    def clean(self, owner_uid: str, calendar_key: str | None) -> tuple[dict[str, Any], int]:
        """
        Purge the deleted events of one calendar, or of every calendar of the owner. Cannot be undone.

        :return: API response with the number of rows purged
        :rtype: tuple[dict, int]
        """
        try:
            return create_api_base_response({"purged": self.module.admin_clean(owner_uid, calendar_key)})
        except RequestException as ex:
            logger_api.error("Admin clean failed for %s calendar %s: %s", owner_uid, calendar_key, ex)
            return create_api_base_response(None, ex.error)

    #
    # Sharing (ACL) of anyone's calendar: the rules of the owner's own sharing apply
    #
    def _as_owner(self, owner_uid: str, domain: str) -> InterfaceApiCalendarCalendar:
        """The calendar interface acting as the owner, with the settings of their domain.

        The owner is looked up in the user sources of domain (no visibility rule): their address comes from there,
        and an owner the domain does not know is refused (ERROR_CALENDAR_NOT_FOUND), so the settings of another
        domain never apply to their calendar.
        """
        domain_settings: dict = self._domain_settings(domain)
        found = ModuleUserSource.init_from_domain_settings(domain_settings).find_user_for_admin(self._admin_user(domain), owner_uid)
        if found is None:
            logger_api.info("Admin ACL: %s is not a user of domain %s", owner_uid, domain)
            raise RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
        record, us_settings = found
        owner: User = User(uid=owner_uid, domain=domain)
        mails = record.get(us_settings.US_MAIL[0]) or []
        owner.mail = str(mails[0]) if mails else owner_uid
        owner.source_id = us_settings.US_UID
        return InterfaceApiCalendarCalendar(self.process_setting, domain_settings, owner)

    def get_acl(self, owner_uid: str, domain: str, calendar_key: str) -> tuple[dict[str, Any], int]:
        """Sharing of a calendar, as GET /calendars/{key}/share for its owner."""
        try:
            return self._as_owner(owner_uid, domain).get_calendar_share(calendar_key)
        except RequestException as ex:
            return create_api_base_response(None, ex.error)

    def put_acl(self, owner_uid: str, domain: str, calendar_key: str, body: list[dict[str, Any]]) -> tuple[dict[str, Any], int]:
        """Replace the sharing of a calendar, as PUT /calendars/{key}/share for its owner."""
        try:
            return self._as_owner(owner_uid, domain).put_calendar_share(calendar_key, body)
        except RequestException as ex:
            return create_api_base_response(None, ex.error)

    def patch_acl(self, owner_uid: str, domain: str, calendar_key: str, body: list[dict[str, Any]]) -> tuple[dict[str, Any], int]:
        """Grant or change the rights of some users on a calendar, as PATCH /calendars/{key}/share for its owner."""
        try:
            return self._as_owner(owner_uid, domain).patch_calendar_share(calendar_key, body)
        except RequestException as ex:
            return create_api_base_response(None, ex.error)
