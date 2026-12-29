from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from app.module.calendar.CalendarConst import RESOURCE_BOOKING_HORIZON_DAYS
from app.module.calendar.booking.ResourceConflict import ResourceConflict
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.EventStatus import EventStatus
from app.module.calendar.model.enums.ShowAs import ShowAs
from app.module.calendar.rrule.RruleEngine import RruleEngine

if TYPE_CHECKING:
    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.model.CalResource import CalResource

#: Most conflicts reported per resource: a long series against a busy resource would list hundreds.
MAX_CONFLICTS_PER_RESOURCE: int = 20

#: A resource that declined or delegated a booking does not hold the slot.
_NOT_HOLDING: frozenset[AttendeeStatus] = frozenset({AttendeeStatus.DECLINED, AttendeeStatus.DELEGATED})


class ResourceBookingEngine:
    """
    Decide whether a resource can be booked for an event, from the bookings already in its calendar.

    Rules (SOGo 5 behaviour, max_bookings = N):
    - N = 0: no limit, always accepted;
    - N > 0: refused once N bookings overlap an occurrence of the event (cannot be forced);
    - N = -1: a conflict at the first overlapping booking, that the organizer can force.
    Bookings that never count: the event itself (same UID, e.g. on an update), cancelled events,
    transparent events (show as free), and bookings the resource declined or delegated. Deleted events
    are never listed by the calendar sources.
    Unlike SOGo 5, which counts every booking touching the event, N is compared to the bookings held
    at the same time: two bookings one after the other in the slot of the event count as one.
    """

    def __init__(self, rrule_engine: RruleEngine | None = None) -> None:
        self._rrule: RruleEngine = rrule_engine or RruleEngine()

    def booking_window(self, event: CalEvent) -> tuple[datetime, datetime]:
        """
        Range to fetch the resource's bookings for: the event, or for a series its occurrences
        until it ends, at most RESOURCE_BOOKING_HORIZON_DAYS after its start.
        """
        start: datetime = event.require_date_start
        end: datetime = event.require_date_end
        if self._is_series(event):
            horizon: datetime = start + timedelta(days=RESOURCE_BOOKING_HORIZON_DAYS)
            last: datetime | None = self._rrule.get_max_date(event)
            end = max(end, horizon if last is None else min(last, horizon))
        return start, end

    def check(self, event: CalEvent, resource: CalResource, bookings: list[CalEvent]) -> list[ResourceConflict]:
        """
        Return the bookings preventing the resource from accepting the event, empty if it can accept.

        :param event: The event to book the resource for (new state, before it is saved)
        :param resource: The resource invited
        :param bookings: Events of the resource's calendar over booking_window (recurring ones expanded)
        :return: The conflicts; each is forceable only when the resource has max_bookings = -1
        """
        if resource.max_bookings == 0 or not self.books_resource(event):
            return []
        held: list[tuple[datetime, datetime]] = [
            (booking.require_date_start, booking.require_date_end)
            for booking in bookings if self._holds_slot(booking, event, resource)
        ]
        if not held:
            return []

        forceable: bool = resource.max_bookings < 0
        conflicts: list[ResourceConflict] = []
        seen: set[tuple[datetime, datetime]] = set()
        for occ_start, occ_end in self._occurrences(event):
            overlapping = [(start, end) for start, end in held if start < occ_end and end > occ_start]
            if not overlapping:
                continue
            if not forceable and self._max_simultaneous(overlapping, occ_start, occ_end) < resource.max_bookings:
                continue
            for slot in overlapping:
                if slot in seen:
                    continue
                seen.add(slot)
                conflicts.append(ResourceConflict(
                    resource_email=resource.email, resource_name=resource.name,
                    date_start=slot[0], date_end=slot[1], forceable=forceable,
                ))
                if len(conflicts) >= MAX_CONFLICTS_PER_RESOURCE:
                    return conflicts
        return conflicts

    @staticmethod
    def books_resource(event: CalEvent) -> bool:
        """False for an event that holds no slot: cancelled, or transparent (show as free)."""
        return event.status != EventStatus.CANCELLED and event.show_as != ShowAs.FREE

    @staticmethod
    def _is_series(event: CalEvent) -> bool:
        """True for a recurring master (an occurrence carries a recurrence_id and is checked alone)."""
        return event.recurrence_rule is not None and event.recurrence_id is None

    def _occurrences(self, event: CalEvent) -> list[tuple[datetime, datetime]]:
        """Slots of the event: itself, or the occurrences of a series in booking_window."""
        if not self._is_series(event):
            return [(event.require_date_start, event.require_date_end)]
        start, end = self.booking_window(event)
        return [
            (occ.require_date_start, occ.require_date_end)
            for occ in self._rrule.expand(event, start, end)
            if self.books_resource(occ)
        ]

    @classmethod
    def holds_slot(cls, booking: CalEvent, resource_email: str) -> bool:
        """True if a booking of the resource's calendar holds a slot: neither cancelled nor transparent, and
        not declined or delegated by the resource. Shared by the booking check and the free/busy of a resource,
        so both see the same bookings.

        :param booking: An event of the resource's calendar
        :param resource_email: The resource's address, lowercased
        """
        if not cls.books_resource(booking):
            return False
        for attendee in booking.attendees:
            if attendee.email.lower() == resource_email:
                return attendee.status not in _NOT_HOLDING
        return True

    def _holds_slot(self, booking: CalEvent, event: CalEvent, resource: CalResource) -> bool:
        """True if a booking of the resource's calendar holds its slot against the event (never the event itself)."""
        if booking.uid is not None and booking.uid == event.uid:
            return False
        return self.holds_slot(booking, resource.email_key)

    @staticmethod
    def _max_simultaneous(slots: list[tuple[datetime, datetime]], start: datetime, end: datetime) -> int:
        """Highest number of slots held at the same time within [start, end[."""
        points: list[tuple[datetime, int]] = []
        for slot_start, slot_end in slots:
            points.append((max(slot_start, start), 1))
            points.append((min(slot_end, end), -1))
        # At the same instant a slot ending frees its place before the next one starts
        points.sort(key=lambda point: (point[0], point[1]))
        current = highest = 0
        for _, delta in points:
            current += delta
            highest = max(highest, current)
        return highest
