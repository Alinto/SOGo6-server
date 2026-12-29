from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from app.utils.api.external_url import build_external_url

from app.config.settings.DomainSettings import (
    CalendarContactSettings, CalendarContactSettingsObj, MailSettings, MailSettingsObj,
)
from app.config.settings.UserSettings import UserCalendarGeneralSettings, UserGeneralSettings
from app.interface.share.AnyoneChecker import AnyoneChecker
from app.module.admin.ModuleAdminConfig import ModuleAdminConfig
from app.interface.calendar.calendarResources import find_calendar_resources, to_calendar_resource
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.module.auth.model.UserSourceResource import UserSourceResource
from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.module.calendar.booking.ResourceBookingException import ResourceBookingException
from app.module.calendar.model.CalResource import CalResource
from app.factory.share.RepositoryAcl import AclEntry
from app.factory.share.shareCalendar import FULL_MODIFY_RIGHTS, ShareCalendar
from app.module.calendar.imip.ImipBuilder import ImipBuilder
from app.module.calendar.imip.ImipEmailBuilder import ImipEmailBuilder
from app.module.mail.ModuleMailOutgoing import ModuleMailOutgoing
from app.module.calendar.freebusy.FreeBusyEngine import FreeBusyPrefs
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.CalEventReminder import CalEventReminder
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalSyncResult import CalSyncResult
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.module.calendar.model.enums.CalendarSyncStatus import CalendarSyncStatus
from app.module.calendar.model.enums.ReminderMethod import ReminderMethod
from app.module.calendar.model.CalFreeBusyResult import CalFreeBusyResult
from app.module.calendar.serializer.CalCalendarDeserializerDict import CalCalendarDeserializerDict
from app.module.calendar.serializer.CalEventDeserializerDict import CalEventDeserializerDict
from app.module.calendar.serializer.CalEventSerializerDict import CalEventSerializerDict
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
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.datetime.DateTimeUtils import add_months
from app.utils.errors import ERROR_CALENDAR_JSON_PARSE_FAILED, ERROR_SHARE_TARGET_USER_NOT_FOUND
from app.utils.exceptions import RequestException
from app.utils.strings import get_domain_from_mail
from app.auth.User import User
from app.utils.logger.logger import logger_api
from app.utils import constants as cs

if TYPE_CHECKING:
    from email.message import EmailMessage

    from app.config.settings.ProcessSetting import ProcessSetting
    from app.module.calendar.imip.ImipMessage import ImipMessage
    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.source.CalendarSource import CalendarSource
    from app.utils.api.paginate_sort_filter import CollectionPaginateArgs, CustomPaginateResponse


