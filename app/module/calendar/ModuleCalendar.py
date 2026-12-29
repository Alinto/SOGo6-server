from __future__ import annotations

from datetime import datetime
from functools import cached_property
from typing import TYPE_CHECKING

from app.module.calendar.CalendarConst import DEFAULT_CALENDAR_NAME
from app.module.calendar.attendance.AttendanceEngine import AttendanceEngine
from app.module.calendar.freebusy.FreeBusyEngine import FreeBusyPrefs
from app.module.calendar.imip.ImipBuilder import ImipBuilder
from app.module.calendar.imip.ImipProcessor import ImipProcessor
from app.module.calendar.acl.CalendarAclEngine import CalendarAclEngine
from app.factory.share.RepositoryAcl import AclEntry
from app.factory.share.shareCalendar import ShareCalendar
from app.module.calendar.file.EventFileProcessor import EventFileProcessor
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalendarPermissions import CalendarPermissions
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.enums.CalendarPermissionAction import CalendarPermissionAction
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.CalEventReminder import CalEventReminder
from app.module.calendar.model.CalSyncResult import CalSyncResult
from app.module.calendar.model.CalSyncStatus import CalSyncStatus
from app.module.calendar.model.enums.ReminderMethod import ReminderMethod
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.source.CalendarSources import CalendarSources
from app.manager.storage.StorageSource import StorageSource
from app.module.common_module import get_sogo6_database
from app.utils.module.importManager import import_and_instantiate_manager
from app.auth.User import User
from app.module.calendar.calendar.CalendarProcessor import CalendarProcessor
from app.module.calendar.acl.CalendarShareProcessor import CalendarShareProcessor
from app.module.calendar.event.EventProcessor import EventProcessor
from app.module.calendar.task.TaskProcessor import TaskProcessor
from app.module.calendar.transfer.CalendarImportExportProcessor import CalendarImportExportProcessor
from app.module.calendar.subscription.PublicSubscriptionProcessor import PublicSubscriptionProcessor
from app.module.calendar.sync.ExternalCalendarProcessor import ExternalCalendarProcessor
from app.module.calendar.reminder.ReminderProcessor import ReminderProcessor
from app.module.calendar.freebusy.FreeBusyProcessor import FreeBusyProcessor
from app.module.calendar.booking.ResourceProcessor import ResourceProcessor
from app.module.calendar.admin.CalendarAdminProcessor import CalendarAdminProcessor

if TYPE_CHECKING:
    from collections.abc import Iterable

    from app.config.settings.DomainSettings import CalendarContactSettingsObj
    from app.factory.share.anyone_scope import AnyoneScope
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.manager.agent.ClientAgent import ClientAgent
    from app.manager.cache.ClientRedis import ClientRedis
    from app.manager.db.ClientSQL import ClientSQL
    from app.manager.storage.ClientStorage import ClientStorage
    from app.module.calendar.imip.ImipMessage import ImipMessage
    from app.module.calendar.model.CalEventFile import CalEventFile
    from app.module.calendar.model.CalFreeBusyPeriod import CalFreeBusyPeriod
    from app.module.calendar.model.CalResource import CalResource
    from app.module.calendar.source.CalendarSource import CalendarSource


