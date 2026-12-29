from __future__ import annotations  # pylint: disable=duplicate-code

from typing import TYPE_CHECKING

from flask import g, request
from flask.views import MethodView
from flask.typing import ResponseReturnValue
from flask_smorest import Blueprint
from werkzeug.datastructures import FileStorage

from app.config.settings.DomainSettings import UserModuleSettings
from app.interface.calendar.InterfaceApiCalendarBase import InterfaceApiCalendarBase
from app.interface.calendar.InterfaceApiCalendarCalendar import InterfaceApiCalendarCalendar
from app.interface.calendar.InterfaceApiCalendarEvent import InterfaceApiCalendarEvent
from app.interface.calendar.InterfaceApiCalendarEventFile import InterfaceApiCalendarEventFile
from app.interface.calendar.InterfaceApiCalendarExportImport import InterfaceApiCalendarExportImport
from app.interface.calendar.InterfaceApiCalendarExternal import InterfaceApiCalendarExternal
from app.interface.calendar.InterfaceApiCalendarFreeBusy import InterfaceApiCalendarFreeBusy
from app.interface.calendar.InterfaceApiCalendarReminder import InterfaceApiCalendarReminder
from app.interface.calendar.InterfaceApiCalendarTask import InterfaceApiCalendarTask
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.api.is_async import async_endpoint
from app.utils.api.module_access import is_module_disabled
from app.utils.api.paginate_sort_filter import collection_paginate, CustomPaginateResponse
from app.utils.api.share import is_export_forbidden, is_export_request, is_share_any_auth_forbidden
from app.utils.api.view_attribute import view_interface_class
from app.utils.errors import (
    ERROR_MODULE_DISABLED,
    ERROR_CALENDAR_EXPORT_DISABLED,
    ERROR_CALENDAR_IMPORT_NO_FILE,
    ERROR_CALENDAR_JSON_PARSE_FAILED,
    ERROR_CALENDAR_SHARING_DISABLED,
    ERROR_SHARE_ANY_AUTH_DISABLED,
)
from app.utils.logger.logger import logger_api
from app.utils.strings import contains_nul
from .schemas.calendar import (
    CalendarCreateSchema,
    CalendarUpdateSchema,
    CalendarListResponseSchema,
    CalendarResponseSchema,
    CalendarExportQueryArgsSchema,
    CalendarExportResponseSchema,
    CalendarImportResponseSchema,
    CalendarImportUploadSchema,
    CalendarSubscriptionResponseSchema,
    CalendarSharePatchSchema,
    CalendarSharePutSchema,
    CalendarSharePostSchema,
    CalendarShareResponseSchema,
    SharedCalendarListResponseSchema,
    SharedCalendarQueryArgsSchema,
    SharedCalendarResponseSchema,
    SharedCalendarSubscribeSchema,
    SharedCalendarUserListResponseSchema,
)
from .schemas.event import (
    AttendanceSchema,
    CalendarEventQueryArgsSchema,
    CalendarEventListResponseSchema,
    CalendarEventCreateSchema,
    CalendarEventPatchSchema,
    CalendarEventResponseSchema,
    ProposalAttendeeSchema,
    ProposalSchema,
    EventFileResponseSchema,
    EventFileUploadSchema,
)
from .schemas.task import (
    CalendarTaskQueryArgsSchema,
    CalendarTaskListResponseSchema,
    CalendarTaskCreateSchema,
    CalendarTaskPatchSchema,
    CalendarTaskResponseSchema,
)
from .schemas.freebusy import FreeBusyRequestSchema, FreeBusyResponseSchema
from .schemas.reminder import ReminderQueryArgsSchema, ReminderListResponseSchema
from .schemas.external_calendar import (
    ExternalCalendarCreateSchema,
    ExternalCalendarUpdateSchema,
    ExternalCalendarListResponseSchema,
    ExternalCalendarResponseSchema,
    SyncStatusResponseSchema,
    SyncTriggerResponseSchema,
)

if TYPE_CHECKING:
    from app.auth.User import User
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.utils.api.paginate_sort_filter import CollectionPaginateArgs

blp = Blueprint("Calendar", __name__, url_prefix="")