class InterfaceApiCalendarCalendar:  # pylint: disable=too-many-instance-attributes,too-many-public-methods
    """Interface for all calendar operations (calendars, events, tasks, freebusy, reminders, external sync)."""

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
        self._events_serializer: CalEventsSerializerDict = CalEventsSerializerDict()
        self._event_serializer: CalEventSerializerDict = CalEventSerializerDict()
        self._event_deserializer: CalEventDeserializerDict = CalEventDeserializerDict()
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

    #
    # Calendars
    #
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
        untouched, and the other fields are ignored (see ModuleCalendar.split_personal_update).
        """
        try:
            source: CalendarSource = self.module.get_calendar(self.user, key)
            owner_update, personal = self.module.split_personal_update(self.user, source.calendar, body)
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

    #
    # Events
    #
    #
    # Resources
    #
    def _find_resources(self, emails: Iterable[str]) -> list[CalResource]:
        """Return the resources among the given attendee addresses, found in the user sources of the domain.

        Nothing is queried when no user source of the domain has resources (US_HAS_RESOURCE).
        The resource address kept is the attendee's one, so the calendar module matches it in the event.
        """
        return find_calendar_resources(self._user_source_module, self.user, emails)

    def _ensure_resource_accounts(self, resources: list[CalResource], invited_emails: Iterable[str]) -> None:
        """Create, the first time they are booked, the profile and personal calendar of the invited resources.

        A resource never logs in, so nothing was created for it at login (InterfaceAuthUser onboarding).
        Its profile is needed to show its calendar to the users subscribing to it.
        """
        invited: set[str] = {email.lower() for email in invited_emails}
        for resource in resources:
            if resource.email_key not in invited:
                continue
            profile_created: bool = False
            if not self._user_module.is_user_profile_present(resource.uid):
                resource_user: User = User(uid=resource.uid, cn=resource.name)
                resource_user.mail = resource.email
                resource_user.user_class = cs.USER_CLASS_RES
                self._user_module.create_user_profile(resource_user)
                profile_created = True
            calendar, calendar_created = self.module.ensure_resource_calendar(resource)
            if profile_created or calendar_created:
                self._user_module.add_folder_key(resource.uid, "CALENDAR", calendar.require_key, keep_existing=True)

    @staticmethod
    def _resource_emails(resources: list[CalResource]) -> set[str]:
        """Addresses of the resources, never sent any iMIP message (they answer by themselves)."""
        return {resource.email_key for resource in resources}

    @staticmethod
    def _booking_error_response(ex: ResourceBookingException) -> tuple[dict[str, Any], int]:
        """API response for a refused booking: the error, with the conflicting bookings in ``conflicts``."""
        response, status = create_api_base_response(None, ex.error)
        response["conflicts"] = [
            {
                "resource_email": conflict.resource_email,
                "resource_name": conflict.resource_name,
                "date_start": conflict.date_start.isoformat(),
                "date_end": conflict.date_end.isoformat(),
                "forceable": conflict.forceable,
            }
            for conflict in ex.conflicts
        ]
        return response, status

    #
    # Events
    #
    def create_event(self, calendar_key: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Create a new event in the given calendar, sending an iMIP invitation when it has attendees.

        The resources among the attendees are booked (accepted when free) and never get the invitation.
        ``force`` in the body forces a booking in conflict when the resource allows it (max bookings -1).
        """
        try:
            force: bool = bool(body.pop("force", False))
            calendar_user: CalendarUser = self._calendar_user_for(calendar_key)
            event: CalEvent = self._event_deserializer.deserialize(body)
            organizer: CalOrganizer = CalOrganizer(email=calendar_user.owner.mail)
            attendee_emails: list[str] = [attendee.email for attendee in event.attendees]
            resources: list[CalResource] = self._find_resources(attendee_emails)
            self._ensure_resource_accounts(resources, attendee_emails)
            created: CalEvent = self.module.create_event(calendar_user, calendar_key, event, organizer,
                                                         resources=resources, force=force)
            imip_msg: ImipMessage | None = ImipBuilder.build_request(created, exclude_emails=self._resource_emails(resources))
            if imip_msg is not None:
                self._send_imip(imip_msg)
            return create_api_base_response(self._event_serializer.serialize(created), code=201)
        except ResourceBookingException as ex:
            logger_api.info("create_event refused for user %s calendar %s: %s", self.user.uid, calendar_key, ex)
            return self._booking_error_response(ex)
        except RequestException as ex:
            logger_api.error("create_event failed for user %s calendar %s: %s", self.user.uid, calendar_key, ex)
            return create_api_base_response(None, ex.error)
        except (ValueError, KeyError) as exc:
            logger_api.error("Failed to parse event body for user %s calendar %s: %s", self.user.uid, calendar_key, exc)
            return create_api_base_response(None, ERROR_CALENDAR_JSON_PARSE_FAILED)

    def _send_imip(self, imip_msg: ImipMessage) -> None:
        """Send an iMIP message to each attendee individually, best-effort.

        iTIP delivers one copy per recipient: the To header then matches the actual recipient and a
        single unreachable address cannot sink the whole batch. The iCalendar payload still lists
        every attendee, as the standard requires. A delivery failure must never break the calendar
        operation that produced it - the event is already persisted, the invitation is a side effect.
        Errors are logged and swallowed per recipient.
        """
        for recipient in imip_msg.to_emails:
            try:
                single: ImipMessage = replace(imip_msg, to_emails=[recipient])
                email_message: EmailMessage = ImipEmailBuilder.build_email(single)
                self._mail_outgoing.send_raw_message(cs.DEFAULT_IDENTITY_KEY_VALUE, email_message)
            except Exception:  # pylint: disable=broad-exception-caught
                logger_api.exception(
                    "iMIP %s send failed for event %s to %s",
                    imip_msg.method.value, imip_msg.event.uid, recipient,
                )

    def get_event(self, event_key: str) -> tuple[dict[str, Any], int]:
        """Get a single event by key."""
        try:
            calendar_user: CalendarUser = self._event_user_for(event_key)
            event: CalEvent = self.module.get_event(calendar_user, event_key)
            event_dict: dict[str, Any] = self._event_serializer.serialize(event)
            event_dict["rights"] = self._permissions_serializer.serialize(
                self.module.get_event_permissions(calendar_user, event_key),
            )
            return create_api_base_response(event_dict)
        except RequestException as ex:
            logger_api.error("get_event failed for user %s event %s: %s", self.user.uid, event_key, ex)
            return create_api_base_response(None, ex.error)

    def patch_event(self, event_key: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Apply partial updates to an event.

        The resources still invited are booked again on the new state of the event; ``force`` in the
        body forces a booking in conflict when the resource allows it (max bookings -1).
        """
        try:
            force: bool = bool(body.pop("force", False))
            calendar_user: CalendarUser = self._event_user_for(event_key)
            existing: CalEvent = self.module.get_event(calendar_user, event_key)
            # Resources removed by the update are looked up too, so their copy is found and deleted
            previous_emails: list[str] = [attendee.email for attendee in existing.attendees]
            event_update: CalEvent = self._event_deserializer.deserialize_with_update(existing, body)
            organizer: CalOrganizer = CalOrganizer(email=calendar_user.owner.mail)
            attendee_emails: list[str] = [attendee.email for attendee in event_update.attendees]
            resources: list[CalResource] = self._find_resources(previous_emails + attendee_emails)
            if event_update.is_organized_by(calendar_user.owner.mail) or not event_update.organizer:
                self._ensure_resource_accounts(resources, attendee_emails)
            updated: CalEvent = self.module.update_event(calendar_user, event_key, event_update, organizer,
                                                         resources=resources, force=force)
            # Only the organizer notifies attendees: a non-organizer attendee editing their own copy
            # (e.g. their personal reminders) must not send a REQUEST in the organizer's name.
            if updated.is_organized_by(calendar_user.owner.mail):
                imip_msg: ImipMessage | None = ImipBuilder.build_request(updated, exclude_emails=self._resource_emails(resources))
                if imip_msg is not None:
                    self._send_imip(imip_msg)
            return create_api_base_response(self._event_serializer.serialize(updated))
        except ResourceBookingException as ex:
            logger_api.info("patch_event refused for user %s event %s: %s", self.user.uid, event_key, ex)
            return self._booking_error_response(ex)
        except RequestException as ex:
            logger_api.error("patch_event failed for user %s event %s: %s", self.user.uid, event_key, ex)
            return create_api_base_response(None, ex.error)
        except (ValueError, KeyError) as exc:
            logger_api.error("Failed to parse patch body for user %s event %s: %s", self.user.uid, event_key, exc)
            return create_api_base_response(None, ERROR_CALENDAR_JSON_PARSE_FAILED)

    def set_attendance_status(self, event_key: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Set the current user's attendance status for an event.

        :param event_key: Opaque key of the event in the user's calendar.
        :param body: Validated request body with ``status`` (accepted / declined / tentative / delegated)
            and ``sequence``, the event revision the client was shown.
        :return: API envelope with the updated event, plus HTTP status code.
        """
        try:
            attendance: AttendeeStatus = AttendeeStatus(body["status"])
            recurrence_id: datetime | None = body.get("recurrence_id")
            calendar_user: CalendarUser = self._event_user_for(event_key)
            updated: CalEvent = self.module.set_attendance_status(
                calendar_user=calendar_user,
                event_key=event_key,
                status=attendance,
                sequence=body["sequence"],
                recurrence_id=recurrence_id,
            )
            imip_msg: ImipMessage | None = ImipBuilder.build_reply(updated, calendar_user)
            if imip_msg is not None:
                self._send_imip(imip_msg)
            return create_api_base_response(self._event_serializer.serialize(updated))
        except RequestException as ex:
            logger_api.error("set_attendance_status failed for user %s event %s: %s", self.user.uid, event_key, ex)
            return create_api_base_response(None, ex.error)
        except ValueError as exc:
            logger_api.error("Invalid attendance status value for event %s: %s", event_key, exc)
            return create_api_base_response(None, ERROR_CALENDAR_JSON_PARSE_FAILED)

    def delete_event(self, event_key: str) -> tuple[dict[str, Any], int]:
        """Delete an event, sending an iMIP cancellation to attendees when the organizer deletes it.

        Resources get no cancellation: their copy is soft-deleted, which frees the slot.
        """
        try:
            calendar_user: CalendarUser = self._event_user_for(event_key)
            resources: list[CalResource] = []
            if self._user_source_module.has_resource_source():
                existing: CalEvent = self.module.get_event(calendar_user, event_key)
                resources = self._find_resources(attendee.email for attendee in existing.attendees)
            cancelled: CalEvent | None = self.module.delete_event(calendar_user, event_key, resources=resources)
            if cancelled is not None:
                imip_msg: ImipMessage | None = ImipBuilder.build_cancel(cancelled, exclude_emails=self._resource_emails(resources))
                if imip_msg is not None:
                    self._send_imip(imip_msg)
            return create_api_base_response(None)
        except RequestException as ex:
            logger_api.error("delete_event failed for user %s event %s: %s", self.user.uid, event_key, ex)
            return create_api_base_response(None, ex.error)

    def get_events(self, key: str | None, query_args: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """List events in a calendar, applying optional date range and search filters.

        When no dates are provided and there is no search query, defaults to the current calendar day (UTC).

        :param key: Calendar key, or None to query all user calendars.
        :param query_args: Parsed query arguments: ``start_date_time``, ``end_date_time``, ``search``,
            ``only_subscribe``, ``categories`` (all optional).
        :return: API envelope with ``events`` list and ``total_count``, plus HTTP status code.
        """
        try:
            start: datetime | None = query_args.get("start_date_time")
            end: datetime | None = query_args.get("end_date_time")
            search: str | None = query_args.get("search")
            if search is None and start is None and end is None:
                today = datetime.now(timezone.utc).date()
                start = datetime(today.year, today.month, today.day, 0, 0, 0, tzinfo=timezone.utc)
                end = datetime(today.year, today.month, today.day, 23, 59, 59, tzinfo=timezone.utc)
            calendar_user: CalendarUser = self._calendar_user_for(key) if key else CalendarUser(user=self.user, owner=self.user)
            subscribed_keys: set[str] | None = self._subscribed_calendar_keys() if query_args.get("only_subscribe") else None
            events: list[CalEvent] = self.module.get_all_events(calendar_user, start, end, search, key, subscribed_keys,
                                                                categories=query_args.get("categories"))
            event_list: list[dict[str, Any]] = self._events_serializer.serialize(events)
            return create_api_base_response({"events": event_list, "total_count": len(event_list)})
        except RequestException as ex:
            logger_api.error("get_events failed for user %s, calendar %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def _subscribed_calendar_keys(self) -> set[str]:
        """Return the calendar keys displayed under folders.CALENDAR (any of OWNER/SUBS/EXT/...).

        ``folders`` is the raw JSON blob from sogo_user_profile: ``{"CALENDAR": {"OWNER": {key: {"display": bool}, ...},
        "SUBS": {key: {"display": bool, "name": str}, ...}, ...}}`` (an entry may still be a bare bool in
        the legacy format).
        Only the "CALENDAR" branch is relevant here; every sub-group is scanned generically so a
        calendar counts as subscribed regardless of which group (owned, shared, external) it lives in.
        """
        calendar_groups: dict[str, Any] = self.user.folders.get("CALENDAR", {})
        return {
            calendar_key
            for group in calendar_groups.values()
            if isinstance(group, dict)
            for calendar_key, entry in group.items()
            if entry is True or (isinstance(entry, dict) and entry.get("display") is True)
        }

    #
    # Shared calendars - subscriptions
    #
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

    #
    # Tasks
    #
    def get_tasks(self, key: str | None, query_args: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """List VTODO tasks in a calendar with optional date range and search filters.

        When no date bounds are provided, defaults to 3 months ago -> 9 months ahead.

        :param key: Calendar key, or None to query all user calendars.
        :type key: str | None
        :param query_args: Parsed query arguments: ``start_date_time``, ``end_date_time``, ``search``,
            ``only_subscribe``, ``categories`` (all optional). With ``only_subscribe``, only the tasks of
            the calendars checked in folders.CALENDAR are returned, as for the events.
        :type query_args: dict
        :return: API envelope with ``tasks`` list and ``total_count``, plus HTTP status code.
        :rtype: tuple[dict, int]
        """
        try:
            now = datetime.now(timezone.utc)
            start: datetime = query_args.get("start_date_time") or add_months(now, -3)
            end: datetime = query_args.get("end_date_time") or add_months(now, 9)
            search: str | None = query_args.get("search")
            calendar_user: CalendarUser = self._calendar_user_for(key) if key else CalendarUser(user=self.user, owner=self.user)
            subscribed_keys: set[str] | None = self._subscribed_calendar_keys() if query_args.get("only_subscribe") else None
            tasks: list[CalEvent] = self.module.get_all_tasks(calendar_user, start, end, search, key, subscribed_keys,
                                                              categories=query_args.get("categories"))
            task_list: list[dict[str, Any]] = [self._task_serializer.serialize(t) for t in tasks]
            return create_api_base_response({"tasks": task_list, "total_count": len(task_list)})
        except RequestException as ex:
            logger_api.error("get_tasks failed for user %s, calendar %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def create_task(self, calendar_key: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Create a new VTODO in the given calendar."""
        try:
            task: CalEvent = self._task_deserializer.deserialize(body)
            created: CalEvent = self.module.create_task(self._calendar_user_for(calendar_key), calendar_key, task)
            return create_api_base_response(self._task_serializer.serialize(created), code=201)
        except RequestException as ex:
            logger_api.error("create_task failed for user %s calendar %s: %s", self.user.uid, calendar_key, ex)
            return create_api_base_response(None, ex.error)
        except (ValueError, KeyError) as exc:
            logger_api.error("Failed to parse task body for user %s calendar %s: %s", self.user.uid, calendar_key, exc)
            return create_api_base_response(None, ERROR_CALENDAR_JSON_PARSE_FAILED)

    def get_task(self, task_key: str) -> tuple[dict[str, Any], int]:
        """Get a single VTODO by key."""
        try:
            task: CalEvent = self.module.get_task(self._event_user_for(task_key), task_key)
            return create_api_base_response(self._task_serializer.serialize(task))
        except RequestException as ex:
            logger_api.error("get_task failed for user %s task %s: %s", self.user.uid, task_key, ex)
            return create_api_base_response(None, ex.error)

    def patch_task(self, task_key: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Apply partial updates to a VTODO."""
        try:
            calendar_user: CalendarUser = self._event_user_for(task_key)
            existing: CalEvent = self.module.get_task(calendar_user, task_key)
            task_update: CalEvent = self._task_deserializer.deserialize_with_update(existing, body)
            updated: CalEvent = self.module.update_task(calendar_user, task_key, task_update)
            return create_api_base_response(self._task_serializer.serialize(updated))
        except RequestException as ex:
            logger_api.error("patch_task failed for user %s task %s: %s", self.user.uid, task_key, ex)
            return create_api_base_response(None, ex.error)
        except (ValueError, KeyError) as exc:
            logger_api.error("Failed to parse patch body for user %s task %s: %s", self.user.uid, task_key, exc)
            return create_api_base_response(None, ERROR_CALENDAR_JSON_PARSE_FAILED)

    def delete_task(self, task_key: str) -> tuple[dict[str, Any], int]:
        """Delete a VTODO."""
        try:
            self.module.delete_task(self._event_user_for(task_key), task_key)
            return create_api_base_response(None)
        except RequestException as ex:
            logger_api.error("delete_task failed for user %s task %s: %s", self.user.uid, task_key, ex)
            return create_api_base_response(None, ex.error)

    #
    # Reminders
    #
    def get_reminders(self, query_args: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Return currently active reminders for the current user."""
        try:
            method_str: str | None = query_args.get("method")
            method: ReminderMethod | None = ReminderMethod(method_str) if method_str else None
            lookahead: int = query_args.get("lookahead", 0)
            reminders: list[CalEventReminder] = self.module.get_reminders(
                calendar_user=CalendarUser(user=self.user, owner=self.user), method=method, lookahead_minutes=lookahead,
            )
            reminder_list: list[dict[str, Any]] = [self._reminder_serializer.serialize(r) for r in reminders]
            return create_api_base_response({"reminders": reminder_list, "total_count": len(reminder_list)})
        except RequestException as ex:
            logger_api.error("get_reminders failed for user %s: %s", self.user.uid, ex)
            return create_api_base_response(None, ex.error)
        except ValueError as exc:
            logger_api.error("Invalid reminder query for user %s: %s", self.user.uid, exc)
            return create_api_base_response(None, ERROR_CALENDAR_JSON_PARSE_FAILED)

    #
    # FreeBusy
    #
    def _user_timezone(self, uid: str) -> str:
        """Return the user's IANA timezone (``SOGO_U_TIMEZONE``), defaulting to UTC."""
        raw_gen: dict = self._user_module.get_partial_user_preferences(uid, UserGeneralSettings.subparent.lower())
        return raw_gen.get(UserGeneralSettings.subparent, {}).get("SOGO_U_TIMEZONE", "UTC")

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

    def _compute_freebusy(self, target_uids: list[str], start: datetime, end: datetime) -> dict:
        """Compute free/busy periods for each uid and return a dict keyed by uid.

        A resource is busy according to its maximum simultaneous bookings, not to its user preferences
        (it has none of its own: no working hours). A resource is found by its uid or by its address
        (the event form asks for its attendees by address).
        """
        resources: dict[str, UserSourceResource] = {}
        if self._user_source_module.has_resource_source():
            resources = self._user_source_module.find_resources_by_uid(self.user, target_uids)
            by_email: list[str] = [uid for uid in target_uids if uid not in resources and "@" in uid]
            if by_email:
                found: dict[str, UserSourceResource] = self._user_source_module.find_resources_by_email(self.user, by_email)
                resources.update({uid: found[uid.lower()] for uid in by_email if uid.lower() in found})
        periods_by_uid = {}
        for uid in target_uids:
            if uid in resources:
                periods_by_uid[uid] = self.module.get_freebusy(uid, start, end, FreeBusyPrefs(),
                                                               resource=to_calendar_resource(resources[uid]))
                continue
            prefs = self._load_freebusy_prefs(uid)
            periods_by_uid[uid] = self.module.get_freebusy(uid, start, end, prefs)
        return periods_by_uid

    def get_freebusy(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Compute free/busy periods for a list of target users and return them as JSON.

        :param body: Validated request body with ``target_uids`` (list of user UIDs), ``start`` and ``end`` datetimes.
        :type body: dict
        :return: API envelope with free/busy periods keyed by UID, plus HTTP status code.
        :rtype: tuple[dict, int]
        """
        try:
            target_uids: list[str] = body["target_uids"]
            start: datetime = body["start"]
            end: datetime = body["end"]
            periods_by_uid = self._compute_freebusy(target_uids, start, end)
            result = CalFreeBusyResult(periods_by_uid=periods_by_uid, start=start, end=end)
            return create_api_base_response(self._freebusy_serializer.serialize(result))
        except RequestException as ex:
            logger_api.error("get_freebusy failed for user %s: %s", self.user.uid, ex)
            return create_api_base_response(None, ex.error)

    #
    # External calendars
    #
    def create_external_calendar(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Create a new external ICS calendar subscription via the common create_calendar flow.

        :param body: Validated request body with ``name``, ``url``, optional ``color`` and ``sync_interval_minutes``.
        :type body: dict
        :return: API envelope with the created calendar, plus HTTP status code.
        :rtype: tuple[dict, int]
        """
        try:
            cal: CalCalendar = CalCalendar(
                user_uid=self.user.uid,
                name=body["name"],
                color=body.get("color"),
                source_type=CalendarSourceType.ICS,
                sync_config={
                    "url": body["url"],
                    "sync_interval_minutes": body.get("sync_interval_minutes", 60),
                    "sync_status": CalendarSyncStatus.PENDING.value,
                },
            )
            created: CalCalendar = self.module.create_calendar(self.user, cal)

            # Add the external calendar key to the user's folders under "EXT"
            if created.key:
                self._user_module.add_folder_key(self.user.uid, "CALENDAR", created.key, owner_key="EXT")

            return create_api_base_response(self._calendar_serializer.serialize(created), code=201)
        except RequestException as ex:
            logger_api.error("create_external_calendar failed for user %s: %s", self.user.uid, ex)
            return create_api_base_response(None, ex.error)

    def sync_external_calendar(self, key: str) -> tuple[dict[str, Any], int]:
        """Enqueue a manual sync of an external ICS calendar and return its ``job_id`` (202).

        The sync runs in the background; the caller polls ``GET /jobs/<job_id>`` for the counters,
        or ``GET /external-calendars/<key>/sync`` for the durable sync status.
        """
        try:
            job_id: str = self.module.enqueue_sync(self.user, key)
            return create_api_base_response({"job_id": job_id}, code=202)
        except RequestException as ex:
            logger_api.error("sync_external_calendar failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def get_sync_status(self, key: str) -> tuple[dict[str, Any], int]:
        """Return the sync status for an external calendar."""
        try:
            status = self.module.get_sync_status(self.user, key)
            return create_api_base_response(self._sync_status_serializer.serialize(status))
        except RequestException as ex:
            logger_api.error("get_sync_status failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    #
    # Import / Export
    #
    def export_calendar(self, key: str, query_args: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Enqueue an ICS export as an Agent job and return its ``job_id``.

        The export always runs in the background: the response carries a
        ``job_id`` (202). The caller polls ``GET /jobs/<job_id>`` until SUCCESS
        then fetches ``GET /jobs/<job_id>/result``.

        :param key: Opaque calendar key.
        :param query_args: Validated query string - ``start_date_time`` /
            ``end_date_time`` bounds.
        :return: API envelope with ``{"job_id": "..."}`` and status 202, or the
            standard error envelope on failure.
        """
        try:
            date_start: datetime | None = query_args.get("start_date_time")
            date_end: datetime | None = query_args.get("end_date_time")
            job_id: str = self.module.export_calendar(
                self.user, key, date_start=date_start, date_end=date_end,
            )
            return create_api_base_response({"job_id": job_id}, code=202)
        except RequestException as ex:
            logger_api.error("export_calendar failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def import_calendar(self, key: str, ics_text: str, is_async: bool = True) -> tuple[dict[str, Any], int]:
        """Import an ICS payload into a calendar, optionally synchronously or asynchronously.

        When ``is_async=True`` (default), enqueues an Agent job and returns a ``job_id`` (202).
        The caller polls ``GET /jobs/<job_id>`` until SUCCESS; the import counters are then
        available in the job's ``result``.

        When ``is_async=False``, applies the import synchronously and returns the counters
        immediately (200).

        :param key: Opaque calendar key.
        :param ics_text: Decoded VCALENDAR text.
        :param is_async: Whether to run the import asynchronously (default: True).
        :return: API envelope with counters and status 200 (sync), or job_id and status 202 (async).
        """
        try:
            result = self.module.import_calendar(self.user, key, ics_text, is_async=is_async)
            if is_async:
                return create_api_base_response({"job_id": result}, code=202)
            if isinstance(result, CalSyncResult):
                return create_api_base_response(result.to_dict())
            raise TypeError("Expected CalSyncResult for sync import")
        except RequestException as ex:
            logger_api.error("import_calendar failed for user %s key %s is_async %s: %s", self.user.uid, key, is_async, ex)
            return create_api_base_response(None, ex.error)

    #
    # Public subscription
    #
    def enable_subscription(self, key: str) -> tuple[dict[str, Any], int]:
        """Activate the public .ics subscription and return its token and absolute URL.

        The module refuses when the user's domain disables the public link feature
        (``SOGO_D_CALENDAR_PUBLIC_LINK_ENABLED``).
        """
        try:
            token: str = self.module.enable_subscription(self.user, key, self.settings)
            return create_api_base_response({"share_token": token, "public_url": self._public_url(token)})
        except RequestException as ex:
            logger_api.error("enable_subscription failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def disable_subscription(self, key: str) -> tuple[dict[str, Any], int]:
        """Revoke the public .ics subscription and return the updated calendar."""
        try:
            self.module.disable_subscription(self.user, key)
            source: CalendarSource = self.module.get_calendar(self.user, key)
            cal_dict: dict[str, Any] = self._calendar_serializer.serialize(source.calendar)
            cal_dict["public_url"] = self._public_url(source.calendar.share_token)
            return create_api_base_response(cal_dict)
        except RequestException as ex:
            logger_api.error("disable_subscription failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def export_public_calendar(self, token: str) -> tuple[str, int, dict[str, str]] | tuple[dict[str, Any], int]:
        """Serve the full calendar as ``text/calendar`` for a public subscription token.

        Unauthenticated path - the token is the capability. Returns the standard error
        envelope (404) when the token does not match an active subscription, or when the
        calendar owner's domain disables public links. The caller being anonymous, the
        relevant domain settings are the owner's ones: the owner is resolved from the token
        first, then their domain settings are loaded and handed to the export.
        """
        try:
            owner_uid: str = self.module.get_calendar_by_share_token(token).user_uid
            owner_settings: CalendarContactSettingsObj = self._calendar_settings_by_uid(owner_uid)
            ics_text: str = self.module.export_by_share_token(token, owner_settings)
            return ics_text, 200, {"Content-Type": "text/calendar; charset=utf-8"}
        except RequestException as ex:
            # An unknown token is a normal 404, not an anomaly - no log (and never log the
            # token itself, it is a secret capability).
            return create_api_base_response(None, ex.error)

    def _calendar_settings_by_uid(self, user_uid: str) -> CalendarContactSettingsObj:
        """Typed calendar domain settings of the domain owning ``user_uid``.

        Used by the anonymous public fetch, where the relevant domain is the calendar owner's
        one (not the caller's). A domainless uid resolves like an unknown domain:
        get_one_domain_setting falls back to the default domain settings when no row matches.
        """
        config_module: ModuleAdminConfig = ModuleAdminConfig(self._process_setting)
        domain: str = get_domain_from_mail(user_uid) or ""
        raw: dict = config_module.get_one_domain_setting(domain)["settings"]
        return CalendarContactSettingsObj(raw[CalendarContactSettings.subparent])

    #
    # Calendar sharing
    #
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