class ModuleCalendar:  # pylint: disable=too-many-public-methods,too-many-instance-attributes
    """Module for calendar and event operations."""

    def __init__(
        self, process_settings: ProcessSetting,
        cache: ClientRedis | None = None, agent: ClientAgent | None = None,
    ) -> None:
        self._db: ClientSQL = get_sogo6_database(process_settings)
        self._db.connect()
        self._cache: ClientRedis | None = cache
        self._agent: ClientAgent | None = agent
        self._acl: CalendarAclEngine = CalendarAclEngine(share=ShareCalendar(self._db))
        self._sources: CalendarSources = CalendarSources(self._db, acl=self._acl)
        self._imip: ImipProcessor = ImipProcessor(self._sources, cache=cache)
        storage: ClientStorage = import_and_instantiate_manager(
            module_path="app.manager.storage",
            module_and_class_name=f"ClientStorage{process_settings.SOGO_P_STORAGE_TYPE.capitalize()}",
            module_args={"process_setting": process_settings, "source": StorageSource.CALENDAR, "db": self._db},
        )
        self._files: EventFileProcessor = EventFileProcessor(storage, sources=self._sources, acl=self._acl)
        self._imip_builder: ImipBuilder = ImipBuilder(storage, sources=self._sources)

    def __del__(self) -> None:
        if hasattr(self, "_db"):
            self._db.close()

    def set_anyone_scope(self, scope: AnyoneScope | None) -> None:
        """
        Give the scope of the user of the request: the "anyone" shares of the owners they can see in the
        address book apply to them (see Share.set_anyone_scope). Without it, "anyone" grants nothing.

        :param scope: The scope of the user of the request
        :type scope: AnyoneScope | None
        """
        self._acl.set_anyone_scope(scope)

    def create_personal_calendar(
        self, user_uid: str, name: str = DEFAULT_CALENDAR_NAME, tz: str = "UTC", is_resource: bool = False
    ) -> CalCalendar:
        """See CalendarProcessor.create_personal_calendar."""
        return self._calendars.create_personal_calendar(user_uid=user_uid, name=name, tz=tz, is_resource=is_resource)

    #
    # Resources
    #
    def ensure_resource_calendar(self, resource: CalResource) -> tuple[CalCalendar, bool]:
        """See ResourceProcessor.ensure_resource_calendar."""
        return self._bookings.ensure_resource_calendar(resource=resource)

    #
    # Calendars
    #
    @staticmethod
    def with_personal_settings(user: User, calendar: CalCalendar) -> CalCalendar:
        """See CalendarProcessor.with_personal_settings."""
        return CalendarProcessor.with_personal_settings(user=user, calendar=calendar)

    @staticmethod
    def split_personal_update(user: User, calendar: CalCalendar, update: dict) -> tuple[dict, dict]:
        """See CalendarProcessor.split_personal_update."""
        return CalendarProcessor.split_personal_update(user=user, calendar=calendar, update=update)

    def get_all_calendars(self, user: User) -> list[CalCalendar]:
        """See CalendarProcessor.get_all_calendars."""
        return self._calendars.get_all_calendars(user=user)

    def get_all_owned_calendars(self, user: User) -> list[CalCalendar]:
        """See CalendarProcessor.get_all_owned_calendars."""
        return self._calendars.get_all_owned_calendars(user=user)

    def get_shared_calendars(self, user: User, owner_uid: str | None = None) -> list[CalCalendar]:
        """See CalendarProcessor.get_shared_calendars."""
        return self._calendars.get_shared_calendars(user=user, owner_uid=owner_uid)

    def require_subscribable(self, user: User, key: str) -> CalCalendar:
        """See CalendarProcessor.require_subscribable."""
        return self._calendars.require_subscribable(user=user, key=key)

    def get_calendar(self, user: User, key: str) -> CalendarSource:
        """See CalendarProcessor.get_calendar."""
        return self._calendars.get_calendar(user=user, key=key)

    def get_displayed_calendar(self, user: User, key: str) -> CalCalendar:
        """See CalendarProcessor.get_displayed_calendar."""
        return self._calendars.get_displayed_calendar(user=user, key=key)

    def get_event_calendar(self, user: User, event_key: str) -> CalCalendar:
        """See CalendarProcessor.get_event_calendar."""
        return self._calendars.get_event_calendar(user=user, event_key=event_key)

    def create_calendar(self, user: User, cal: CalCalendar) -> CalCalendar:
        """See CalendarProcessor.create_calendar."""
        return self._calendars.create_calendar(user=user, cal=cal)

    def update_calendar(self, user: User, key: str, calendar: CalCalendar) -> CalCalendar:
        """See CalendarProcessor.update_calendar."""
        return self._calendars.update_calendar(user=user, key=key, calendar=calendar)

    def delete_calendar(self, user: User, key: str) -> list[str]:
        """See CalendarProcessor.delete_calendar."""
        return self._calendars.delete_calendar(user=user, key=key)

    #
    # Calendar sharing
    #
    def get_calendar_share(self, user: User, key: str) -> list[AclEntry]:
        """See CalendarShareProcessor.get_calendar_share."""
        return self._calendar_shares.get_calendar_share(user=user, key=key)

    def grant_calendar_share(self, user: User, key: str, target_uids: list[str]) -> list[AclEntry]:
        """See CalendarShareProcessor.grant_calendar_share."""
        return self._calendar_shares.grant_calendar_share(user=user, key=key, target_uids=target_uids)

    def patch_calendar_share(self, user: User, key: str, users: list[dict]) -> list[AclEntry]:
        """See CalendarShareProcessor.patch_calendar_share."""
        return self._calendar_shares.patch_calendar_share(user=user, key=key, users=users)

    def put_calendar_share(self, user: User, key: str, users: list[dict]) -> list[AclEntry]:
        """See CalendarShareProcessor.put_calendar_share."""
        return self._calendar_shares.put_calendar_share(user=user, key=key, users=users)

    #
    # Events - CRUD
    #
    def create_event(  # pylint: disable=too-many-arguments
        self, calendar_user: CalendarUser, calendar_key: str, event: CalEvent, organizer: CalOrganizer,
        resources: list[CalResource] | None = None, force: bool = False,
    ) -> CalEvent:
        """See EventProcessor.create_event."""
        return self._events.create_event(
            calendar_user=calendar_user,
            calendar_key=calendar_key,
            event=event,
            organizer=organizer,
            resources=resources,
            force=force,
        )

    def get_event(
        self, calendar_user: CalendarUser, event_key: str,
        action: CalendarPermissionAction = CalendarPermissionAction.VIEW,
    ) -> CalEvent:
        """See EventProcessor.get_event."""
        return self._events.get_event(calendar_user=calendar_user, event_key=event_key, action=action)

    def get_event_permissions(self, calendar_user: CalendarUser, event_key: str) -> CalendarPermissions:
        """See EventProcessor.get_event_permissions."""
        return self._events.get_event_permissions(calendar_user=calendar_user, event_key=event_key)

    def update_event(  # pylint: disable=too-many-arguments
        self, calendar_user: CalendarUser, event_key: str, event_update: CalEvent, organizer: CalOrganizer,
        keep_attendee_changes: bool = False, keep_occurrence_times: bool = False,
        resources: list[CalResource] | None = None, force: bool = False,
    ) -> CalEvent:
        """See EventProcessor.update_event."""
        return self._events.update_event(
            calendar_user=calendar_user,
            event_key=event_key,
            event_update=event_update,
            organizer=organizer,
            keep_attendee_changes=keep_attendee_changes,
            keep_occurrence_times=keep_occurrence_times,
            resources=resources,
            force=force,
        )

    def delete_event(
        self, calendar_user: CalendarUser, event_key: str, resources: list[CalResource] | None = None
    ) -> CalEvent | None:
        """See EventProcessor.delete_event."""
        return self._events.delete_event(calendar_user=calendar_user, event_key=event_key, resources=resources)

    def get_all_events(
        self,
        calendar_user: CalendarUser,
        start: datetime | None,
        end: datetime | None,
        search: str | None,
        calendar_key: str | None = None,
        subscribed_keys: set[str] | None = None,
        expand: bool = True,
        object_names: list[str] | None = None,
    ) -> list[CalEvent]:
        """See EventProcessor.get_all_events."""
        return self._events.get_all_events(
            calendar_user=calendar_user,
            start=start,
            end=end,
            search=search,
            calendar_key=calendar_key,
            subscribed_keys=subscribed_keys,
            expand=expand,
            object_names=object_names,
        )

    def get_all_events_overlapping(
        self,
        calendar_user: CalendarUser,
        calendar_key: str,
        start: datetime | None,
        end: datetime | None,
        expand: bool,
        object_names: list[str] | None = None,
    ) -> list[CalEvent]:
        """See EventProcessor.get_all_events_overlapping."""
        return self._events.get_all_events_overlapping(
            calendar_user=calendar_user,
            calendar_key=calendar_key,
            start=start,
            end=end,
            expand=expand,
            object_names=object_names,
        )

    #
    # Attendance
    #
    def set_attendance_status(
        self, calendar_user: CalendarUser, event_key: str, status: AttendeeStatus, sequence: int,
        recurrence_id: datetime | None = None, proposed_date_start: datetime | None = None,
    ) -> CalEvent:
        """See EventProcessor.set_attendance_status."""
        return self._events.set_attendance_status(
            calendar_user=calendar_user,
            event_key=event_key,
            status=status,
            sequence=sequence,
            recurrence_id=recurrence_id,
            proposed_date_start=proposed_date_start,
        )

    def propose_new_time(
        self, calendar_user: CalendarUser, event_key: str, date_start: datetime, sequence: int,
        recurrence_id: datetime | None = None,
    ) -> CalEvent:
        """See EventProcessor.propose_new_time."""
        return self._events.propose_new_time(
            calendar_user=calendar_user,
            event_key=event_key,
            date_start=date_start,
            sequence=sequence,
            recurrence_id=recurrence_id,
        )

    def get_proposal_target(
        self, calendar_user: CalendarUser, event_key: str, recurrence_id: datetime | None = None
    ) -> CalEvent:
        """See EventProcessor.get_proposal_target."""
        return self._events.get_proposal_target(
            calendar_user=calendar_user, event_key=event_key, recurrence_id=recurrence_id
        )

    def answer_proposal(  # pylint: disable=too-many-arguments
        self, calendar_user: CalendarUser, event_key: str, attendee_email: str, accept: bool,
        recurrence_id: datetime | None = None, resources: list[CalResource] | None = None,
    ) -> CalEvent:
        """See EventProcessor.answer_proposal."""
        return self._events.answer_proposal(
            calendar_user=calendar_user,
            event_key=event_key,
            attendee_email=attendee_email,
            accept=accept,
            recurrence_id=recurrence_id,
            resources=resources,
        )

    @staticmethod
    def keep_answers(calendar_user: CalendarUser, stored: list[CalEvent], events: list[CalEvent]) -> None:
        """See AttendanceEngine.keep_answers."""
        AttendanceEngine.keep_answers(calendar_user=calendar_user, stored=stored, events=events)

    @staticmethod
    def declined_by_removal(calendar_user: CalendarUser, event: CalEvent) -> bool:
        """See AttendanceEngine.declined_by_removal."""
        return AttendanceEngine.declined_by_removal(calendar_user=calendar_user, event=event)

    #
    # Event files - thin wrappers delegating to EventFileProcessor
    #
    def create_event_file(
        self, calendar_user: CalendarUser, event_key: str, data: bytes, filename: str, mime_type: str
    ) -> tuple[CalEvent, CalEventFile]:
        """Store a file and add it to the series of an event, written by its organizer (see EventFileProcessor)."""
        return self._files.create_file(
            calendar_user=calendar_user, event_key=event_key, data=data, filename=filename, mime_type=mime_type
        )

    def update_event_file(
        self, calendar_user: CalendarUser, event_key: str, file_key: str, data: bytes, filename: str, mime_type: str
    ) -> tuple[CalEvent, CalEventFile]:
        """Replace a file of an event by a new one, under a new key (see EventFileProcessor)."""
        return self._files.update_file(
            calendar_user=calendar_user,
            event_key=event_key,
            file_key=file_key,
            data=data,
            filename=filename,
            mime_type=mime_type,
        )

    def delete_event_file(self, calendar_user: CalendarUser, event_key: str, file_key: str) -> CalEvent:
        """Remove a file from the series of an event, then from the storage (see EventFileProcessor)."""
        return self._files.delete_file(calendar_user=calendar_user, event_key=event_key, file_key=file_key)

    def get_event_file(self, calendar_user: CalendarUser, event_key: str, file_key: str) -> tuple[CalEventFile, bytes]:
        """Return a file of an event the user sees, with its bytes: an event shown masked has none (see get_event)."""
        return self._files.get_file(event=self.get_event(calendar_user, event_key), file_key=file_key)

    #
    # iMIP - thin wrappers delegating to ImipProcessor
    #
    def build_imip_requests(
        self,
        calendar_user: CalendarUser,
        event_key: str,
        domain_settings: CalendarContactSettingsObj,
        exclude_emails: Iterable[str] | None = None,
    ) -> list[ImipMessage]:
        """Build the iMIP REQUEST of an event for each attendee the server schedules, but the exclude_emails ones (the
        resources), read on the calendars and the storage of the module (see ImipBuilder.build_request)."""
        return self._imip_builder.build_request(
            calendar_user, event_key, domain_settings, exclude_emails=exclude_emails
        )

    @staticmethod
    def build_imip_cancel(event: CalEvent, exclude_emails: Iterable[str] | None = None) -> ImipMessage | None:
        """Build the iMIP CANCEL of an event to the attendees the server schedules, but the exclude_emails ones (see
        ImipBuilder.build_cancel)."""
        return ImipBuilder.build_cancel(event, exclude_emails=exclude_emails)

    @staticmethod
    def build_imip_removal_cancels(
        components: list[tuple[CalEvent, CalEvent]], exclude_emails: Iterable[str] | None = None
    ) -> list[ImipMessage]:
        """Build the iMIP CANCEL of the attendees the organizer took off components, given as (stored, written)
        pairs, but the exclude_emails ones (see ImipBuilder.build_removal_cancels)."""
        return ImipBuilder.build_removal_cancels(components, exclude_emails=exclude_emails)

    @staticmethod
    def build_imip_reply(event: CalEvent, calendar_user: CalendarUser) -> ImipMessage | None:
        """Build the iMIP REPLY of the answer of the user to an invitation (see ImipBuilder.build_reply)."""
        return ImipBuilder.build_reply(event, calendar_user)

    @staticmethod
    def build_imip_decline(event: CalEvent, calendar_user: CalendarUser) -> ImipMessage | None:
        """Build the iMIP REPLY declining an invitation the user deletes (see ImipBuilder.build_decline)."""
        return ImipBuilder.build_decline(event, calendar_user)

    @staticmethod
    def build_imip_counter(event: CalEvent, calendar_user: CalendarUser) -> ImipMessage | None:
        """Build the iMIP COUNTER of the start the user proposes for an invitation (see ImipBuilder.build_proposal)."""
        return ImipBuilder.build_proposal(event, calendar_user)

    @staticmethod
    def build_imip_decline_counter(event: CalEvent, attendee_email: str) -> ImipMessage | None:
        """Build the iMIP DECLINECOUNTER of the organizer refusing the start an attendee proposed (see
        ImipBuilder.build_proposal_decline)."""
        return ImipBuilder.build_proposal_decline(event, attendee_email)

    def process_imip(self, calendar_user: CalendarUser, ical_bytes: bytes, from_email: str) -> CalEvent | None:
        """See ImipProcessor.process."""
        return self._imip.process(calendar_user=calendar_user, ical_bytes=ical_bytes, from_email=from_email)

    def process_imip_reply(self, calendar_user: CalendarUser, ical_bytes: bytes, from_email: str) -> CalEvent | None:
        """Process an incoming iMIP REPLY. Delegates to ImipProcessor (acts on the calendar owner)."""
        return self._imip.process_reply(calendar_user.owner, ical_bytes, from_email)

    def process_imip_request(self, calendar_user: CalendarUser, ical_bytes: bytes, from_email: str) -> CalEvent | None:
        """Process an incoming iMIP REQUEST. Delegates to ImipProcessor (acts on the calendar owner), None when the
        owner organizes the event."""
        #TODO : If no calendar provided, use default one
        return self._imip.process_request(calendar_user.owner, ical_bytes, from_email)

    def process_imip_cancel(self, calendar_user: CalendarUser, ical_bytes: bytes, from_email: str) -> None:
        """Process an incoming iMIP CANCEL. Delegates to ImipProcessor (acts on the calendar owner)."""
        self._imip.process_cancel(calendar_user.owner, ical_bytes, from_email)

    #
    # Tasks
    #
    def create_task(self, calendar_user: CalendarUser, calendar_key: str, task: CalEvent) -> CalEvent:
        """See TaskProcessor.create_task."""
        return self._tasks.create_task(calendar_user=calendar_user, calendar_key=calendar_key, task=task)

    def get_task(
        self, calendar_user: CalendarUser, task_key: str,
        action: CalendarPermissionAction = CalendarPermissionAction.VIEW,
    ) -> CalEvent:
        """See TaskProcessor.get_task."""
        return self._tasks.get_task(calendar_user=calendar_user, task_key=task_key, action=action)

    def update_task(self, calendar_user: CalendarUser, task_key: str, task_update: CalEvent) -> CalEvent:
        """See TaskProcessor.update_task."""
        return self._tasks.update_task(calendar_user=calendar_user, task_key=task_key, task_update=task_update)

    def delete_task(self, calendar_user: CalendarUser, task_key: str) -> None:
        """See TaskProcessor.delete_task."""
        self._tasks.delete_task(calendar_user=calendar_user, task_key=task_key)

    def get_all_tasks(
        self,
        calendar_user: CalendarUser,
        start: datetime | None,
        end: datetime | None,
        search: str | None,
        calendar_key: str | None = None,
        expand: bool = True,
        object_names: list[str] | None = None,
    ) -> list[CalEvent]:
        """See TaskProcessor.get_all_tasks."""
        return self._tasks.get_all_tasks(
            calendar_user=calendar_user,
            start=start,
            end=end,
            search=search,
            calendar_key=calendar_key,
            expand=expand,
            object_names=object_names,
        )

    def get_all_tasks_overlapping(
        self,
        calendar_user: CalendarUser,
        calendar_key: str,
        start: datetime | None,
        end: datetime | None,
        expand: bool,
        object_names: list[str] | None = None,
    ) -> list[CalEvent]:
        """See TaskProcessor.get_all_tasks_overlapping."""
        return self._tasks.get_all_tasks_overlapping(
            calendar_user=calendar_user,
            calendar_key=calendar_key,
            start=start,
            end=end,
            expand=expand,
            object_names=object_names,
        )

    #
    # Reminders
    #
    def get_reminders(
        self,
        calendar_user: CalendarUser | None,
        method: ReminderMethod | None = None,
        lookahead_minutes: int = 0,
    ) -> list[CalEventReminder]:
        """See ReminderProcessor.get_reminders."""
        return self._reminders.get_reminders(
            calendar_user=calendar_user,
            method=method,
            lookahead_minutes=lookahead_minutes,
        )

    #
    # Import / Export
    #
    def serialize_to_ics(
        self, user: User, key: str,
        date_start: datetime | None = None, date_end: datetime | None = None,
    ) -> str:
        """See CalendarImportExportProcessor.serialize_to_ics."""
        return self._import_export.serialize_to_ics(user=user, key=key, date_start=date_start, date_end=date_end)

    def export_calendar(
        self, user: User, key: str,
        date_start: datetime | None = None, date_end: datetime | None = None,
    ) -> str:
        """See CalendarImportExportProcessor.export_calendar."""
        return self._import_export.export_calendar(user=user, key=key, date_start=date_start, date_end=date_end)

    def import_calendar(self, user: User, key: str, ics_text: str, is_async: bool = True) -> str | CalSyncResult:
        """See CalendarImportExportProcessor.import_calendar."""
        return self._import_export.import_calendar(user=user, key=key, ics_text=ics_text, is_async=is_async)

    def apply_import(self, user: User, key: str, ics_text: str) -> CalSyncResult:
        """See CalendarImportExportProcessor.apply_import."""
        return self._import_export.apply_import(user=user, key=key, ics_text=ics_text)

    #
    # Public subscription
    #
    def enable_subscription(self, user: User, key: str, domain_settings: CalendarContactSettingsObj) -> str:
        """See PublicSubscriptionProcessor.enable_subscription."""
        return self._public_subscriptions.enable_subscription(user=user, key=key, domain_settings=domain_settings)

    def disable_subscription(self, user: User, key: str) -> None:
        """See PublicSubscriptionProcessor.disable_subscription."""
        self._public_subscriptions.disable_subscription(user=user, key=key)

    def get_calendar_by_share_token(self, share_token: str) -> CalCalendar:
        """See PublicSubscriptionProcessor.get_calendar_by_share_token."""
        return self._public_subscriptions.get_calendar_by_share_token(share_token=share_token)

    def export_by_share_token(self, share_token: str, domain_settings: CalendarContactSettingsObj) -> str:
        """See PublicSubscriptionProcessor.export_by_share_token."""
        return self._public_subscriptions.export_by_share_token(
            share_token=share_token,
            domain_settings=domain_settings,
        )

    #
    # External calendar sync
    #
    def enqueue_sync(self, user: User, key: str) -> str:
        """See ExternalCalendarProcessor.enqueue_sync."""
        return self._external_calendars.enqueue_sync(user=user, key=key)

    def sync_external_calendar(self, user: User, key: str) -> CalSyncResult:
        """See ExternalCalendarProcessor.sync_external_calendar."""
        return self._external_calendars.sync_external_calendar(user=user, key=key)

    def sync_all_due_external(self) -> dict[str, int]:
        """See ExternalCalendarProcessor.sync_all_due_external."""
        return self._external_calendars.sync_all_due_external()

    def get_sync_status(self, user: User, key: str) -> CalSyncStatus:
        """See ExternalCalendarProcessor.get_sync_status."""
        return self._external_calendars.get_sync_status(user=user, key=key)

    #
    # Maintenance
    #
    # TODO: Implement in admin API
    def clean(self, user_uid: str | None = None, calendar_key: str | None = None) -> int:
        """See EventProcessor.clean."""
        return self._events.clean(user_uid=user_uid, calendar_key=calendar_key)

    #
    # Administration - the caller is a SOGo administrator: no ACL check, every row is shown in full
    #
    def admin_list_calendars(self, owner_uid: str) -> list[CalCalendar]:
        """See CalendarAdminProcessor.list_calendars."""
        return self._admin.list_calendars(owner_uid=owner_uid)

    def admin_resource_calendar_keys(self, resource_uids: list[str]) -> dict[str, str]:
        """See CalendarAdminProcessor.resource_calendar_keys."""
        return self._admin.resource_calendar_keys(resource_uids=resource_uids)

    def admin_list_events(
        self, owner_uid: str, calendar_key: str, start: datetime, end: datetime, include_deleted: bool = False
    ) -> list[tuple[CalEvent, bool]]:
        """See CalendarAdminProcessor.list_events."""
        return self._admin.list_events(
            owner_uid=owner_uid, calendar_key=calendar_key, start=start, end=end, include_deleted=include_deleted
        )

    def admin_delete_event(self, owner_uid: str, calendar_key: str, event_key: str) -> CalEvent:
        """See CalendarAdminProcessor.delete_event."""
        return self._admin.delete_event(owner_uid=owner_uid, calendar_key=calendar_key, event_key=event_key)

    def admin_clean(self, owner_uid: str, calendar_key: str | None = None) -> int:
        """See CalendarAdminProcessor.clean."""
        return self._admin.clean(owner_uid=owner_uid, calendar_key=calendar_key)

    def admin_remove_resource(self, resource: CalResource, event_key: str) -> tuple[CalEvent, str | None]:
        """See CalendarAdminProcessor.remove_resource."""
        return self._admin.remove_resource(resource=resource, event_key=event_key)

    #
    # FreeBusy
    #
    def get_freebusy(
        self,
        target_uid: str,
        start: datetime,
        end: datetime,
        prefs: FreeBusyPrefs,
        calendar_key: str | None = None,
        addresses: frozenset[str] = frozenset(),
        resource: CalResource | None = None,
    ) -> list[CalFreeBusyPeriod]:
        """See FreeBusyProcessor.get_freebusy."""
        return self._freebusy.get_freebusy(
            target_uid=target_uid,
            start=start,
            end=end,
            prefs=prefs,
            calendar_key=calendar_key,
            addresses=addresses,
            resource=resource,
        )

    # Each processor is built at its first use, on the attributes the module has then, and kept for its life

    @cached_property
    def _calendars(self) -> CalendarProcessor:
        """Return the processor of the calendars."""
        return CalendarProcessor(sources=self._sources, acl=self._acl)

    @cached_property
    def _calendar_shares(self) -> CalendarShareProcessor:
        """Return the processor of the shares of the calendars."""
        return CalendarShareProcessor(acl=self._acl, calendars=self._calendars)

    @cached_property
    def _events(self) -> EventProcessor:
        """Return the processor of the events."""
        return EventProcessor(
            db=self._db,
            sources=self._sources,
            acl=self._acl,
            cache=self._cache,
            files=self._files,
            calendars=self._calendars,
            bookings=self._bookings,
        )

    @cached_property
    def _bookings(self) -> ResourceProcessor:
        """Return the processor of the resources and their bookings."""
        return ResourceProcessor(sources=self._sources, acl=self._acl, calendars=self._calendars)

    @cached_property
    def _admin(self) -> CalendarAdminProcessor:
        """Return the processor of the administration of the calendars."""
        return CalendarAdminProcessor(db=self._db, sources=self._sources, resources=self._bookings, events=self._events)

    @cached_property
    def _tasks(self) -> TaskProcessor:
        """Return the processor of the tasks."""
        return TaskProcessor(sources=self._sources, acl=self._acl, calendars=self._calendars, events=self._events)

    @cached_property
    def _import_export(self) -> CalendarImportExportProcessor:
        """Return the processor of the export and the import of the calendars."""
        return CalendarImportExportProcessor(
            sources=self._sources,
            acl=self._acl,
            cache=self._cache,
            agent=self._agent,
            calendars=self._calendars,
            events=self._events,
        )

    @cached_property
    def _public_subscriptions(self) -> PublicSubscriptionProcessor:
        """Return the processor of the public subscription links."""
        return PublicSubscriptionProcessor(
            sources=self._sources, calendars=self._calendars, import_export=self._import_export,
        )

    @cached_property
    def _external_calendars(self) -> ExternalCalendarProcessor:
        """Return the processor of the external calendars the user subscribes to."""
        return ExternalCalendarProcessor(
            db=self._db, sources=self._sources, cache=self._cache, agent=self._agent, calendars=self._calendars,
        )

    @cached_property
    def _reminders(self) -> ReminderProcessor:
        """Return the processor of the reminders."""
        return ReminderProcessor(db=self._db, sources=self._sources)

    @cached_property
    def _freebusy(self) -> FreeBusyProcessor:
        """Return the processor of the free/busy periods."""
        return FreeBusyProcessor(sources=self._sources)
