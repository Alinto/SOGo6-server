from __future__ import annotations
from typing import TYPE_CHECKING

from flask import g
from flask.views import MethodView
from flask.typing import ResponseReturnValue
from flask_smorest import Blueprint

from app.api.v1.calendar.schemas.calendar import CalendarSharePatchSchema, CalendarSharePutSchema, CalendarShareResponseSchema
from app.interface.admin.InterfaceApiAdminCalendar import InterfaceApiAdminCalendar
from app.utils.logger.logger import logger_api

from .schema import adminCalendar as sch

if TYPE_CHECKING:
    from app.config.settings.ProcessSetting import ProcessSetting


blp = Blueprint("Admin Calendars", __name__, url_prefix="/calendar")


@blp.before_request
def init_admin_calendar() -> None:
    """
    Initialize the interface and anything else required for the request.
    """
    logger_api.debug("Calling before_request for ApiAdminCalendar")
    process: ProcessSetting = g.process_settings
    g.inter = InterfaceApiAdminCalendar(process_setting=process, default_domain_settings=g.get("default_domain_settings", {}))


@blp.route("/resources")
class ApiAdminCalendarResources(MethodView):
    """Resources (rooms, equipment...) of the user sources of a domain."""

    @blp.arguments(sch.AdminDomainArgsSchema, location="query", arg_name="args")
    @blp.response(200, sch.AdminResourceListSchema)
    def get(self, args: dict) -> ResponseReturnValue:
        """
        List every resource of the user sources of the domain with US_HAS_RESOURCE, sorted by name.

        ``calendar_key`` is the resource calendar, to read its history
        (GET /calendar/users/{uid}/calendars/{key}/events); null until the resource is first booked.
        """
        logger_api.debug("GET admin /calendar/resources domain=%s", args["domain"])
        interface: InterfaceApiAdminCalendar = g.inter
        return interface.list_resources(args["domain"])


@blp.route("/resources/<string:resource_uid>/events/<string:event_key>")
class ApiAdminCalendarResourceBooking(MethodView):
    """The booking of a resource by an event."""

    @blp.arguments(sch.AdminDomainArgsSchema, location="query", arg_name="args")
    @blp.response(200, sch.AdminRemoveResourceSchema)
    def delete(self, args: dict, resource_uid: str, event_key: str) -> ResponseReturnValue:
        """
        Take the resource off the event ``event_key`` (key in the resource calendar).

        The booking is deleted and the resource leaves the attendee list of the copies of the organizer
        and of the attendees (SEQUENCE increased). When the organizer is local, the attendees get the
        update from the organizer's address (``notified``); the resource is never notified.
        To only free the resource calendar, use DELETE /calendar/users/{uid}/calendars/{key}/events/{event_key}.
        """
        logger_api.debug("DELETE admin /calendar/resources/%s/events/%s", resource_uid, event_key)
        interface: InterfaceApiAdminCalendar = g.inter
        return interface.remove_resource_from_event(args["domain"], resource_uid, event_key)


@blp.route("/users/<string:owner_uid>/calendars")
class ApiAdminCalendarCalendars(MethodView):
    """Calendars of a user or of a resource."""

    @blp.response(200, sch.AdminCalendarListSchema)
    def get(self, owner_uid: str) -> ResponseReturnValue:
        """List the calendars owned by ``owner_uid`` (user or resource uid)."""
        logger_api.debug("GET admin /calendar/users/%s/calendars", owner_uid)
        interface: InterfaceApiAdminCalendar = g.inter
        return interface.list_calendars(owner_uid)


@blp.route("/users/<string:owner_uid>/calendars/<string:calendar_key>/events")
class ApiAdminCalendarEvents(MethodView):
    """History of a calendar."""

    @blp.arguments(sch.AdminEventsArgsSchema, location="query", arg_name="args")
    @blp.response(200, sch.AdminEventListSchema)
    def get(self, args: dict, owner_uid: str, calendar_key: str) -> ResponseReturnValue:
        """
        Every stored event of the calendar between ``start`` and ``end``, in full whatever its privacy,
        with ``is_deleted``. Series are not expanded: the master row and its detached occurrences.
        The range is at most 366 days (400 S000606 above). Each read is logged (administrator, owner, calendar, range).
        Deleted events are returned with ``include_deleted`` until they are purged (POST .../clean).
        """
        logger_api.debug("GET admin /calendar/users/%s/calendars/%s/events %s", owner_uid, calendar_key, args)
        interface: InterfaceApiAdminCalendar = g.inter
        return interface.list_events(g.admin.uid, owner_uid, calendar_key, args["start"], args["end"], args["include_deleted"])