@blp.before_request
def init_calendar_config() -> ResponseReturnValue | None:  # pylint: disable=missing-function-docstring
    if is_module_disabled("calendar"):
        return create_api_base_response(None, ERROR_MODULE_DISABLED)

    if request.is_json and contains_nul(request.get_json(silent=True)):
        logger_api.debug("Body of %s refused: NUL character", request.path)
        return create_api_base_response(None, ERROR_CALENDAR_JSON_PARSE_FAILED)

    if request.path.endswith("/share"):
        user_domain_settings: dict = g.user_domain_settings
        user_module_settings: dict = user_domain_settings.get(UserModuleSettings.subparent, {})
        if "calendar" in user_module_settings.get("SOGO_D_FOLDER_DISABLE_SHARING", []):
            logger_api.debug("Access denied for %s: calendar sharing is disabled", request.path)
            return create_api_base_response(None, ERROR_CALENDAR_SHARING_DISABLED)

    if is_export_request() and is_export_forbidden("calendar"):
        logger_api.debug("Access denied for %s: calendar export is disabled", request.path)
        return create_api_base_response(None, ERROR_CALENDAR_EXPORT_DISABLED)

    # The view names the interface of its sub-domain
    g.inter = view_interface_class(InterfaceApiCalendarBase)(
        process_setting=g.process_settings,
        user_domain_settings=g.user_domain_settings,
        user=g.user,
    )
    return None


@blp.route("/calendars")
class ApiCalendarList(MethodView):
    """API to list and create calendars."""
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarCalendar

    @blp.response(200, CalendarListResponseSchema)
    def get(self) -> ResponseReturnValue:
        """List all calendars for the current user."""
        logger_api.debug("GET /calendars user=%s", g.user.uid)
        interface: InterfaceApiCalendarCalendar = g.inter
        return interface.get_all_calendars()

    @blp.arguments(CalendarCreateSchema)
    @blp.response(201, CalendarResponseSchema)
    def post(self, body: dict) -> ResponseReturnValue:
        """Create a new calendar."""
        logger_api.debug("POST /calendars user=%s body=%s", g.user.uid, body)
        interface: InterfaceApiCalendarCalendar = g.inter
        return interface.create_calendar(body)


@blp.route("/calendars/<string:key>")
class ApiCalendarDetail(MethodView):
    """API to retrieve, update and delete a single calendar."""
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarCalendar

    @blp.response(200, CalendarResponseSchema)
    def get(self, key: str) -> ResponseReturnValue:
        """Get a calendar by its key."""
        logger_api.debug("GET /calendars/%s user=%s", key, g.user.uid)
        interface: InterfaceApiCalendarCalendar = g.inter
        return interface.get_calendar(key)

    @blp.arguments(CalendarUpdateSchema)
    @blp.response(200, CalendarResponseSchema)
    def patch(self, body: dict, key: str) -> ResponseReturnValue:
        """Update a calendar."""
        logger_api.debug("PATCH /calendars/%s user=%s body=%s", key, g.user.uid, body)
        interface: InterfaceApiCalendarCalendar = g.inter
        return interface.update_calendar(key, body)

    @blp.response(200, CalendarResponseSchema)
    def delete(self, key: str) -> ResponseReturnValue:
        """Delete a calendar."""
        logger_api.debug("DELETE /calendars/%s user=%s", key, g.user.uid)
        interface: InterfaceApiCalendarCalendar = g.inter
        return interface.delete_calendar(key)


@blp.route("/calendars/<string:key>/export")
class ApiCalendarExport(MethodView):
    """Export a calendar to VCALENDAR (.ics) as an Agent job.

    The export always runs in the background: the response carries a ``job_id``
    (202). Clients poll ``GET /jobs/<job_id>`` until ``status == "success"`` then
    fetch the file with ``GET /jobs/<job_id>/result`` (add ``?download=true`` to
    trigger a browser save dialog).
    """
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarExportImport

    @blp.arguments(CalendarExportQueryArgsSchema, location="query", arg_name="query_args")
    @blp.response(202, CalendarExportResponseSchema)
    def get(self, query_args: dict, key: str) -> ResponseReturnValue:
        """Enqueue the export and return the ``job_id`` to poll."""
        logger_api.debug("GET /calendars/%s/export user=%s args=%s", key, g.user.uid, query_args)
        interface: InterfaceApiCalendarExportImport = g.inter
        return interface.export_calendar(key, query_args)


