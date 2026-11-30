"""Calendar interface of the DAV server.

Like ``InterfaceAgentCalendar``: no Flask context, no HTTP response formatting. The ``RequestException`` of the
module goes up to the DAV dispatcher, which answers its HTTP status.
"""

from __future__ import annotations

from itertools import batched
from typing import TYPE_CHECKING

from app.manager.dav.protocol.DavProtocolConst import CALDAV_CALENDAR_TIMEZONE
from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.serializer.CalCalendarTimezoneSerializerIcal import CalCalendarTimezoneSerializerIcal
from app.module.calendar.serializer.CalEventSerializerIcal import CalEventSerializerIcal
from app.module.calendar.serializer.CalEventsSerializerIcal import CalEventsSerializerIcal
from app.module.calendar.serializer.CalObjectInstancesSerializerIcal import CalObjectInstancesSerializerIcal
from app.module.calendar.serializer.CalObjectSerializerIcal import CalObjectSerializerIcal

if TYPE_CHECKING:
    from datetime import datetime

    from app.auth.User import User
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.manager.cache.ClientRedis import ClientRedis
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue
    from app.module.calendar.model.CalCalendar import CalCalendar
    from app.module.calendar.model.CalEvent import CalEvent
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

    def get_all_events(self, calendar_name: str, keys: list[str] | None = None) -> dict[str, dict[str, DavPropValue]]:
        """
        Return the properties of the events of a calendar, by key of the event. Empty for an unknown calendar.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param keys: The keys of the events asked, or None for all the events of the calendar, read at once. The
            rows of the keys are read, then the rows of their UIDs. An unknown key is left out, like the key of a
            detached occurrence whose master exists: the event is named after its master
        :type keys: list[str] | None
        :return: The properties of the events, by key
        :rtype: dict[str, dict[str, DavPropValue]]
        """
        calendar: CalCalendar | None = self._find_calendar(calendar_name)
        if calendar is None:
            return {}
        events: dict[str, list[CalEvent]] = (
            InterfaceDavCalendar._group_by_uid(self._listed_rows(calendar=calendar, expand=False))
            if keys is None
            else self._events_of_keys(calendar=calendar, keys=keys)
        )
        for key, rows in events.items():
            self._events_by_key[(calendar_name, key)] = rows
        return {key: self._events_serializer.serialize(rows) for key, rows in events.items()}

    def get_event(self, calendar_name: str, key: str) -> dict[str, DavPropValue] | None:
        """Return the properties of an event of a calendar, from the name of the calendar in the path and the key of
        the event, or None (see get_all_events)."""
        return self.get_all_events(calendar_name=calendar_name, keys=[key]).get(key)

    def get_event_ics(self, calendar_name: str, key: str) -> str:
        """Return an event found by get_all_events or get_event in the request, as a VCALENDAR holding its
        components, from the rows already read."""
        return self._ics_serializer.serialize(self._events_by_key[(calendar_name, key)])

    def get_event_instances_ics(self, calendar_name: str, key: str, start: datetime, end: datetime) -> str | None:
        """
        Return an event found in the request as a VCALENDAR holding its instances over a time range, without
        recurrence rule (RFC 4791 section 9.6.5), or None without instance in the range: a VCALENDAR holds at least
        one component (RFC 5545 section 3.6).

        The instances are the ones the listings of the calendar module expand, every date in UTC, that overlap the
        range as RFC 4791 section 9.9 defines it (see _overlaps). They are read with the ones of all the events found
        in the calendar, on the first event asked.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param key: The key of the event
        :type key: str
        :param start: The start of the time range
        :type start: datetime
        :param end: The end of the time range
        :type end: datetime
        :raises RequestException: ERROR_CALENDAR_DATE_RANGE_TOO_LARGE for a range longer than the one of a listing
        :return: The VCALENDAR of the instances, or None
        :rtype: str | None
        """
        first_row: CalEvent = self._events_by_key[(calendar_name, key)][0]
        uid: str = first_row.require_uid
        read: tuple[frozenset[str], dict[str, list[CalEvent]]] | None = self._instances.get((calendar_name, start, end))
        if read is None or uid not in read[0]:
            read = self._read_instances(calendar_name=calendar_name, start=start, end=end)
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

    def _events_of_keys(self, calendar: CalCalendar, keys: list[str]) -> dict[str, list[CalEvent]]:
        """Return the events of a calendar named by their keys: the rows of the keys are read, then the rows of their
        UIDs, by batches of keys."""
        events: dict[str, list[CalEvent]] = {}
        for batch in batched(keys, InterfaceDavCalendar._VALUES_PER_READ):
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

    def _read_instances(
        self, calendar_name: str, start: datetime, end: datetime
    ) -> tuple[frozenset[str], dict[str, list[CalEvent]]]:
        """Return the UIDs of the events found in a calendar and their instances over [start, end], by UID, read by
        batches of UIDs."""
        calendar: CalCalendar | None = self._find_calendar(calendar_name)
        uids: frozenset[str] = frozenset(
            rows[0].require_uid for (name, _), rows in self._events_by_key.items() if name == calendar_name
        )
        instances: dict[str, list[CalEvent]] = {}
        if calendar is None:
            return uids, instances
        for batch in batched(sorted(uids), InterfaceDavCalendar._VALUES_PER_READ):
            rows: list[CalEvent] = self._listed_rows(
                calendar=calendar, expand=True, start=start, end=end, uids=list(batch)
            )
            for instance in rows:
                if InterfaceDavCalendar._overlaps(instance=instance, start=start, end=end):
                    instances.setdefault(instance.require_uid, []).append(instance)
        return uids, instances

    @staticmethod
    def _overlaps(instance: CalEvent, start: datetime, end: datetime) -> bool:
        """Return whether an instance overlaps [start, end[ as RFC 4791 section 9.9 defines it, the end of the range
        excluded. The listings of the calendar module keep both bounds, and every occurrence of a task without due
        date since the first one: such a task overlaps the range only when it starts in it."""
        date_start: datetime = instance.require_date_start
        date_end: datetime | None = instance.date_end
        if instance.component_type == ComponentType.TASK:
            if date_end is None:
                return start <= date_start < end
            return (start < date_end or start <= date_start) and (end > date_start or end >= date_end)
        if date_end is None or date_end <= date_start:
            return start <= date_start < end
        return start < date_end and end > date_start

    def _listed_rows(
        self,
        calendar: CalCalendar,
        expand: bool,
        start: datetime | None = None,
        end: datetime | None = None,
        event_keys: list[str] | None = None,
        uids: list[str] | None = None,
    ) -> list[CalEvent]:
        """Return the events then the tasks of a calendar listed by the calendar module, as stored or expanded over
        [start, end], of the given keys or UIDs only."""
        calendar_key: str = calendar.require_key
        events: list[CalEvent] = self.module.get_all_events(
            self._calendar_user,
            start=start,
            end=end,
            search=None,
            key=calendar_key,
            expand=expand,
            event_keys=event_keys,
            uids=uids,
        )
        tasks: list[CalEvent] = self.module.get_all_tasks(
            self._calendar_user,
            start=start,
            end=end,
            search=None,
            key=calendar_key,
            expand=expand,
            event_keys=event_keys,
            uids=uids,
        )
        return events + tasks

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
