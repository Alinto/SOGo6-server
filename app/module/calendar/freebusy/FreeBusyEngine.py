from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from app.module.calendar.booking.ResourceBookingEngine import ResourceBookingEngine
from app.module.calendar.model.CalFreeBusyPeriod import CalFreeBusyPeriod
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.EventStatus import EventStatus
from app.module.calendar.model.enums.EventVisibility import EventVisibility
from app.module.calendar.model.enums.FreeBusyType import FreeBusyType
from app.module.calendar.model.enums.ShowAs import ShowAs
from app.utils.datetime.DateTimeUtils import combine_in_tz_to_utc, resolve_tz

if TYPE_CHECKING:
    from app.module.calendar.model.CalEvent import CalEvent

# Weekdays considered non-working (weekday() convention: Monday=0 ... Sunday=6).
# Saturday=5, Sunday=6.
# TODO: Check if this can be defined by users  # pylint: disable=fixme
_NON_WORKING_WEEKDAYS: frozenset[int] = frozenset({5, 6})

# Answers of the person that free its time, and the ones that keep it only tentatively busy
_ANSWERS_NOT_BUSY: frozenset[AttendeeStatus] = frozenset({AttendeeStatus.DECLINED, AttendeeStatus.DELEGATED})
_ANSWERS_TENTATIVE: frozenset[AttendeeStatus] = frozenset({AttendeeStatus.NEEDS_ACTION, AttendeeStatus.TENTATIVE})

_SHOW_AS_TO_FB_TYPE: dict[ShowAs, FreeBusyType] = {
    ShowAs.BUSY: FreeBusyType.BUSY,
    ShowAs.OUT_OF_OFFICE: FreeBusyType.UNAVAILABLE,
    ShowAs.TENTATIVE: FreeBusyType.TENTATIVE,
}


@dataclass
class FreeBusyPrefs:
    """User preferences that influence FreeBusy computation."""

    busy_off_hours: bool = False
    workday_start: str = "09:00"   # HH:MM in the user's local timezone
    workday_end: str = "18:00"     # HH:MM in the user's local timezone
    timezone: str = "UTC"          # IANA timezone name (SOGO_U_TIMEZONE)