@blp.route("/calendars/<string:key>/subscription")
class ApiCalendarSubscription(MethodView):
    """API to enable or disable the public .ics subscription URL of a calendar."""
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarExportImport

    @blp.response(200, CalendarSubscriptionResponseSchema)
    def post(self, key: str) -> ResponseReturnValue:
        """Activate the public subscription and return its URL + token."""
        logger_api.debug("POST /calendars/%s/subscription user=%s", key, g.user.uid)
        interface: InterfaceApiCalendarExportImport = g.inter
        return interface.enable_subscription(key)

    @blp.response(200, CalendarResponseSchema)
    def delete(self, key: str) -> ResponseReturnValue:
        """Revoke the public subscription (clears the token)."""
        logger_api.debug("DELETE /calendars/%s/subscription user=%s", key, g.user.uid)
        interface: InterfaceApiCalendarExportImport = g.inter
        return interface.disable_subscription(key)


@blp.route("/public/calendars/<string:token>")
class ApiCalendarPublicSubscription(MethodView):
    """Public, unauthenticated read-only access to a calendar's .ics feed.

    The token in the URL is a secret capability. ``public_access`` lets the auth middleware
    serve this route without a bearer token. Returns the full calendar as ``text/calendar``, or
    404 if the token does not match an active subscription.
    """
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarExportImport

    public_access: bool = True

    def get(self, token: str) -> ResponseReturnValue:
        """Serve the calendar matching the token as a text/calendar feed, or 404."""
        # The token is a secret; never log it in full (capability URL - would leak access).
        logger_api.debug("GET /public/calendars/%s... (public subscription)", token[:8])
        interface: InterfaceApiCalendarExportImport = g.inter
        return interface.export_public_calendar(token)


@blp.route("/calendars/<string:key>/import")
class ApiCalendarImport(MethodView):
    """API to import a VCALENDAR (.ics) payload into a calendar.

    Per the spec, the endpoint accepts a ``multipart/form-data`` upload containing a single
    ``file`` part. The ``accepted_content_types`` class attribute tells the global
    content-type middleware to skip its default ``application/json`` rule for this route.

    By default (or with ``?is_async=true``), the import runs in the background: the response
    carries a ``job_id`` (202). Clients poll ``GET /jobs/<job_id>`` until ``status == "success"``; 
    the counters are then in the job's ``result``.

    With ``?is_async=false``, the import runs synchronously and returns the counters immediately (200).
    """
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarExportImport

    accepted_content_types: set[str] = {"multipart/form-data"}

    @blp.arguments(CalendarImportUploadSchema, location="files")
    @blp.response(200, CalendarImportResponseSchema)
    @async_endpoint(blp)
    def post(self, files: dict, is_async:bool, key: str) -> ResponseReturnValue:
        """Import an .ics file into a calendar, optionally synchronously or asynchronously.

        By default (or with ``?is_async=true``), the import runs in the background and returns
        status 202 with a ``job_id`` for polling. With ``?is_async=false``, the import runs
        synchronously and returns status 200 with the import counters immediately.

        The total request size is already capped at the WSGI layer (MAX_CONTENT_LENGTH),
        and the module enforces the per-import size limit. The raw part is decoded to text here
        (utf-8, latin-1 fallback) - the single place the upload's charset is guessed - then handed
        to the interface as a string.

        :param files: Multipart files containing the uploaded .ics file.
        :param query_args: Query parameters including 'is_async' (defaults to true).
        :param key: Calendar key to import into.
        :return: Job ID and 202 status if async (query ?is_async=true, default),
                 or import counters and 200 status if sync (?is_async=false).
        """
        logger_api.debug("POST /calendars/%s/import user=%s is_async=%s", key, g.user.uid, is_async)
        interface: InterfaceApiCalendarExportImport = g.inter
        upload: FileStorage | None = files.get("file")
        if upload is None:
            return create_api_base_response(None, ERROR_CALENDAR_IMPORT_NO_FILE)
        raw: bytes = upload.stream.read()
        try:
            ics_text: str = raw.decode("utf-8")
        except UnicodeDecodeError:
            ics_text = raw.decode("latin-1")
        return interface.import_calendar(key, ics_text, is_async=is_async)


