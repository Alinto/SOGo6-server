"""Calendar interface of the DAV server.

Like ``InterfaceAgentCalendar``: no Flask context, no HTTP response formatting. The ``RequestException`` of the
module goes up to the DAV dispatcher, which answers its HTTP status.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from itertools import batched
from typing import TYPE_CHECKING

from app.manager.dav.protocol.DavProtocolConst import CALDAV_CALENDAR_TIMEZONE
from app.module.calendar.CalendarConst import MAX_EVENT_FETCH_DAYS, MAX_RRULE_EXPANSION_YEARS
from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.module.calendar.freebusy.FreeBusyEngine import FreeBusyPrefs
from app.module.calendar.model.CalFreeBusyResult import CalFreeBusyResult
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.serializer.CalCalendarTimezoneDeserializerIcal import CalCalendarTimezoneDeserializerIcal
from app.module.calendar.serializer.CalCalendarTimezoneSerializerIcal import CalCalendarTimezoneSerializerIcal
from app.module.calendar.serializer.CalEventSerializerIcal import CalEventSerializerIcal
from app.module.calendar.serializer.CalEventsSerializerIcal import CalEventsSerializerIcal
from app.module.calendar.serializer.CalFreeBusyPeriodsSerializerIcal import CalFreeBusyPeriodsSerializerIcal
from app.module.calendar.serializer.CalObjectInstancesSerializerIcal import CalObjectInstancesSerializerIcal
from app.module.calendar.serializer.CalObjectSerializerIcal import CalObjectSerializerIcal
from app.utils import errors as err
from app.utils.exceptions import BugException, RequestException
from app.utils.logger.logger import logger_dav

if TYPE_CHECKING:
    from app.auth.User import User
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.manager.cache.ClientRedis import ClientRedis
    from app.manager.dav.protocol.model.CalendarFilter import CalendarFilter
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue
    from app.module.calendar.model.CalCalendar import CalCalendar
    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.model.CalFreeBusyPeriod import CalFreeBusyPeriod
    from app.utils.serializer.Serializer import Serializer


class InterfaceDavCalendar:  # pylint: disable=too-many-instance-attributes
    """Calendars of the user of a DAV request and their events, as the properties of their resources.

    An event here is a calendar object (RFC 4791 section 4.1): the rows of one UID as the calendar module stores them,
    a recurring master with its detached occurrences, a single event or a task, named after the key of its first
    row. The interface lives for one request: what it reads is kept until the end of the request.
    """

    # Keys or UIDs given to one listing of the calendar module: a report naming many events never builds one huge
    # query
    _VALUES_PER_READ: int = 200
    # Types of a filter
    _COMPONENTS: dict[str | None, ComponentType] = {"VEVENT": ComponentType.EVENT, "VTODO": ComponentType.TASK}
    # Slices of the range of a listing read at most to find the occurrences of the series in a time range
    _MAX_SLICES: int = 10
    # A range left open ends where the calendar module stops expanding a series, at the end of the calendar at most
    _EXPANSION_LENGTH: timedelta = timedelta(days=365 * MAX_RRULE_EXPANSION_YEARS)
    _LAST_DAY: datetime = datetime(9999, 12, 31, tzinfo=timezone.utc)

    def __init__(
        self,
        process_setting: ProcessSetting,
        user: User,
        cache: ClientRedis,
        calendar_serializer: Serializer[CalCalendar, dict[str, DavPropValue]],
        events_serializer: Serializer[list[CalEvent], dict[str, DavPropValue]],
        default_calendar_name: str,
    ) -> None:
        """The choices of the DAV server are given by DavResourceResolver, so that the interface does not depend on
        it: ``calendar_serializer`` converts a calendar into the properties of its collection
        (CalCalendarSerializerDavProps), ``events_serializer`` the rows of an event into the properties of its
        resource (CalEventsSerializerDavProps), ``default_calendar_name`` is the name of the default calendar in the
        paths.
        """
        self.user: User = user
        self.module: ModuleCalendar = ModuleCalendar(process_setting, cache=cache)
        self._calendar_user: CalendarUser = CalendarUser(user=user, owner=user)
        self._calendar_serializer: Serializer[CalCalendar, dict[str, DavPropValue]] = calendar_serializer
        self._events_serializer: Serializer[list[CalEvent], dict[str, DavPropValue]] = events_serializer
        self._timezone_serializer: CalCalendarTimezoneSerializerIcal = CalCalendarTimezoneSerializerIcal()
        self._timezone_deserializer: CalCalendarTimezoneDeserializerIcal = CalCalendarTimezoneDeserializerIcal()
        self._free_busy_serializer: CalFreeBusyPeriodsSerializerIcal = CalFreeBusyPeriodsSerializerIcal()
        # Not CalCalendarSerializerIcal, which writes a whole calendar: its header, its METHOD, forbidden in a calendar
        # object (RFC 4791 section 4.1), and the time of writing as DTSTAMP, which would change the content of an
        # object while its entity tag stays the same
        self._ics_serializer: CalObjectSerializerIcal = CalObjectSerializerIcal(
            CalEventsSerializerIcal(CalEventSerializerIcal())
        )
        self._default_calendar_name: str = default_calendar_name
        self._calendars: list[CalCalendar] | None = None
        # Rows of each event found, by name of its calendar in the path and key of the event
        self._events_by_key: dict[tuple[str, str], list[CalEvent]] = {}
        # Instances read for an expand, by name of the calendar and time range: the UIDs read, and the instances by UID
        self._instances: dict[tuple[str, datetime, datetime], tuple[frozenset[str], dict[str, list[CalEvent]]]] = {}

    def get_all_calendars(self) -> dict[str, dict[str, DavPropValue]]:
        """Return the properties of the calendars owned by the user, whatever their source, by name in the path.
        The calendars shared with the user are not listed: a shared default calendar would take the name of the
        default calendar of the user."""
        return {self._calendar_name(calendar): self._properties(calendar) for calendar in self._owned_calendars()}

    def get_calendar(self, name: str) -> dict[str, DavPropValue] | None:
        """Return the properties of a calendar listed by get_all_calendars, from its name in the path, or None. The
        default calendar is also found by its key. The name is case-sensitive."""
        calendar: CalCalendar | None = self._find_calendar(name)
        if calendar is None:
            return None
        return self._properties(calendar)

    def get_all_events(
        self, calendar_name: str, event_keys: list[str] | None = None
    ) -> dict[str, dict[str, DavPropValue]]:
        """
        Return the properties of the events of a calendar, by key of the event. Empty for an unknown calendar.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param event_keys: The keys of the events asked, or None for all the events of the calendar, read at once.
            The rows of the keys are read, then the rows of their UIDs. An unknown key is left out, like the key of a
            detached occurrence whose master exists: the event is named after its master
        :type event_keys: list[str] | None
        :return: The properties of the events, by key
        :rtype: dict[str, dict[str, DavPropValue]]
        """
        calendar: CalCalendar | None = self._find_calendar(calendar_name)
        if calendar is None:
            return {}
        events: dict[str, list[CalEvent]] = (
            InterfaceDavCalendar._group_by_uid(self._listed_rows(calendar=calendar, expand=False))
            if event_keys is None
            else self._events_of_keys(calendar=calendar, event_keys=event_keys)
        )
        for key, rows in events.items():
            self._events_by_key[(calendar_name, key)] = rows
        return {key: self._events_serializer.serialize(rows) for key, rows in events.items()}

    def get_all_events_matching(
        self,
        calendar_name: str,
        calendar_filter: CalendarFilter,
        timezone_ics: str | None,
        event_keys: list[str] | None = None,
    ) -> dict[str, dict[str, DavPropValue]]:
        """
        Return the properties of the events a filter selects in a calendar, by key of the event, as get_all_events
        (RFC 4791 section 9.7). Only the events of the type asked are read, from the start of the time range: only
        the listing knows the end of a series. An event is selected when one of its rows overlaps the time range, a
        series when one of its occurrences does (see _series_with_instances). The dates are compared in UTC, as the
        calendar module stores them: the time zone of the report, which reads the floating dates (RFC 4791 section
        9.8), is checked but not used, the dates of SOGo never being floating.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param calendar_filter: The type of the events and their time range
        :type calendar_filter: CalendarFilter
        :param timezone_ics: The VCALENDAR of the time zone of the report, or None
        :type timezone_ics: str | None
        :param event_keys: The keys of the events to select from, or None for all the events of the calendar
        :type event_keys: list[str] | None
        :raises RequestException: ERROR_DAV_TIMEZONE_INVALID for an invalid time zone
        :return: The properties of the events, by key
        :rtype: dict[str, dict[str, DavPropValue]]
        """
        calendar: CalCalendar | None = self._find_calendar(calendar_name)
        if calendar is None:
            return {}
        if timezone_ics is not None:
            self._check_timezone(timezone_ics)
        component_type: ComponentType | None = InterfaceDavCalendar._COMPONENTS.get(calendar_filter.component)
        uids: list[str] | None = None
        if event_keys is not None:
            uids = self._uids_of_keys(calendar=calendar, event_keys=event_keys, component_type=component_type)
        events: dict[str, list[CalEvent]] = InterfaceDavCalendar._group_by_uid(
            self._matching_rows(
                calendar=calendar,
                component_type=component_type,
                start=calendar_filter.start,
                end=calendar_filter.end,
                uids=uids,
            )
        )
        for key, event_rows in events.items():
            self._events_by_key[(calendar_name, key)] = event_rows
        return {key: self._events_serializer.serialize(event_rows) for key, event_rows in events.items()}

    def get_freebusy_ics(self, calendar_name: str, start: datetime | None, end: datetime | None, objects: bool) -> str:
        """
        Return the VCALENDAR of the busy time of a calendar found in the request over a time range (RFC 4791 section
        7.10): its events as the free/busy of the calendar module counts them, without the working hours.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param start: The start of the time range, None for an open one
        :type start: datetime | None
        :param end: The end of the time range, None for an open one
        :type end: datetime | None
        :param objects: False to target the calendar alone (Depth 0): no busy time
        :type objects: bool
        :raises RequestException: ERROR_CALENDAR_FREEBUSY_DATE_RANGE_TOO_LARGE for a range longer than
            MAX_FREEBUSY_DAYS, open ones included
        :return: The VCALENDAR holding one VFREEBUSY
        :rtype: str
        """
        if start is None or end is None:
            # Longer than the free/busy of the calendar module accepts
            raise RequestException(error=err.ERROR_CALENDAR_FREEBUSY_DATE_RANGE_TOO_LARGE)
        calendar: CalCalendar | None = self._find_calendar(calendar_name)
        if calendar is None:
            raise BugException(f"Calendar {calendar_name} read before being found")
        periods: list[CalFreeBusyPeriod] = []
        if objects:
            periods = self.module.get_freebusy(
                calendar.user_uid, start=start, end=end, prefs=FreeBusyPrefs(), calendar_key=calendar.require_key
            )
        return self._free_busy_serializer.serialize(
            CalFreeBusyResult(periods_by_uid={calendar.user_uid: periods}, start=start, end=end)
        )

    def get_event(self, calendar_name: str, event_key: str) -> dict[str, DavPropValue] | None:
        """Return the properties of an event of a calendar, from the name of the calendar in the path and the key of
        the event, or None (see get_all_events)."""
        return self.get_all_events(calendar_name=calendar_name, event_keys=[event_key]).get(event_key)

    def get_event_ics(self, calendar_name: str, event_key: str) -> str:
        """Return an event found by get_all_events or get_event in the request, as a VCALENDAR holding its
        components, from the rows already read."""
        return self._ics_serializer.serialize(self._events_by_key[(calendar_name, event_key)])

    def get_event_instances_ics(self, calendar_name: str, event_key: str, start: datetime, end: datetime) -> str | None:
        """
        Return an event found in the request as a VCALENDAR holding its instances over a time range, without
        recurrence rule (RFC 4791 section 9.6.5), or None without instance in the range: a VCALENDAR holds at least
        one component (RFC 5545 section 3.6).

        The instances are the ones the listings of the calendar module expand, every date in UTC, that overlap the
        range as RFC 4791 section 9.9 defines it (see _overlaps). They are read with the ones of all the events found
        in the calendar, on the first event asked.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param event_key: The key of the event
        :type event_key: str
        :param start: The start of the time range
        :type start: datetime
        :param end: The end of the time range
        :type end: datetime
        :raises RequestException: ERROR_CALENDAR_DATE_RANGE_TOO_LARGE for a range longer than the one of a listing
        :return: The VCALENDAR of the instances, or None
        :rtype: str | None
        """
        if end - start > timedelta(days=MAX_EVENT_FETCH_DAYS):
            raise RequestException(error=err.ERROR_CALENDAR_DATE_RANGE_TOO_LARGE)
        first_row: CalEvent = self._events_by_key[(calendar_name, event_key)][0]
        uid: str = first_row.require_uid
        read: tuple[frozenset[str], dict[str, list[CalEvent]]] | None = self._instances.get((calendar_name, start, end))
        if read is None or uid not in read[0]:
            read = self._instances_of_request(calendar_name=calendar_name, start=start, end=end)
            self._instances[(calendar_name, start, end)] = read
        instances: list[CalEvent] = read[1].get(uid, [])
        if not instances:
            return None
        # The first row of the event is the master, or an occurrence of an unknown series
        series_all_day: bool | None = bool(first_row.all_day) if first_row.recurrence_id is None else None
        serializer: CalObjectInstancesSerializerIcal = CalObjectInstancesSerializerIcal(
            CalObjectSerializerIcal(CalEventsSerializerIcal(CalEventSerializerIcal(), series_all_day=series_all_day))
        )
        return serializer.serialize(instances)

    def _owned_calendars(self) -> list[CalCalendar]:
        """Return the calendars owned by the user, read once."""
        if self._calendars is None:
            self._calendars = self.module.get_all_owned_calendars(self.user)
        return self._calendars

    def _find_calendar(self, name: str) -> CalCalendar | None:
        """Return the owned calendar named in a path: by its name, or the default calendar by its key."""
        for calendar in self._owned_calendars():
            if name in (self._calendar_name(calendar), calendar.key):
                return calendar
        return None

    def _calendar_name(self, calendar: CalCalendar) -> str:
        """Return the name of a calendar in its path: the default name for the default calendar, its key otherwise."""
        if calendar.is_default:
            return self._default_calendar_name
        return calendar.require_key

    def _properties(self, calendar: CalCalendar) -> dict[str, DavPropValue]:
        """Return the properties of the collection of a calendar, with its time zone written in iCalendar by the
        calendar module."""
        properties: dict[str, DavPropValue] = self._calendar_serializer.serialize(calendar)
        properties[CALDAV_CALENDAR_TIMEZONE] = self._timezone_serializer.serialize(calendar)
        return properties

    def _events_of_keys(self, calendar: CalCalendar, event_keys: list[str]) -> dict[str, list[CalEvent]]:
        """Return the events of a calendar named by their keys: the rows of the keys are read, then the rows of their
        UIDs, by batches of keys."""
        events: dict[str, list[CalEvent]] = {}
        for batch in batched(event_keys, InterfaceDavCalendar._VALUES_PER_READ):
            uids: list[str] = sorted(
                {row.require_uid for row in self._listed_rows(calendar=calendar, expand=False, event_keys=list(batch))}
            )
            if not uids:
                continue
            groups: dict[str, list[CalEvent]] = InterfaceDavCalendar._group_by_uid(
                self._listed_rows(calendar=calendar, expand=False, uids=uids)
            )
            events.update({key: groups[key] for key in batch if key in groups})
        return events

    def _matching_rows(
        self,
        calendar: CalCalendar,
        component_type: ComponentType | None,
        start: datetime | None,
        end: datetime | None,
        uids: list[str] | None,
    ) -> list[CalEvent]:
        """Return the rows of the events a filter selects (see get_all_events_matching), of the UIDs only or of all."""
        rows: dict[str, list[CalEvent]] = {}
        for row in self._rows_of_uids(calendar=calendar, uids=uids, component_type=component_type, start=start):
            rows.setdefault(row.require_uid, []).append(row)
        matching: set[str]
        series: set[str]
        matching, series = InterfaceDavCalendar._select(rows=rows, start=start, end=end)
        if series:
            # The bounds of a range left open: no row of a series starts before the first start, and the latest
            # series has its first occurrence at its own start, unless removed
            starts: list[datetime] = [row.require_date_start for uid in series for row in rows[uid]]
            matching |= self._series_with_instances(
                calendar=calendar,
                uids=series,
                start=start,
                end=end,
                component_type=component_type,
                starts=(min(starts), max(starts)),
            )
        if start is None:
            return [row for uid in matching for row in rows[uid]]
        # The rows ending before the range were not read, even for a single event: one made non-recurring keeps the
        # detached occurrences of its series. Its entity tag and its content are the ones of PROPFIND and GET
        return self._rows_of_uids(calendar=calendar, uids=sorted(matching), component_type=component_type)

    @staticmethod
    def _select(
        rows: dict[str, list[CalEvent]], start: datetime | None, end: datetime | None
    ) -> tuple[set[str], set[str]]:
        """Return the UIDs of the rows overlapping a time range, then the ones of the other series starting before its
        end, whose occurrences may overlap it."""
        matching: set[str] = set()
        series: set[str] = set()
        for uid, uid_rows in rows.items():
            for row in uid_rows:
                if row.recurrence_rule is None and InterfaceDavCalendar._overlaps(instance=row, start=start, end=end):
                    matching.add(uid)
                elif row.recurrence_rule is not None and (end is None or row.require_date_start < end):
                    series.add(uid)
        return matching, series - matching

    def _instances_of_request(
        self, calendar_name: str, start: datetime, end: datetime
    ) -> tuple[frozenset[str], dict[str, list[CalEvent]]]:
        """Return the UIDs of the events found in a calendar in the request, and their instances over a time range."""
        uids: frozenset[str] = frozenset(
            rows[0].require_uid for (name, _), rows in self._events_by_key.items() if name == calendar_name
        )
        calendar: CalCalendar | None = self._find_calendar(calendar_name)
        if calendar is None:
            raise BugException(f"Calendar {calendar_name} read before being found")
        instances: dict[str, list[CalEvent]] = self._read_instances(
            calendar=calendar, uids=sorted(uids), start=start, end=end
        )
        return uids, instances

    def _uids_of_keys(
        self, calendar: CalCalendar, event_keys: list[str], component_type: ComponentType | None
    ) -> list[str]:
        """Return the UIDs of the events of a calendar named by their keys, read by batches of keys."""
        uids: set[str] = set()
        for batch in batched(event_keys, InterfaceDavCalendar._VALUES_PER_READ):
            rows: list[CalEvent] = self._listed_rows(
                calendar=calendar, expand=False, event_keys=list(batch), component_type=component_type
            )
            uids.update(row.require_uid for row in rows)
        return sorted(uids)

    def _rows_of_uids(
        self,
        calendar: CalCalendar,
        uids: list[str] | None,
        component_type: ComponentType | None,
        start: datetime | None = None,
    ) -> list[CalEvent]:
        """Return the rows of a calendar as stored, still running at start, of the UIDs only by batches, or of all."""
        if uids is None:
            return self._listed_rows(calendar=calendar, expand=False, start=start, component_type=component_type)
        rows: list[CalEvent] = []
        for batch in batched(uids, InterfaceDavCalendar._VALUES_PER_READ):
            rows += self._listed_rows(
                calendar=calendar, expand=False, start=start, uids=list(batch), component_type=component_type
            )
        return rows

    def _series_with_instances(
        self,
        calendar: CalCalendar,
        uids: set[str],
        start: datetime | None,
        end: datetime | None,
        component_type: ComponentType | None,
        starts: tuple[datetime, datetime],
    ) -> set[str]:
        """Return the series having an instance in the time range, all of them without time range. Their instances are
        read by slices of the range of a listing, _MAX_SLICES at most, from the start of the range, or from the first
        start of the series when it is later or the range open: no instance starts before it. The series not found in
        them, sparse ones or whose occurrences are removed, are then read over the rest of the range at once. An open
        end stops where the calendar module stops expanding the series starting last."""
        if start is None and end is None:
            return uids
        read_start: datetime = starts[0] if start is None else max(start, starts[0])
        if end is None:
            last: datetime = max(read_start, starts[1])
            end = last + min(InterfaceDavCalendar._EXPANSION_LENGTH, InterfaceDavCalendar._LAST_DAY - last)
        slice_length: timedelta = timedelta(days=MAX_EVENT_FETCH_DAYS)
        found: set[str] = set()
        for _ in range(InterfaceDavCalendar._MAX_SLICES):
            if read_start >= end or found == uids:
                return found
            slice_end: datetime = end if end - read_start <= slice_length else read_start + slice_length
            found.update(
                self._read_instances(
                    calendar=calendar,
                    uids=sorted(uids - found),
                    start=read_start,
                    end=slice_end,
                    component_type=component_type,
                )
            )
            read_start = slice_end
        if read_start < end:
            found.update(
                self._read_instances(
                    calendar=calendar,
                    uids=sorted(uids - found),
                    start=read_start,
                    end=end,
                    component_type=component_type,
                )
            )
        return found

    def _read_instances(
        self,
        calendar: CalCalendar,
        uids: list[str],
        start: datetime,
        end: datetime,
        component_type: ComponentType | None = None,
    ) -> dict[str, list[CalEvent]]:
        """Return the instances of events overlapping a time range, by UID, read by batches of UIDs."""
        instances: dict[str, list[CalEvent]] = {}
        for batch in batched(uids, InterfaceDavCalendar._VALUES_PER_READ):
            rows: list[CalEvent] = self._listed_rows(
                calendar=calendar,
                expand=True,
                start=start,
                end=end,
                uids=list(batch),
                component_type=component_type,
            )
            for instance in rows:
                if InterfaceDavCalendar._overlaps(instance=instance, start=start, end=end):
                    instances.setdefault(instance.require_uid, []).append(instance)
        return instances

    def _check_timezone(self, timezone_ics: str) -> None:
        """Check the time zone of a report: one VCALENDAR holding one VTIMEZONE (RFC 4791 section 9.8).

        :raises RequestException: ERROR_DAV_TIMEZONE_INVALID for an invalid time zone
        """
        try:
            self._timezone_deserializer.deserialize(timezone_ics)
        except RequestException as ex:
            logger_dav.warning("Time zone of a report refused (%s): %.200r", ex.error.c, timezone_ics)
            raise RequestException(error=err.ERROR_DAV_TIMEZONE_INVALID) from ex

    @staticmethod
    def _overlaps(instance: CalEvent, start: datetime | None, end: datetime | None) -> bool:
        """Return whether an instance overlaps [start, end[ as RFC 4791 section 9.9 defines it, the end of the range
        excluded, a bound None being open. The listings of the calendar module keep both bounds, and every occurrence
        of a task without due date since the first one: such a task overlaps the range only when it starts in it."""
        date_start: datetime = instance.require_date_start
        date_end: datetime | None = instance.date_end
        if instance.component_type == ComponentType.TASK and date_end is not None:
            return (start is None or start < date_end or start <= date_start) and (
                end is None or end > date_start or end >= date_end
            )
        if date_end is None or date_end <= date_start:
            return (start is None or start <= date_start) and (end is None or date_start < end)
        return (start is None or start < date_end) and (end is None or end > date_start)

    def _listed_rows(
        self,
        calendar: CalCalendar,
        expand: bool,
        start: datetime | None = None,
        end: datetime | None = None,
        event_keys: list[str] | None = None,
        uids: list[str] | None = None,
        component_type: ComponentType | None = None,
    ) -> list[CalEvent]:
        """Return the events then the tasks of a calendar listed by the calendar module, as stored or expanded over
        [start, end], of the given type, keys or UIDs only."""
        rows: list[CalEvent] = []
        for listing, listed_type in (
            (self.module.get_all_events, ComponentType.EVENT),
            (self.module.get_all_tasks, ComponentType.TASK),
        ):
            if component_type in (None, listed_type):
                rows += listing(
                    self._calendar_user,
                    start=start,
                    end=end,
                    search=None,
                    calendar_key=calendar.require_key,
                    expand=expand,
                    event_keys=event_keys,
                    uids=uids,
                )
        return rows

    @staticmethod
    def _group_by_uid(rows: list[CalEvent]) -> dict[str, list[CalEvent]]:
        """Group rows by UID, the master first then the detached occurrences by recurrence id, each event under the
        key of its first row: the master, or the first occurrence of an invitation to occurrences only."""
        groups: dict[str, list[CalEvent]] = {}
        for row in rows:
            groups.setdefault(row.require_uid, []).append(row)
        events: dict[str, list[CalEvent]] = {}
        for group in groups.values():
            # The master has no recurrence id: it sorts before its occurrences, whose ISO dates in UTC sort by time
            group.sort(key=lambda row: row.recurrence_id.isoformat() if row.recurrence_id else "")
            events[group[0].require_key] = group
        return events