class FreeBusyEngine:
    """Computes free/busy periods from a list of calendar events."""

    def compute(  # pylint: disable=too-many-locals
        self,
        events: list[CalEvent],
        start: datetime,
        end: datetime,
        prefs: FreeBusyPrefs,
        addresses: frozenset[str] = frozenset(),
    ) -> list[CalFreeBusyPeriod]:
        """Return merged, sorted free/busy periods for the given event list.

        Events with show_as=free or status=cancelled are excluded, busy ones with status=tentative are tentative.
        With the addresses of the person, in lowercase, its answer counts as well: an invitation it declined or
        delegated is excluded, a busy one it has not answered or answered tentatively is tentative.
        If prefs.busy_off_hours is True, periods outside working hours and on
        non-working days are added as UNAVAILABLE.
        """
        periods: list[CalFreeBusyPeriod] = []

        for event in events:
            # Cancelled events are never busy regardless of show_as
            if event.status == EventStatus.CANCELLED:
                continue
            # show_as=free has no mapping and is excluded
            fb_type = _SHOW_AS_TO_FB_TYPE.get(event.show_as)
            if fb_type is None:
                continue
            # A busy event not confirmed yet is tentatively busy (RFC 4791 section 7.10)
            if fb_type == FreeBusyType.BUSY and event.status == EventStatus.TENTATIVE:
                fb_type = FreeBusyType.TENTATIVE
            # The answer of the person to the invitation
            participation: AttendeeStatus | None = event.participation_for(addresses)
            if participation in _ANSWERS_NOT_BUSY:
                continue
            if fb_type == FreeBusyType.BUSY and participation in _ANSWERS_TENTATIVE:
                fb_type = FreeBusyType.TENTATIVE
            # Clip the event to the queried range; discard zero-duration results
            clipped_start = max(event.require_date_start, start)
            clipped_end = min(event.require_date_end, end)
            if clipped_start >= clipped_end:
                continue
            # Expose the title only for public events
            title = event.title if event.visibility == EventVisibility.PUBLIC else None
            periods.append(CalFreeBusyPeriod(
                date_start=clipped_start,
                date_end=clipped_end,
                fb_type=fb_type,
                title=title,
            ))

        if prefs.busy_off_hours:
            user_tz = resolve_tz(prefs.timezone)
            work_start = self._parse_time(prefs.workday_start)
            work_end = self._parse_time(prefs.workday_end)
            periods.extend(self._unavailable_periods(start, end, work_start, work_end, user_tz))

        return self._merge(periods)

    def _unavailable_periods(  # pylint: disable=too-many-locals
        self,
        start: datetime,
        end: datetime,
        work_start: time,
        work_end: time,
        user_tz: ZoneInfo,
    ) -> list[CalFreeBusyPeriod]:
        """Generate UNAVAILABLE periods for time outside working hours."""
        periods: list[CalFreeBusyPeriod] = []

        # Convert to user's local timezone to iterate over calendar days as they appear to the user.
        local_start = start.astimezone(user_tz)
        local_end = end.astimezone(user_tz)
        current_date = local_start.date()

        while current_date <= local_end.date():
            day_start_utc = combine_in_tz_to_utc(current_date, time(0, 0, 0), user_tz)
            day_end_utc = combine_in_tz_to_utc(current_date, time(23, 59, 59), user_tz)

            p_start = max(day_start_utc, start)
            p_end = min(day_end_utc, end)

            if p_start >= p_end:
                current_date += timedelta(days=1)
                continue

            if current_date.weekday() in _NON_WORKING_WEEKDAYS:
                periods.append(CalFreeBusyPeriod(p_start, p_end, FreeBusyType.UNAVAILABLE))
            else:
                work_start_utc = combine_in_tz_to_utc(current_date, work_start, user_tz)
                work_end_utc = combine_in_tz_to_utc(current_date, work_end, user_tz)

                before_end = min(work_start_utc, p_end)
                if p_start < before_end:
                    periods.append(CalFreeBusyPeriod(p_start, before_end, FreeBusyType.UNAVAILABLE))

                after_start = max(work_end_utc, p_start)
                if after_start < p_end:
                    periods.append(CalFreeBusyPeriod(after_start, p_end, FreeBusyType.UNAVAILABLE))

            current_date += timedelta(days=1)

        return periods

    def compute_resource(
        self,
        events: list[CalEvent],
        start: datetime,
        end: datetime,
        max_bookings: int,
        resource_email: str,
    ) -> list[CalFreeBusyPeriod]:
        """Return the busy periods of a resource, from its maximum simultaneous bookings (SOGo 5 rules).

        - max_bookings = 0: no limit, the resource is always free;
        - max_bookings > 0: busy only where max_bookings bookings overlap (it cannot take one more);
        - max_bookings < 0: busy from the first booking.
        Bookings counted are the ones holding a slot, as for the booking check (ResourceBookingEngine.holds_slot):
        cancelled and transparent events, and bookings the resource declined or delegated, are left out.
        Titles are never given: who booked a resource and for what is not shown.

        :param resource_email: The resource's address, to find its own status in each booking
        """
        if max_bookings == 0:
            return []
        threshold: int = 1 if max_bookings < 0 else max_bookings
        resource_email = resource_email.lower()
        points: list[tuple[datetime, int]] = []
        for event in events:
            if not ResourceBookingEngine.holds_slot(event, resource_email):
                continue
            clipped_start = max(event.require_date_start, start)
            clipped_end = min(event.require_date_end, end)
            if clipped_start >= clipped_end:
                continue
            points.append((clipped_start, 1))
            points.append((clipped_end, -1))
        # At the same instant a booking ending frees its place before the next one starts
        points.sort(key=lambda point: (point[0], point[1]))

        periods: list[CalFreeBusyPeriod] = []
        current: int = 0
        busy_since: datetime | None = None
        for instant, delta in points:
            current += delta
            if current >= threshold and busy_since is None:
                busy_since = instant
            elif current < threshold and busy_since is not None:
                if busy_since < instant:
                    periods.append(CalFreeBusyPeriod(busy_since, instant, FreeBusyType.BUSY))
                busy_since = None
        return self._merge(periods)

    @staticmethod
    def _merge(periods: list[CalFreeBusyPeriod]) -> list[CalFreeBusyPeriod]:
        """Merge overlapping or adjacent periods of the same type, sort by date_start."""
        if not periods:
            return []
        sorted_periods = sorted(periods, key=lambda p: (p.fb_type.value, p.date_start))
        merged: list[CalFreeBusyPeriod] = []
        current = sorted_periods[0]
        for period in sorted_periods[1:]:
            if period.fb_type == current.fb_type and period.date_start < current.date_end:
                merged_title = current.title if current.title == period.title else None
                current = CalFreeBusyPeriod(
                    date_start=current.date_start,
                    date_end=max(current.date_end, period.date_end),
                    fb_type=current.fb_type,
                    title=merged_title,
                )
            else:
                merged.append(current)
                current = period
        merged.append(current)
        merged.sort(key=lambda p: p.date_start)
        return merged

    @staticmethod
    def _parse_time(value: str) -> time:
        """Parse a time string into a datetime.time object.

        Expects 24-hour format HH:MM. Any other format (e.g. AM/PM) raises ValueError.
        # TODO: validate HH:MM format at settings write time to prevent silent failures here.
        """
        h, m = value.split(":")
        return time(int(h), int(m), 0)