@blp.route("/calendars/<string:key>/events")
class ApiCalendarEventList(MethodView):
    """API to list and create events in a calendar."""
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarEvent

    @blp.arguments(CalendarEventQueryArgsSchema, location="query", arg_name="query_args")
    @blp.response(200, CalendarEventListResponseSchema, example=CalendarEventListResponseSchema.example())
    def get(self, query_args: dict, key: str) -> ResponseReturnValue:
        """List events in a calendar, with optional date range and search."""
        logger_api.debug("GET /calendars/%s/events args=%s", key, query_args)
        interface: InterfaceApiCalendarEvent = g.inter
        return interface.get_events(key, query_args)

    @blp.arguments(CalendarEventCreateSchema, error_status_code=400)
    @blp.response(201, CalendarEventResponseSchema)
    def post(self, body: dict, key: str) -> ResponseReturnValue:
        """Create a new event in the calendar."""
        logger_api.debug("POST /calendars/%s/events user=%s", key, g.user.uid)
        interface: InterfaceApiCalendarEvent = g.inter
        return interface.create_event(key, body)


@blp.route("/events")
class ApiEventList(MethodView):
    """API to list events across all user calendars."""
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarEvent

    @blp.arguments(CalendarEventQueryArgsSchema, location="query", arg_name="query_args")
    @blp.response(200, CalendarEventListResponseSchema)
    def get(self, query_args: dict) -> ResponseReturnValue:
        """List events across all calendars of the current user."""
        logger_api.debug("GET /events args=%s user=%s", query_args, g.user.uid)
        interface: InterfaceApiCalendarEvent = g.inter
        return interface.get_events(None, query_args)


@blp.route("/events/<string:event_key>")
class ApiEventDetail(MethodView):
    """API to retrieve, update and delete a single event."""
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarEvent

    @blp.response(200, CalendarEventResponseSchema)
    def get(self, event_key: str) -> ResponseReturnValue:
        """Get a single event by its key."""
        logger_api.debug("GET /events/%s user=%s", event_key, g.user.uid)
        interface: InterfaceApiCalendarEvent = g.inter
        return interface.get_event(event_key)

    @blp.arguments(CalendarEventPatchSchema, error_status_code=400)
    @blp.response(200, CalendarEventResponseSchema)
    def patch(self, body: dict, event_key: str) -> ResponseReturnValue:
        """Partially update an event."""
        logger_api.debug("PATCH /events/%s user=%s", event_key, g.user.uid)
        interface: InterfaceApiCalendarEvent = g.inter
        return interface.patch_event(event_key, body)

    @blp.response(200, CalendarEventResponseSchema)
    def delete(self, event_key: str) -> ResponseReturnValue:
        """Delete an event."""
        logger_api.debug("DELETE /events/%s user=%s", event_key, g.user.uid)
        interface: InterfaceApiCalendarEvent = g.inter
        return interface.delete_event(event_key)


@blp.route("/calendars/<string:key>/tasks")
class ApiCalendarTaskList(MethodView):
    """API to list and create tasks (VTODO) in a calendar."""
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarTask

    @blp.arguments(CalendarTaskQueryArgsSchema, location="query", arg_name="query_args")
    @blp.response(200, CalendarTaskListResponseSchema)
    def get(self, query_args: dict, key: str) -> ResponseReturnValue:
        """List tasks in a calendar, with optional date range and search."""
        logger_api.debug("GET /calendars/%s/tasks args=%s", key, query_args)
        interface: InterfaceApiCalendarTask = g.inter
        return interface.get_tasks(key, query_args)

    @blp.arguments(CalendarTaskCreateSchema, error_status_code=400)
    @blp.response(201, CalendarTaskResponseSchema)
    def post(self, body: dict, key: str) -> ResponseReturnValue:
        """Create a new task in the calendar."""
        logger_api.debug("POST /calendars/%s/tasks user=%s", key, g.user.uid)
        interface: InterfaceApiCalendarTask = g.inter
        return interface.create_task(key, body)


@blp.route("/tasks")
class ApiTaskList(MethodView):
    """API to list tasks across all user calendars."""
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarTask

    @blp.arguments(CalendarTaskQueryArgsSchema, location="query", arg_name="query_args")
    @blp.response(200, CalendarTaskListResponseSchema)
    def get(self, query_args: dict) -> ResponseReturnValue:
        """List tasks across all calendars of the current user."""
        logger_api.debug("GET /tasks args=%s user=%s", query_args, g.user.uid)
        interface: InterfaceApiCalendarTask = g.inter
        return interface.get_tasks(None, query_args)