@blp.route("/users/<string:owner_uid>/calendars/<string:calendar_key>/events/<string:event_key>")
class ApiAdminCalendarEvent(MethodView):
    """An event of a calendar."""

    @blp.response(200, sch.AdminEventSchema)
    def delete(self, owner_uid: str, calendar_key: str, event_key: str) -> ResponseReturnValue:
        """
        Delete the event (the whole series) from this calendar only, nobody is notified.
        On a resource calendar it frees the resource; the other copies of the event are left unchanged.
        """
        logger_api.debug("DELETE admin /calendar/users/%s/calendars/%s/events/%s", owner_uid, calendar_key, event_key)
        interface: InterfaceApiAdminCalendar = g.inter
        return interface.delete_event(owner_uid, calendar_key, event_key)


@blp.route("/users/<string:owner_uid>/clean")
class ApiAdminCalendarClean(MethodView):
    """Purge of the deleted events."""

    @blp.arguments(sch.AdminCleanArgsSchema, location="query", arg_name="args")
    @blp.response(200, sch.AdminCleanSchema)
    def post(self, args: dict, owner_uid: str) -> ResponseReturnValue:
        """
        Physically remove the deleted events of one calendar (``calendar_key``) or of every calendar of
        ``owner_uid``. They leave the history for good: this cannot be undone.
        """
        logger_api.debug("POST admin /calendar/users/%s/clean %s", owner_uid, args)
        interface: InterfaceApiAdminCalendar = g.inter
        return interface.clean(owner_uid, args.get("calendar_key"))


@blp.route("/users/<string:owner_uid>/calendars/<string:calendar_key>/acl")
class ApiAdminCalendarAcl(MethodView):
    """Sharing (ACL) of any calendar, users' and resources' ones."""

    @blp.arguments(sch.AdminDomainArgsSchema, location="query", arg_name="args")
    @blp.response(200, CalendarShareResponseSchema)
    def get(self, args: dict, owner_uid: str, calendar_key: str) -> ResponseReturnValue:
        """List the rights granted on the calendar, as GET /calendars/{key}/share for its owner."""
        logger_api.debug("GET admin /calendar/users/%s/calendars/%s/acl", owner_uid, calendar_key)
        interface: InterfaceApiAdminCalendar = g.inter
        return interface.get_acl(owner_uid, args["domain"], calendar_key)

    @blp.arguments(sch.AdminDomainArgsSchema, location="query", arg_name="args")
    @blp.arguments(CalendarSharePutSchema(many=True), example=CalendarSharePutSchema.example())  # type: ignore [arg-type]
    @blp.response(200, CalendarShareResponseSchema)
    def put(self, args: dict, body: list[dict], owner_uid: str, calendar_key: str) -> ResponseReturnValue:
        """
        Replace every right on the calendar, as PUT /calendars/{key}/share for its owner.
        On a resource calendar, ``user_class: anyone`` sets who can see (and so book) the resource.
        """
        logger_api.debug("PUT admin /calendar/users/%s/calendars/%s/acl", owner_uid, calendar_key)
        interface: InterfaceApiAdminCalendar = g.inter
        return interface.put_acl(owner_uid, args["domain"], calendar_key, body)

    @blp.arguments(sch.AdminDomainArgsSchema, location="query", arg_name="args")
    @blp.arguments(CalendarSharePatchSchema(many=True), example=CalendarSharePatchSchema.example())  # type: ignore [arg-type]
    @blp.response(200, CalendarShareResponseSchema)
    def patch(self, args: dict, body: list[dict], owner_uid: str, calendar_key: str) -> ResponseReturnValue:
        """Grant or change the rights of the given users only, as PATCH /calendars/{key}/share for its owner."""
        logger_api.debug("PATCH admin /calendar/users/%s/calendars/%s/acl", owner_uid, calendar_key)
        interface: InterfaceApiAdminCalendar = g.inter
        return interface.patch_acl(owner_uid, args["domain"], calendar_key, body)
