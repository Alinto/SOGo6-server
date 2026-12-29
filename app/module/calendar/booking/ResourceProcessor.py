from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.module.calendar.CalendarConst import DEFAULT_CALENDAR_NAME, RESOURCE_LOCK_KEY_PREFIX
from app.module.calendar.booking.ResourceBookingEngine import ResourceBookingEngine
from app.module.calendar.booking.ResourceBookingException import ResourceBookingException
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.CalUserType import CalUserType
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_calendar

if TYPE_CHECKING:
    from app.module.calendar.acl.CalendarAclEngine import CalendarAclEngine
    from app.module.calendar.booking.ResourceConflict import ResourceConflict
    from app.module.calendar.calendar.CalendarProcessor import CalendarProcessor
    from app.module.calendar.model.CalAttendee import CalAttendee
    from app.module.calendar.model.CalCalendar import CalCalendar
    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.model.CalResource import CalResource
    from app.module.calendar.source.CalendarSource import CalendarSource
    from app.module.calendar.source.CalendarSources import CalendarSources


class ResourceProcessor:
    """The resources (rooms, things) invited to the events: their personal calendar, created the first time it is
    needed, and their booking, checked before an event inviting them is saved."""

    def __init__(self, sources: CalendarSources, acl: CalendarAclEngine, calendars: CalendarProcessor) -> None:
        self._sources: CalendarSources = sources
        self._acl: CalendarAclEngine = acl
        self._calendars: CalendarProcessor = calendars

    @staticmethod
    def lock_keys(args: dict[str, Any]) -> list[str]:
        """Booking lock keys of a call with a ``resources`` argument: one per resource, so only the bookings of the
        same resource wait for each other; none (no lock, no call to Redis) for an event without resource.

        The key is the resource uid, not the address invited: a resource with several addresses is still one lock."""
        resources: list[CalResource] = args.get("resources") or []
        return sorted({f"{RESOURCE_LOCK_KEY_PREFIX}{resource.uid}" for resource in resources})

    def ensure_resource_calendar(self, resource: CalResource) -> tuple[CalCalendar, bool]:
        """Return the personal calendar of a resource, creating it the first time it is needed.

        A resource never logs in, so its calendar is created on its first booking (or any first need).
        On creation only, "anyone" (<default>) gets resource.default_acl on every class: seeing the
        calendar is what allows booking it. An existing calendar is returned as is: changing the
        default ACL setting never touches it. The calendar is flagged is_resource (its "anyone" share
        then means anyone who finds the resource); a calendar created before the flag gets it here.

        :return: The calendar, and True when it was just created
        """
        existing: CalendarSource | None = self._sources.get_default(resource.uid)
        if existing is not None:
            if not existing.calendar.is_resource:
                existing.calendar.is_resource = True
                existing.update_calendar(existing.calendar)
            return existing.calendar, False
        calendar: CalCalendar = self._calendars.create_personal_calendar(
            user_uid=resource.uid, name=resource.name or DEFAULT_CALENDAR_NAME, is_resource=True
        )
        if resource.default_acl != "none":
            self._acl.share_with_anyone(
                calendar=calendar,
                rights={
                    "public": resource.default_acl,
                    "confidential": resource.default_acl,
                    "private": resource.default_acl,
                    "can_create_objects": False,
                    "can_erase_objects": False,
                },
            )
        logger_calendar.info(
            "Created the personal calendar of resource %s (default share: %s)", resource.uid, resource.default_acl
        )
        return calendar, True

    def book_resources(self, booker_uid: str, event: CalEvent, resources: list[CalResource], force: bool) -> None:
        """Book the resources invited to the event, before it is saved: accept them or raise.

        Each resource in the attendee list is checked against its calendar (ResourceBookingEngine).
        When every resource can be booked, its attendee entry is set to ACCEPTED (RSVP removed) in the
        event, so the copies propagated to every attendee carry it. Otherwise nothing is saved:
        - ERROR_CALENDAR_RESOURCE_ACCESS_DENIED: the user of the request cannot see a resource's calendar;
        - ERROR_CALENDAR_RESOURCE_MAX_BOOKINGS: a resource with max_bookings > 0 is full (never forced);
        - ERROR_CALENDAR_RESOURCE_BUSY: a resource with max_bookings = -1 is booked, unless force is set.
        A cancelled or transparent event holds no slot: its resources are not checked again.

        :param booker_uid: Uid of the user of the request: the organizer, or their delegate writing in the organizer's
            calendar. The resources were found as this user sees them (find_calendar_resources binds with their
            credentials, and "anyone" follows their scope), so the right to book is checked for them too.
        :param event: New state of the event, modified in place
        :param resources: Resources found among the attendees (others are ignored)
        :param force: The organizer forces a booking in conflict (max_bookings = -1 only)
        """
        if not resources or not event.attendees:
            return
        by_email: dict[str, CalResource] = {resource.email_key: resource for resource in resources}
        invited: list[tuple[CalAttendee, CalResource]] = [
            (attendee, by_email[attendee.email.lower()])
            for attendee in event.attendees
            if attendee.email.lower() in by_email
        ]
        if not invited or not ResourceBookingEngine.books_resource(event):
            return

        engine: ResourceBookingEngine = ResourceBookingEngine()
        window_start, window_end = engine.booking_window(event)
        conflicts: list[ResourceConflict] = []
        for _, resource in invited:
            calendar, _ = self.ensure_resource_calendar(resource)
            if not self._can_book(booker_uid=booker_uid, resource=resource, calendar=calendar):
                logger_calendar.info(
                    "User %s cannot book resource %s: no access to its calendar", booker_uid, resource.uid
                )
                raise RequestException(error=err.ERROR_CALENDAR_RESOURCE_ACCESS_DENIED)
            if resource.max_bookings == 0:
                continue  # No limit: nothing to read, the bookings never prevent it
            bookings: list[CalEvent] = self._sources.get(calendar).get_all_events(window_start, window_end)
            conflicts.extend(engine.check(event, resource, bookings))

        if any(not conflict.forceable for conflict in conflicts):
            raise ResourceBookingException(err.ERROR_CALENDAR_RESOURCE_MAX_BOOKINGS, conflicts)
        if conflicts and not force:
            raise ResourceBookingException(err.ERROR_CALENDAR_RESOURCE_BUSY, conflicts)

        for attendee, _ in invited:
            attendee.status = AttendeeStatus.ACCEPTED
            attendee.rsvp = False
            if attendee.cutype in (CalUserType.INDIVIDUAL, CalUserType.UNKNOWN):
                attendee.cutype = CalUserType.RESOURCE

    def _can_book(self, booker_uid: str, resource: CalResource, calendar: CalCalendar) -> bool:
        """True if the user of the request (organizer or delegate) may book the resource: they can see its personal
        calendar (any level).

        As in SOGo 5 booking is not a right of its own. The user's own share wins; failing that the
        "anyone" (<default>) share counts. The resource was found in the user sources of the user's
        domain, so the <default> share applies whatever their mail domain.
        """
        if booker_uid == resource.uid:
            return True
        return self._acl.sees_by_name_or_anyone(user_uid=booker_uid, calendar=calendar)