@blp.route("/tasks/<string:task_key>")
class ApiTaskDetail(MethodView):
    """API to retrieve, update and delete a single task."""
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarTask

    @blp.response(200, CalendarTaskResponseSchema)
    def get(self, task_key: str) -> ResponseReturnValue:
        """Get a single task by its key."""
        logger_api.debug("GET /tasks/%s user=%s", task_key, g.user.uid)
        interface: InterfaceApiCalendarTask = g.inter
        return interface.get_task(task_key)

    @blp.arguments(CalendarTaskPatchSchema, error_status_code=400)
    @blp.response(200, CalendarTaskResponseSchema)
    def patch(self, body: dict, task_key: str) -> ResponseReturnValue:
        """Partially update a task."""
        logger_api.debug("PATCH /tasks/%s user=%s", task_key, g.user.uid)
        interface: InterfaceApiCalendarTask = g.inter
        return interface.patch_task(task_key, body)

    @blp.response(200, CalendarTaskResponseSchema)
    def delete(self, task_key: str) -> ResponseReturnValue:
        """Delete a task."""
        logger_api.debug("DELETE /tasks/%s user=%s", task_key, g.user.uid)
        interface: InterfaceApiCalendarTask = g.inter
        return interface.delete_task(task_key)


@blp.route("/events/<string:event_key>/attendance")
class ApiEventAttendance(MethodView):
    """API to set the current user's attendance status for an event."""
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarEvent

    @blp.arguments(AttendanceSchema)
    @blp.response(200, CalendarEventResponseSchema)
    def post(self, body: dict, event_key: str) -> ResponseReturnValue:
        """Set attendance status (accepted / declined / tentative / delegated) for the current user."""
        logger_api.debug("POST /events/%s/attendance user=%s status=%s", event_key, g.user.uid, body.get("status"))
        interface: InterfaceApiCalendarEvent = g.inter
        return interface.set_attendance_status(event_key, body)


@blp.route("/events/<string:event_key>/proposal")
class ApiEventProposal(MethodView):
    """API to propose a new time for an event the current user is invited to (iTIP COUNTER)."""
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarEvent

    @blp.arguments(ProposalSchema)
    @blp.response(200, CalendarEventResponseSchema)
    def post(self, body: dict, event_key: str) -> ResponseReturnValue:
        """Propose another start for the event, the duration kept and the answer of the user unchanged: the organizer
        receives a COUNTER."""
        logger_api.debug("POST /events/%s/proposal user=%s", event_key, g.user.uid)
        interface: InterfaceApiCalendarEvent = g.inter
        return interface.propose_new_time(event_key, body)


@blp.route("/events/<string:event_key>/proposal/accept")
class ApiEventProposalAccept(MethodView):
    """API to accept the time an attendee proposed for an event the current user organizes."""
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarEvent

    @blp.arguments(ProposalAttendeeSchema)
    @blp.response(200, CalendarEventResponseSchema)
    def post(self, body: dict, event_key: str) -> ResponseReturnValue:
        """Move the event to the start the attendee proposed, its duration kept: the attendees receive the REQUEST of
        the new revision."""
        logger_api.debug("POST /events/%s/proposal/accept user=%s", event_key, g.user.uid)
        interface: InterfaceApiCalendarEvent = g.inter
        return interface.accept_new_time(event_key, body)


@blp.route("/events/<string:event_key>/proposal/decline")
class ApiEventProposalDecline(MethodView):
    """API to decline the time an attendee proposed for an event the current user organizes (iTIP DECLINECOUNTER)."""
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarEvent

    @blp.arguments(ProposalAttendeeSchema)
    @blp.response(200, CalendarEventResponseSchema)
    def post(self, body: dict, event_key: str) -> ResponseReturnValue:
        """Decline the time the attendee proposed: it is removed and the attendee receives a DECLINECOUNTER."""
        logger_api.debug("POST /events/%s/proposal/decline user=%s", event_key, g.user.uid)
        interface: InterfaceApiCalendarEvent = g.inter
        return interface.decline_new_time(event_key, body)


