from __future__ import annotations

from marshmallow import Schema, fields

from app.api.v1.calendar.schemas.event import DateTimeEndUtcField, DateTimeUtcField
from app.utils.api.ApiBaseResponse import ApiBaseResponse


class AdminDomainArgsSchema(Schema):
    """Query string naming the domain whose settings (user sources...) apply."""

    domain = fields.String(load_default="", metadata={
        "description": "Domain of the user or resource. Empty for the default domain settings "
                       "(or taken from the uid when it is an email address).",
        "example": "example.org"})


class AdminEventsArgsSchema(Schema):
    """Query string for the history of a calendar."""

    start = DateTimeUtcField(required=True, metadata={"example": "2026-01-01T00:00:00Z"})
    end = DateTimeEndUtcField(required=True, metadata={"example": "2026-12-31T23:59:59Z"})
    include_deleted = fields.Boolean(load_default=False, metadata={
        "description": "Also return the deleted events (until they are purged).", "example": True})


class AdminCleanArgsSchema(Schema):
    """Query string for the purge of deleted events."""

    calendar_key = fields.String(load_default=None, allow_none=True, metadata={
        "description": "Purge this calendar only; every calendar of the owner when omitted."})


class AdminResourceSchema(Schema):
    """A resource of a user source."""

    uid = fields.String(metadata={"example": "room-a"})
    name = fields.String(metadata={"example": "Room A"})
    email = fields.String(metadata={"example": "room-a@example.org"})
    us_uid = fields.String(metadata={"description": "User source holding the resource.", "example": "ldap_ex"})
    max_bookings = fields.Integer(metadata={
        "description": "Simultaneous bookings allowed: 0 no limit, N at most N, -1 one but it can be forced.", "example": 1})
    calendar_key = fields.String(allow_none=True, metadata={
        "description": "Key of the resource calendar, null until the resource is first booked."})


class AdminResourceListDataSchema(Schema):
    """Data of GET /calendar/resources."""

    resources = fields.List(fields.Nested(AdminResourceSchema))


class AdminResourceListSchema(ApiBaseResponse):
    """Response of GET /calendar/resources."""

    data = fields.Nested(AdminResourceListDataSchema, allow_none=True)


class AdminEventListDataSchema(Schema):
    """Data of the history of a calendar: events as GET /events gives them, plus ``is_deleted``."""

    events = fields.List(fields.Dict())


class AdminEventListSchema(ApiBaseResponse):
    """Response of GET /calendar/users/{owner_uid}/calendars/{key}/events."""

    data = fields.Nested(AdminEventListDataSchema, allow_none=True)


class AdminEventSchema(ApiBaseResponse):
    """Response carrying one event."""

    data = fields.Dict(allow_none=True)


class AdminCalendarListSchema(ApiBaseResponse):
    """Response of GET /calendar/users/{owner_uid}/calendars."""

    data = fields.List(fields.Dict(), allow_none=True)


class AdminCleanDataSchema(Schema):
    """Data of the purge of deleted events."""

    purged = fields.Integer(metadata={"description": "Rows physically removed."})


class AdminCleanSchema(ApiBaseResponse):
    """Response of POST /calendar/users/{owner_uid}/clean."""

    data = fields.Nested(AdminCleanDataSchema, allow_none=True)


class AdminRemoveResourceDataSchema(Schema):
    """Data of the removal of a resource from an event."""

    event = fields.Dict(metadata={"description": "The event without the resource (the organizer's copy when local)."})
    notified = fields.Boolean(metadata={"description": "The attendees were sent the update (organizer local)."})


class AdminRemoveResourceSchema(ApiBaseResponse):
    """Response of DELETE /calendar/resources/{uid}/events/{event_key}."""

    data = fields.Nested(AdminRemoveResourceDataSchema, allow_none=True)