@blp.route("/events/<string:event_key>/files")
class ApiEventFileList(MethodView):
    """API to add a file to an event (RFC 8607 managed attachment), by its organizer."""
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarEventFile

    accepted_content_types: set[str] = {"multipart/form-data"}

    @blp.arguments(EventFileUploadSchema, location="files")
    @blp.response(201, EventFileResponseSchema)
    def post(self, files: dict, event_key: str) -> ResponseReturnValue:
        """Add the file of the ``file`` part to an event, named and typed after the part."""
        logger_api.debug("POST /events/%s/files user=%s", event_key, g.user.uid)
        interface: InterfaceApiCalendarEventFile = g.inter
        upload: FileStorage = files["file"]
        return interface.create_event_file(
            event_key, data=upload.stream.read(), filename=upload.filename or "", mime_type=upload.mimetype
        )


@blp.route("/events/<string:event_key>/files/<string:file_key>")
class ApiEventFileDetail(MethodView):
    """API to download, replace and remove a file of an event."""
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarEventFile

    accepted_content_types: set[str] = {"multipart/form-data"}

    def get(self, event_key: str, file_key: str) -> ResponseReturnValue:
        """Download a file of an event, always as an attachment."""
        logger_api.debug("GET /events/%s/files/%s user=%s", event_key, file_key, g.user.uid)
        interface: InterfaceApiCalendarEventFile = g.inter
        return interface.get_event_file(event_key, file_key)

    @blp.arguments(EventFileUploadSchema, location="files")
    @blp.response(200, EventFileResponseSchema)
    def put(self, files: dict, event_key: str, file_key: str) -> ResponseReturnValue:
        """Replace a file of an event by the file of the ``file`` part, under a new key."""
        logger_api.debug("PUT /events/%s/files/%s user=%s", event_key, file_key, g.user.uid)
        interface: InterfaceApiCalendarEventFile = g.inter
        upload: FileStorage = files["file"]
        return interface.update_event_file(
            event_key, file_key, data=upload.stream.read(), filename=upload.filename or "", mime_type=upload.mimetype
        )

    @blp.response(200, EventFileResponseSchema)
    def delete(self, event_key: str, file_key: str) -> ResponseReturnValue:
        """Remove a file from an event."""
        logger_api.debug("DELETE /events/%s/files/%s user=%s", event_key, file_key, g.user.uid)
        interface: InterfaceApiCalendarEventFile = g.inter
        return interface.delete_event_file(event_key, file_key)


@blp.route("/freebusy")
class ApiFreeBusy(MethodView):
    """API to query free/busy information for a user."""
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarFreeBusy

    @blp.arguments(FreeBusyRequestSchema)
    @blp.response(200, FreeBusyResponseSchema)
    def post(self, body: dict) -> ResponseReturnValue:
        """Return free/busy periods for the target users as JSON."""
        logger_api.debug("POST /freebusy user=%s targets=%s", g.user.uid, body.get("target_uids"))
        interface: InterfaceApiCalendarFreeBusy = g.inter
        return interface.get_freebusy(body)


@blp.route("/reminders")
class ApiReminderList(MethodView):
    """API to list pending reminders for the current user."""
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarReminder

    @blp.arguments(ReminderQueryArgsSchema, location="query", arg_name="query_args")
    @blp.response(200, ReminderListResponseSchema)
    def get(self, query_args: dict) -> ResponseReturnValue:
        """Return reminders whose trigger_at falls within the next N minutes."""
        logger_api.debug("GET /reminders user=%s args=%s", g.user.uid, query_args)
        interface: InterfaceApiCalendarReminder = g.inter
        return interface.get_reminders(query_args)


@blp.route("/calendars/<string:key>/share")
class ApiCalendarShare(MethodView):
    """API to manage calendar sharing and user permissions."""
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarCalendar

    @blp.response(200, CalendarShareResponseSchema, example=CalendarShareResponseSchema.example())
    def get(self, key: str) -> ResponseReturnValue:
        """Get all user permissions for a calendar."""
        logger_api.debug("GET /calendars/%s/share user=%s", key, g.user.uid)
        interface: InterfaceApiCalendarCalendar = g.inter
        return interface.get_calendar_share(key)

    @blp.arguments(CalendarSharePatchSchema(many=True), example=CalendarSharePatchSchema.example())  # type: ignore [arg-type]
    @blp.response(200, CalendarShareResponseSchema, example=CalendarShareResponseSchema.example())
    def patch(self, body: list[dict], key: str) -> ResponseReturnValue:
        """Partially update user permissions for a calendar.
        
        Only the users specified in the request body are modified.
        Other existing permissions remain unchanged.
        """
        logger_api.debug("PATCH /calendars/%s/share user=%s body=%s", key, g.user.uid, body)
        if is_share_any_auth_forbidden("calendar", body):
            return create_api_base_response(None, ERROR_SHARE_ANY_AUTH_DISABLED)
        interface: InterfaceApiCalendarCalendar = g.inter
        return interface.patch_calendar_share(key, body)

    @blp.arguments(CalendarSharePutSchema(many=True), example=CalendarSharePutSchema.example())  # type: ignore [arg-type]
    @blp.response(200, CalendarShareResponseSchema, example=CalendarShareResponseSchema.example())
    def put(self, body: list[dict], key: str) -> ResponseReturnValue:
        """Replace all user permissions for a calendar.
        
        All existing permissions are replaced by the users specified in the request body.
        """
        logger_api.debug("PUT /calendars/%s/share user=%s body=%s", key, g.user.uid, body)
        if is_share_any_auth_forbidden("calendar", body):
            return create_api_base_response(None, ERROR_SHARE_ANY_AUTH_DISABLED)
        interface: InterfaceApiCalendarCalendar = g.inter
        return interface.put_calendar_share(key, body)

    @blp.arguments(CalendarSharePostSchema(many=True), example=CalendarSharePostSchema.example())  # type: ignore [arg-type]
    @blp.response(200, CalendarShareResponseSchema, example=CalendarShareResponseSchema.example())
    def post(self, body: list[dict], key: str) -> ResponseReturnValue:
        """Grant full modify permissions to one or several users."""
        logger_api.debug("POST /calendars/%s/share user=%s body=%s", key, g.user.uid, body)
        if is_share_any_auth_forbidden("calendar", body):
            return create_api_base_response(None, ERROR_SHARE_ANY_AUTH_DISABLED)
        interface: InterfaceApiCalendarCalendar = g.inter
        return interface.post_calendar_share(key, body)


@blp.route("/shared-calendars/users")
class ApiSharedCalendarUserList(MethodView):
    """API to discover the users sharing calendars with the current user.

    Sharing a calendar only offers it: it shows in GET /calendars once the recipient subscribes.
    Not to be confused with /calendars/{key}/subscription, the public .ics link.
    """
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarCalendar

    @blp.response(200, SharedCalendarUserListResponseSchema)
    @blp.arguments(SharedCalendarQueryArgsSchema, location="query", arg_name="query_args")
    @collection_paginate(blp, can_sort=False, can_filter=False)
    def get(self, query_args: dict, collection_param: CollectionPaginateArgs) -> CustomPaginateResponse:
        """List the users sharing at least one calendar with the user by name.

        The users sharing with "anyone" only are not listed: find the person in the address book, then list
        their folders with GET on the owner (below).

        Each user carries ``mail`` and ``username``: the owner's complete name from the user source.

        Query parameters:
        - ``search``: optional, case-insensitive substring matched against ``mail`` or ``username``
          (minimum 2 non-whitespace characters, otherwise 422).
        - ``page`` (default 1) / ``page_size`` (default 20, max 100): pagination.

        Users are ordered by ``username``, then ``mail``. The total number of matching users is
        returned in the ``X-Pagination`` response header, not in the body.
        """
        logger_api.debug("GET /shared-calendars/users user=%s args=%s params=%s", g.user.uid, query_args, collection_param)
        interface: InterfaceApiCalendarCalendar = g.inter
        return interface.get_shared_calendar_users(collection_param, search=query_args.get("search"))


@blp.route("/shared-calendars/<string:key>")
class ApiSharedCalendarSubscribe(MethodView):
    """API to list the calendars a user shares with the current user, and to subscribe to or unsubscribe from one.

    The path parameter is the owner's mail on GET, the calendar key on PUT.
    """
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarCalendar

    @blp.response(200, SharedCalendarListResponseSchema)
    def get(self, key: str) -> ResponseReturnValue:
        """List the calendars the user ``key`` (owner's uid as the directory gives it, matched exactly) shares with the user, and whether they subscribed.

        Shared by name, or with "anyone" when the user finds the owner in the address book and the owner's domain
        allows sharing with anyone (SOGO_D_FOLDER_DISABLE_SHARING, SOGO_D_FOLDER_DISABLE_SHARING_ANY_AUTH).

        Each calendar carries ``username``: the owner's complete name from the user source.
        Calendars are ordered by ``name``; the list is not paginated.
        """
        logger_api.debug("GET /shared-calendars/%s user=%s", key, g.user.uid)
        interface: InterfaceApiCalendarCalendar = g.inter
        return interface.get_shared_calendars_of(key)

    @blp.arguments(SharedCalendarSubscribeSchema, example=SharedCalendarSubscribeSchema.example())
    @blp.response(200, SharedCalendarResponseSchema)
    def put(self, body: dict, key: str) -> ResponseReturnValue:
        """Subscribe to (``subscribe: 1``) or unsubscribe from (``subscribe: 0``) a shared calendar.

        Subscribing requires view rights on the calendar. Unsubscribing leaves the owner's share
        untouched.
        """
        logger_api.debug("PUT /shared-calendars/%s user=%s body=%s", key, g.user.uid, body)
        interface: InterfaceApiCalendarCalendar = g.inter
        return interface.set_calendar_subscription(key, body)


@blp.route("/external-calendars")
class ApiExternalCalendarList(MethodView):
    """API to list and create external ICS calendar subscriptions."""
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarExternal

    @blp.response(200, ExternalCalendarListResponseSchema)
    def get(self) -> ResponseReturnValue:
        """List all external calendar subscriptions for the current user."""
        logger_api.debug("GET /external-calendars user=%s", g.user.uid)
        interface: InterfaceApiCalendarExternal = g.inter
        return interface.get_all_calendars(source_type="ics")

    @blp.arguments(ExternalCalendarCreateSchema)
    @blp.response(201, ExternalCalendarResponseSchema)
    def post(self, body: dict) -> ResponseReturnValue:
        """Create a new external ICS calendar subscription."""
        logger_api.debug("POST /external-calendars user=%s url=%s", g.user.uid, body.get("url"))
        interface: InterfaceApiCalendarExternal = g.inter
        return interface.create_external_calendar(body)


@blp.route("/external-calendars/<string:key>")
class ApiExternalCalendarDetail(MethodView):
    """API to retrieve, update and delete an external ICS calendar."""
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarExternal

    @blp.response(200, ExternalCalendarResponseSchema)
    def get(self, key: str) -> ResponseReturnValue:
        """Get an external calendar by its key."""
        logger_api.debug("GET /external-calendars/%s user=%s", key, g.user.uid)
        interface: InterfaceApiCalendarExternal = g.inter
        return interface.get_calendar(key)

    @blp.arguments(ExternalCalendarUpdateSchema)
    @blp.response(200, ExternalCalendarResponseSchema)
    def put(self, body: dict, key: str) -> ResponseReturnValue:
        """Update an external calendar."""
        logger_api.debug("PUT /external-calendars/%s user=%s", key, g.user.uid)
        interface: InterfaceApiCalendarExternal = g.inter
        return interface.update_calendar(key, body)

    @blp.response(200, ExternalCalendarResponseSchema)
    def delete(self, key: str) -> ResponseReturnValue:
        """Delete an external calendar and all its mirrored events."""
        logger_api.debug("DELETE /external-calendars/%s user=%s", key, g.user.uid)
        interface: InterfaceApiCalendarExternal = g.inter
        return interface.delete_calendar(key)


@blp.route("/external-calendars/<string:key>/sync")
class ApiExternalCalendarSync(MethodView):
    """API to trigger and monitor sync for an external ICS calendar."""
    interface_class: type[InterfaceApiCalendarBase] = InterfaceApiCalendarExternal

    @blp.response(200, SyncStatusResponseSchema)
    def get(self, key: str) -> ResponseReturnValue:
        """Get the sync status for an external calendar."""
        logger_api.debug("GET /external-calendars/%s/sync user=%s", key, g.user.uid)
        interface: InterfaceApiCalendarExternal = g.inter
        return interface.get_sync_status(key)

    @blp.response(202, SyncTriggerResponseSchema)
    def post(self, key: str) -> ResponseReturnValue:
        """Enqueue a manual sync for an external calendar (returns a job_id)."""
        logger_api.debug("POST /external-calendars/%s/sync user=%s", key, g.user.uid)
        interface: InterfaceApiCalendarExternal = g.inter
        return interface.sync_external_calendar(key)
