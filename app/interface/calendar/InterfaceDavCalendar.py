"""Calendar interface of the DAV server.

Like ``InterfaceAgentCalendar``: no Flask context, no HTTP response formatting. The ``RequestException`` of the
module goes up to the DAV dispatcher, which answers its HTTP status.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from itertools import batched
from typing import TYPE_CHECKING

from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_CALENDAR_MEDIA_TYPE,
    CALDAV_CALENDAR_TIMEZONE,
    ICAL_CHARSETS,
    ICAL_DEFAULT_CHARSET,
)
from app.module.calendar.CalendarConst import (
    MAX_EVENT_FETCH_DAYS,
    MAX_EVENT_ICS_BYTES,
    MAX_EVENT_ICS_OCCURRENCES,
    MAX_RRULE_EXPANSION_YEARS,
)
from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.module.calendar.freebusy.FreeBusyEngine import FreeBusyPrefs
from app.module.calendar.model.CalFreeBusyResult import CalFreeBusyResult
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.serializer.CalCalendarTimezoneDeserializerIcal import CalCalendarTimezoneDeserializerIcal
from app.module.calendar.serializer.CalCalendarTimezoneSerializerIcal import CalCalendarTimezoneSerializerIcal
from app.module.calendar.serializer.CalEventDeserializerIcal import CalEventDeserializerIcal
from app.module.calendar.serializer.CalEventSerializerIcal import CalEventSerializerIcal
from app.module.calendar.serializer.CalEventsDeserializerIcal import CalEventsDeserializerIcal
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
    from app.module.calendar.model.CalAttendee import CalAttendee
    from app.module.calendar.model.CalCalendar import CalCalendar
    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.model.CalFreeBusyPeriod import CalFreeBusyPeriod
    from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
    from app.utils.serializer.Serializer import Serializer


class InterfaceDavCalendar:  # pylint: disable=too-many-instance-attributes
    """Calendars of the user of a DAV request and their events, as the properties of their resources.

    An event here is a calendar object (RFC 4791 section 4.1): the rows of one UID as the calendar module stores them,
    a recurring master with its detached occurrences, a single event or a task. Its name in the path is the name of
    its object, shared by its rows (CalEvent.object_name): the one its client gave it when creating it (RFC 4791
    section 5.3.2), or its UID followed by ".ics". The interface lives for one request: what it reads is kept until
    the end of the request.
    """

    # Names of events given to one listing of the calendar module: a report naming many events never builds one huge
    # query
    _VALUES_PER_READ: int = 200
    # Types of a filter
    _COMPONENTS: dict[str | None, ComponentType] = {"VEVENT": ComponentType.EVENT, "VTODO": ComponentType.TASK}
    # Slices of the range of a listing read at most to find the occurrences of the series in a time range
    _MAX_SLICES: int = 10
    # A range left open ends where the calendar module stops expanding a series, at the end of the calendar at most
    _EXPANSION_LENGTH: timedelta = timedelta(days=365 * MAX_RRULE_EXPANSION_YEARS)
    _LAST_DAY: datetime = datetime(9999, 12, 31, tzinfo=timezone.utc)
    # Errors of the calendar module refusing the content of an event: an end before the start, a duration or a text
    # over its limit
    _CONTENT_REFUSED: frozenset[err.E] = frozenset(
        {
            err.ERROR_CALENDAR_END_BEFORE_START,
            err.ERROR_CALENDAR_EVENT_DURATION_TOO_LONG,
            err.ERROR_CALENDAR_JSON_PARSE_FAILED,
        }
    )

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
        # Rows of each event found, by name of its calendar and name of the event in the path
        self._events_by_name: dict[tuple[str, str], list[CalEvent]] = {}
        # Instances read for an expand, by name of the calendar and time range: the names of the events read, and the
        # instances by name of their event
        self._instances: dict[tuple[str, datetime, datetime], tuple[frozenset[str], dict[str, list[CalEvent]]]] = {}

    def get_all_calendars(self) -> dict[str, dict[str, DavPropValue]]:
        """Return the properties of the calendars owned by the user, whatever their source, by name in the path.
        The calendars shared with the user are not listed: a shared default calendar would take the name of the
        default calendar of the user."""
        return {self._calendar_name(calendar): self._properties(calendar) for calendar in self._owned_calendars()}

    def get_calendar(self, name: str) -> dict[str, DavPropValue]:
        """Return the properties of a calendar listed by get_all_calendars, from its name in the path (see
        _find_calendar)."""
        return self._properties(self._find_calendar(name))

    def get_all_events(
        self, calendar_name: str, object_names: list[str] | None = None
    ) -> dict[str, dict[str, DavPropValue]]:
        """
        Return the properties of the events of a calendar, by name of the event in the path.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param object_names: The names of the events asked, or None for all the events of the calendar, read at once.
            An unknown name is left out
        :type object_names: list[str] | None
        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown calendar
        :return: The properties of the events, by name
        :rtype: dict[str, dict[str, DavPropValue]]
        """
        events: dict[str, list[CalEvent]] = InterfaceDavCalendar._group_by_object(
            self._listed_rows(
                calendar=self._find_calendar(calendar_name),
                expand=False,
                object_names=None if object_names is None else sorted(set(object_names)),
            )
        )
        for object_name, rows in events.items():
            self._events_by_name[(calendar_name, object_name)] = rows
        return {object_name: self._events_serializer.serialize(rows) for object_name, rows in events.items()}

    def get_all_events_matching(
        self,
        calendar_name: str,
        calendar_filter: CalendarFilter,
        timezone_ics: str | None,
        object_names: list[str] | None = None,
    ) -> dict[str, dict[str, DavPropValue]]:
        """
        Return the properties of the events a filter selects in a calendar, by name of the event, as get_all_events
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
        :param object_names: The names of the events to select from, or None for all the events of the calendar
        :type object_names: list[str] | None
        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown calendar, ERROR_DAV_TIMEZONE_INVALID for
            a time zone that is not one VCALENDAR holding one VTIMEZONE
        :return: The properties of the events, by name
        :rtype: dict[str, dict[str, DavPropValue]]
        """
        calendar: CalCalendar = self._find_calendar(calendar_name)
        if timezone_ics is not None:
            try:
                self._timezone_deserializer.deserialize(timezone_ics)
            except RequestException as ex:
                logger_dav.warning("Time zone of a report refused (%s): %.200r", ex.error.c, timezone_ics)
                raise RequestException(error=err.ERROR_DAV_TIMEZONE_INVALID) from ex
        component_type: ComponentType | None = InterfaceDavCalendar._COMPONENTS.get(calendar_filter.component)
        names: list[str] | None = None if object_names is None else sorted(set(object_names))
        events: dict[str, list[CalEvent]] = InterfaceDavCalendar._group_by_object(
            self._matching_rows(
                calendar=calendar,
                component_type=component_type,
                start=calendar_filter.start,
                end=calendar_filter.end,
                object_names=names,
            )
        )
        for object_name, event_rows in events.items():
            self._events_by_name[(calendar_name, object_name)] = event_rows
        return {
            object_name: self._events_serializer.serialize(event_rows) for object_name, event_rows in events.items()
        }

    def get_freebusy_ics(self, calendar_name: str, start: datetime | None, end: datetime | None, objects: bool) -> str:
        """
        Return the VCALENDAR of the busy time of a calendar over a time range (RFC 4791 section 7.10): its events as
        the free/busy of the calendar module counts them, without the working hours.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param start: The start of the time range, None for an open one
        :type start: datetime | None
        :param end: The end of the time range, None for an open one
        :type end: datetime | None
        :param objects: False to target the calendar alone (Depth 0): no busy time
        :type objects: bool
        :raises RequestException: ERROR_CALENDAR_FREEBUSY_DATE_RANGE_TOO_LARGE for a range longer than
            MAX_FREEBUSY_DAYS, open ones included, ERROR_DAV_RESOURCE_NOT_FOUND for an unknown calendar
        :return: The VCALENDAR holding one VFREEBUSY
        :rtype: str
        """
        if start is None or end is None:
            # Longer than the free/busy of the calendar module accepts
            raise RequestException(error=err.ERROR_CALENDAR_FREEBUSY_DATE_RANGE_TOO_LARGE)
        calendar: CalCalendar = self._find_calendar(calendar_name)
        periods: list[CalFreeBusyPeriod] = []
        if objects:
            periods = self.module.get_freebusy(
                calendar.user_uid, start=start, end=end, prefs=FreeBusyPrefs(), calendar_key=calendar.require_key
            )
        return self._free_busy_serializer.serialize(
            CalFreeBusyResult(periods_by_uid={calendar.user_uid: periods}, start=start, end=end)
        )

    def get_event(self, calendar_name: str, object_name: str) -> dict[str, DavPropValue] | None:
        """Return the properties of an event of a calendar, from the names of the calendar and of the event in the
        path, or None for an unknown event (see get_all_events)."""
        return self.get_all_events(calendar_name=calendar_name, object_names=[object_name]).get(object_name)

    def get_event_ics(self, calendar_name: str, object_name: str) -> str:
        """Return an event found by get_all_events or get_event in the request, as a VCALENDAR holding its
        components, from the rows already read."""
        return self._ics_serializer.serialize(self._found_rows(calendar_name=calendar_name, object_name=object_name))

    def get_event_instances_ics(
        self, calendar_name: str, object_name: str, start: datetime, end: datetime
    ) -> str | None:
        """
        Return an event found in the request as a VCALENDAR holding its instances over a time range, without
        recurrence rule (RFC 4791 section 9.6.5), or None without instance in the range: a VCALENDAR holds at least
        one component (RFC 5545 section 3.6).

        The instances are the ones the listings of the calendar module expand, every date in UTC, that overlap the
        range as RFC 4791 section 9.9 defines it (see _overlaps). They are read with the ones of all the events found
        in the calendar, on the first event asked.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param object_name: The name of the event in the path
        :type object_name: str
        :param start: The start of the time range
        :type start: datetime
        :param end: The end of the time range
        :type end: datetime
        :raises RequestException: ERROR_CALENDAR_DATE_RANGE_TOO_LARGE for a range longer than the one of a listing
        :raises BugException: for an event not found in the request
        :return: The VCALENDAR of the instances, or None
        :rtype: str | None
        """
        if end - start > timedelta(days=MAX_EVENT_FETCH_DAYS):
            raise RequestException(error=err.ERROR_CALENDAR_DATE_RANGE_TOO_LARGE)
        first_row: CalEvent = self._found_rows(calendar_name=calendar_name, object_name=object_name)[0]
        read: tuple[frozenset[str], dict[str, list[CalEvent]]] | None = self._instances.get((calendar_name, start, end))
        if read is None or object_name not in read[0]:
            names: frozenset[str] = frozenset(
                found_name for name, found_name in self._events_by_name if name == calendar_name
            )
            read = (
                names,
                self._read_instances(
                    calendar=self._find_calendar(calendar_name), object_names=sorted(names), start=start, end=end
                ),
            )
            self._instances[(calendar_name, start, end)] = read
        instances: list[CalEvent] = read[1].get(object_name, [])
        if not instances:
            return None
        # The first row of the event is the master, or an occurrence of an unknown series
        series_all_day: bool | None = bool(first_row.all_day) if first_row.recurrence_id is None else None
        serializer: CalObjectInstancesSerializerIcal = CalObjectInstancesSerializerIcal(
            CalObjectSerializerIcal(CalEventsSerializerIcal(CalEventSerializerIcal(), series_all_day=series_all_day))
        )
        return serializer.serialize(instances)

    def create_event(
        self, calendar_name: str, object_name: str, body: bytes, media_type: str, charset: str | None
    ) -> None:
        """
        Create an event or a task in a calendar from the VCALENDAR of a client (see _read_object), then the modified
        occurrences of a series, as "this occurrence" of the REST API. Its floating dates are read in the time zone of
        the calendar. No iMIP message is sent, as by delete_event.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param object_name: The name the client gives the event in the path
        :type object_name: str
        :param body: The body of the request, the VCALENDAR of the event
        :type body: bytes
        :param media_type: The type of the body, in lowercase without its parameters
        :type media_type: str
        :param charset: The charset of the body, or None
        :type charset: str | None
        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown calendar, the errors of _read_object,
            ERROR_DAV_CALENDAR_DATA_INVALID for a content the calendar module refuses (an end before the start, a
            duration or a text over its limit), or the other errors of the calendar module, as
            ERROR_CALENDAR_EVENT_DUPLICATE for the UID of another event of the calendar
        """
        calendar: CalCalendar = self._find_calendar(calendar_name)
        components: list[CalEvent] = InterfaceDavCalendar._read_object(
            body=body, media_type=media_type, charset=charset, default_timezone=calendar.timezone
        )
        event: CalEvent = components[0]
        event.object_name = object_name
        organizer: CalOrganizer = CalOrganizer(email=self._calendar_user.owner.mail)
        # The calendar module refuses the occurrences of an invitation, once its series would be written
        if len(components) > 1 and event.organizer is not None and not self._calendar_user.organizes(event):
            raise RequestException(error=err.ERROR_DAV_OCCURRENCES_NOT_SUPPORTED)
        try:
            # The occurrences are checked before the series is written
            for occurrence in components[1:]:
                occurrence.validate()
            if event.component_type == ComponentType.TASK:
                self.module.create_task(self._calendar_user, calendar.require_key, event)
            else:
                created: CalEvent = self.module.create_event(
                    calendar_user=self._calendar_user,
                    calendar_key=calendar.require_key,
                    event=event,
                    organizer=organizer,
                )
                for occurrence in components[1:]:
                    self._add_occurrence(series=created, received=occurrence, organizer=organizer)
        except RequestException as ex:
            # A failed precondition is refused with 403 or 409, not with the 400 or 422 of the module (RFC 4791
            # section 1.3)
            if ex.error not in InterfaceDavCalendar._CONTENT_REFUSED:
                raise
            raise RequestException(error=err.ERROR_DAV_CALENDAR_DATA_INVALID) from ex

    def update_event(
        self, calendar_name: str, object_name: str, body: bytes, media_type: str, charset: str | None
    ) -> None:
        """
        Replace an event or a task found in the request (see get_event) by the VCALENDAR of a client (see _read_object),
        a series with its modified occurrences (see _update_series). Its floating dates are read in the time zone of
        the event replaced. What the client does not know is kept: the conference of the event, and its organizer when
        the client gives none. No iMIP message is sent, as by delete_event.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param object_name: The name of the event in the path
        :type object_name: str
        :param body: The body of the request, the VCALENDAR of the event
        :type body: bytes
        :param media_type: The type of the body, in lowercase without its parameters
        :type media_type: str
        :param charset: The charset of the body, or None
        :type charset: str | None
        :raises RequestException: ERROR_DAV_OCCURRENCES_NOT_SUPPORTED for an invitation to some occurrences only, or
            with modified occurrences, the errors of _read_object and of _update_series,
            ERROR_DAV_CALENDAR_OBJECT_INVALID for a task replacing an event or the reverse,
            ERROR_CALENDAR_EVENT_DUPLICATE for another UID, ERROR_DAV_CALENDAR_DATA_INVALID for a content the
            calendar module refuses (see create_event), the errors of _update_invitation for an invitation, or the
            other errors of the calendar module
        :raises BugException: for an event not found in the request
        """
        rows: list[CalEvent] = self._found_rows(calendar_name=calendar_name, object_name=object_name)
        stored: CalEvent = rows[0]
        # Without series, the rows of an invitation to some occurrences only are each a copy of an attendee
        if stored.recurrence_id is not None or (len(rows) > 1 and self._is_invitation(stored)):
            raise RequestException(error=err.ERROR_DAV_OCCURRENCES_NOT_SUPPORTED)
        components: list[CalEvent] = InterfaceDavCalendar._read_object(
            body=body, media_type=media_type, charset=charset, default_timezone=stored.timezone
        )
        received: CalEvent = components[0]
        if received.component_type != stored.component_type:
            raise RequestException(error=err.ERROR_DAV_CALENDAR_OBJECT_INVALID)
        if received.uid != stored.uid:
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_DUPLICATE)
        try:
            if self._is_invitation(stored):
                if len(components) > 1:
                    raise RequestException(error=err.ERROR_DAV_OCCURRENCES_NOT_SUPPORTED)
                self._update_invitation(stored=stored, received=received)
            elif stored.component_type == ComponentType.TASK:
                self.module.update_task(self._calendar_user, stored.require_key, self._replacing(stored, received))
            else:
                self._update_series(rows=rows, components=components)
        except RequestException as ex:
            # As by create_event
            if ex.error not in InterfaceDavCalendar._CONTENT_REFUSED:
                raise
            raise RequestException(error=err.ERROR_DAV_CALENDAR_DATA_INVALID) from ex
        del self._events_by_name[(calendar_name, object_name)]

    def _update_series(self, rows: list[CalEvent], components: list[CalEvent]) -> None:
        """
        Replace an event, or a series and its detached occurrences, by the components of a client, through the calendar
        module as the REST API does: the occurrences the client removed while adding their EXDATE are deleted, the
        series is replaced, then each occurrence the client modified is written, a new one as "this occurrence". An
        occurrence received as served is not written again: neither a new revision nor its answers reset.

        :param rows: The rows of the event, the series first
        :type rows: list[CalEvent]
        :param components: The components received, the series first (see _read_object)
        :type components: list[CalEvent]
        :raises RequestException: ERROR_DAV_OCCURRENCES_NOT_SUPPORTED for an occurrence removed without its EXDATE,
            which the calendar module cannot give back to the series, or for a series with detached occurrences whose
            start moves, which the calendar module would move under other RECURRENCE-ID; the error of a component
            refused by CalEvent.validate, before anything is written; or the errors of the calendar module
        """
        series: CalEvent = rows[0]
        received: CalEvent = components[0]
        stored_occurrences: dict[datetime, CalEvent] = {row.require_recurrence_id: row for row in rows[1:]}
        received_occurrences: dict[datetime, CalEvent] = {
            component.require_recurrence_id: component for component in components[1:]
        }
        removed: list[CalEvent] = [row for slot, row in stored_occurrences.items() if slot not in received_occurrences]
        if any(row.require_recurrence_id not in received.recurrence_exceptions for row in removed):
            raise RequestException(error=err.ERROR_DAV_OCCURRENCES_NOT_SUPPORTED)
        if stored_occurrences and received.date_start != series.date_start:
            raise RequestException(error=err.ERROR_DAV_OCCURRENCES_NOT_SUPPORTED)
        for component in components:
            component.validate()
        organizer: CalOrganizer = CalOrganizer(email=self._calendar_user.owner.mail)
        for removed_row in removed:
            self.module.delete_event(calendar_user=self._calendar_user, event_key=removed_row.require_key)
        update: CalEvent = self._replacing(series, received)
        update.recurrence_exceptions = InterfaceDavCalendar._exceptions(
            series=series, received=update.recurrence_exceptions, detached=set(stored_occurrences)
        )
        self.module.update_event(
            calendar_user=self._calendar_user, event_key=series.require_key, event_update=update, organizer=organizer
        )
        if received_occurrences:
            self._write_occurrences(rows=rows, received=received_occurrences, organizer=organizer)

    def _write_occurrences(
        self, rows: list[CalEvent], received: dict[datetime, CalEvent], organizer: CalOrganizer
    ) -> None:
        """Write the occurrences a client modified in a series, once the series is written (see _update_series): a new
        one as "this occurrence", one that exists by its own row when it changed from the one served."""
        served: dict[datetime | None, CalEvent] = self._served(rows)
        stored: dict[datetime, CalEvent] = {row.require_recurrence_id: row for row in rows[1:]}
        for slot, occurrence in received.items():
            row: CalEvent | None = stored.get(slot)
            if row is None:
                self._add_occurrence(series=rows[0], received=occurrence, organizer=organizer)
            elif InterfaceDavCalendar._changed(served=served.get(slot), received=occurrence):
                self.module.update_event(
                    calendar_user=self._calendar_user,
                    event_key=row.require_key,
                    event_update=self._replacing(row, occurrence),
                    organizer=organizer,
                )

    def _served(self, rows: list[CalEvent]) -> dict[datetime | None, CalEvent]:
        """Return the components of an event as a client reads them, by RECURRENCE-ID, None for the series: the rows
        written in iCalendar then read again, to be compared with the components of the client."""
        deserializer: CalEventsDeserializerIcal = CalEventsDeserializerIcal(
            CalEventDeserializerIcal(default_timezone=rows[0].timezone)
        )
        return {
            component.recurrence_id: component
            for component in deserializer.deserialize(self._ics_serializer.serialize(rows))
        }

    @staticmethod
    def _exceptions(series: CalEvent, received: list[datetime], detached: set[datetime]) -> list[datetime]:
        """Return the EXDATE of a series received, with the slots of its detached occurrences that the database keeps
        in its EXDATE and that are not served. The EXDATE of the series stays as stored when it does not change: the
        calendar module would take another order for a change of the recurrence."""
        exceptions: list[datetime] = list(received) + [
            slot for slot in series.recurrence_exceptions if slot in detached and slot not in received
        ]
        if set(exceptions) == set(series.recurrence_exceptions):
            return list(series.recurrence_exceptions)
        return exceptions

    def _add_occurrence(self, series: CalEvent, received: CalEvent, organizer: CalOrganizer) -> None:
        """Write an occurrence of a series received from a client, as "this occurrence" of the REST API: the change
        of the series for the slot of its RECURRENCE-ID, which the calendar module stores as a detached occurrence."""
        occurrence: CalEvent = self._replacing(series, received)
        occurrence.recurrence_id = received.recurrence_id
        self.module.update_event(
            calendar_user=self._calendar_user,
            event_key=series.require_key,
            event_update=occurrence,
            organizer=organizer,
        )

    @staticmethod
    def _replacing(stored: CalEvent, received: CalEvent) -> CalEvent:
        """Return the stored row taking the content received. The calendar module stores the event it is given: the
        stored one keeps its key, its calendar and its name, that the iCalendar does not hold, its conference, and its
        organizer when the client gives none."""
        update: CalEvent = replace(stored)
        update.apply_organizer_content(received)
        update.reminders = received.reminders
        update.organizer = received.organizer or stored.organizer
        return update

    @staticmethod
    def _changed(served: CalEvent | None, received: CalEvent) -> bool:
        """True when a client changed a component served: its content or its reminders. The clients rewrite the
        X- properties and raise the SEQUENCE."""
        if served is None:
            return True
        content: CalEvent = replace(
            received,
            sequence=served.sequence,
            extra_properties=served.extra_properties,
            organizer=received.organizer or served.organizer,
        )
        return served.has_organizer_content_changes(content) or received.reminders != served.reminders

    def _is_invitation(self, event: CalEvent) -> bool:
        """True for an event someone else organizes, with the user among its attendees."""
        return (
            event.component_type == ComponentType.EVENT
            and event.organizer is not None
            and not self._calendar_user.organizes(event)
            and event.attendee_for(self._calendar_user.owner.mail) is not None
        )

    def _update_invitation(self, stored: CalEvent, received: CalEvent) -> None:
        """
        Update an invitation with what belongs to the user: the answer and the reminders. A client sends the whole
        event: its content is compared with the one the server gives.

        :param stored: The invitation replaced
        :type stored: CalEvent
        :param received: The event sent by the client
        :type received: CalEvent
        :raises RequestException: ERROR_CALENDAR_NOT_ORGANIZER for a change of anything else, or the errors of the
            calendar module, as ERROR_CALENDAR_EVENT_REVISION_OBSOLETE for the answer to an older revision
        """
        mail: str = self._calendar_user.owner.mail
        given: CalEvent = self._served([stored])[None]
        invitee: CalAttendee | None = given.attendee_for(mail)
        answer: CalAttendee | None = received.attendee_for(mail)
        if invitee is None or answer is None:
            raise RequestException(error=err.ERROR_CALENDAR_NOT_ORGANIZER)
        answered: bool = answer.status != invitee.status
        invitee.status = answer.status
        # The clients rewrite the X- properties and the parameters of the participants
        content: CalEvent = replace(
            received,
            sequence=given.sequence,
            organizer=given.organizer,
            attendees=given.attendees,
            extra_properties=given.extra_properties,
        )
        same_participants: bool = self._participants(given) == self._participants(received)
        if not same_participants or given.has_organizer_content_changes(content):
            raise RequestException(error=err.ERROR_CALENDAR_NOT_ORGANIZER)
        # The reminders first: the module compares the event it is given with the one an answer has just changed
        if received.reminders != given.reminders:
            self.module.update_event(
                calendar_user=self._calendar_user,
                event_key=stored.require_key,
                event_update=replace(stored, reminders=received.reminders),
                organizer=CalOrganizer(email=mail),
            )
        if answered:
            # A client may raise the SEQUENCE when it answers: its next answer would be refused as older
            self.module.set_attendance_status(
                calendar_user=self._calendar_user,
                event_key=stored.require_key,
                status=answer.status,
                sequence=min(received.sequence, stored.sequence),
            )

    @staticmethod
    def _participants(event: CalEvent) -> tuple[str | None, dict[str, AttendeeStatus]]:
        """Return the address of the organizer of an event, and the answers of its attendees by address."""
        organizer: str | None = None if event.organizer is None else event.organizer.email
        return organizer, {attendee.email: attendee.status for attendee in event.attendees}

    def delete_event(self, calendar_name: str, object_name: str) -> None:
        """
        Delete an event found in the request (see get_event), with all its rows: the master of a series, which
        takes its detached occurrences along, a task, or each occurrence of an invitation to some occurrences only.
        The calendar module propagates the deletion to the copies of the attendees when the user organizes the
        event. No iMIP message is sent: a DAV client schedules by itself.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param object_name: The name of the event in the path
        :type object_name: str
        :raises RequestException: the error of the calendar module, as ERROR_CALENDAR_ACCESS_DENIED
        :raises BugException: for an event not found in the request
        """
        rows: list[CalEvent] = self._found_rows(calendar_name=calendar_name, object_name=object_name)
        # The rows of a task are all deleted with its first one; the master of an event comes first
        if rows[0].component_type == ComponentType.TASK:
            self.module.delete_task(self._calendar_user, rows[0].require_key)
        else:
            for row in rows[:1] if rows[0].recurrence_id is None else rows:
                self.module.delete_event(self._calendar_user, row.require_key)
        del self._events_by_name[(calendar_name, object_name)]

    @staticmethod
    def _read_object(body: bytes, media_type: str, charset: str | None, default_timezone: str) -> list[CalEvent]:
        """
        Return the components of the VCALENDAR sent by a client, a calendar object (RFC 4791 section 4.1) but its time
        zones: an event, a task, or a series then its modified occurrences by RECURRENCE-ID, once the conditions of RFC
        4791 section 5.3.2.1 on the data received are met.

        :param body: The body of the request
        :type body: bytes
        :param media_type: The type of the body, in lowercase without its parameters
        :type media_type: str
        :param charset: The charset of the body, None for UTF-8 (RFC 5545 section 3.1.4)
        :type charset: str | None
        :param default_timezone: The time zone of the event when its start names none
        :type default_timezone: str
        :raises RequestException: ERROR_DAV_CALENDAR_DATA_NOT_SUPPORTED for a type other than iCalendar or a charset
            other than UTF-8 and US-ASCII (RFC 5545 section 6), ERROR_DAV_CALENDAR_OBJECT_TOO_LARGE for a body longer
            than MAX_EVENT_ICS_BYTES, ERROR_DAV_CALENDAR_DATA_INVALID for a body that is not iCalendar in its charset,
            holds a control character, or has no event nor UID, ERROR_DAV_CALENDAR_OBJECT_INVALID for several UIDs or
            types, two series or two occurrences of one RECURRENCE-ID, ERROR_DAV_OCCURRENCES_NOT_SUPPORTED for
            occurrences without series, of a series without recurrence rule, or of a task, or more than
            MAX_EVENT_ICS_OCCURRENCES of them
        :return: The components, the series first
        :rtype: list[CalEvent]
        """
        encoding: str = ICAL_DEFAULT_CHARSET if charset is None else charset.lower()
        if media_type != CALDAV_CALENDAR_MEDIA_TYPE or encoding not in ICAL_CHARSETS:
            raise RequestException(error=err.ERROR_DAV_CALENDAR_DATA_NOT_SUPPORTED)
        if len(body) > MAX_EVENT_ICS_BYTES:
            raise RequestException(error=err.ERROR_DAV_CALENDAR_OBJECT_TOO_LARGE)
        deserializer: CalEventsDeserializerIcal = CalEventsDeserializerIcal(
            CalEventDeserializerIcal(default_timezone=default_timezone)
        )
        try:
            events: list[CalEvent] = deserializer.deserialize(body.decode(encoding))
        except (UnicodeDecodeError, RequestException) as ex:
            raise RequestException(error=err.ERROR_DAV_CALENDAR_DATA_INVALID) from ex
        if not events or not all(event.uid for event in events):
            raise RequestException(error=err.ERROR_DAV_CALENDAR_DATA_INVALID)
        if len({(event.uid, event.component_type) for event in events}) > 1:
            raise RequestException(error=err.ERROR_DAV_CALENDAR_OBJECT_INVALID)
        series: list[CalEvent] = [event for event in events if event.recurrence_id is None]
        occurrences: list[CalEvent] = sorted(
            (event for event in events if event.recurrence_id is not None),
            key=lambda event: event.require_recurrence_id,
        )
        if len(series) > 1 or len({event.recurrence_id for event in occurrences}) < len(occurrences):
            raise RequestException(error=err.ERROR_DAV_CALENDAR_OBJECT_INVALID)
        if occurrences and (
            not series
            or series[0].recurrence_rule is None
            or series[0].component_type == ComponentType.TASK
            or len(occurrences) > MAX_EVENT_ICS_OCCURRENCES
        ):
            raise RequestException(error=err.ERROR_DAV_OCCURRENCES_NOT_SUPPORTED)
        return series + occurrences

    def _found_rows(self, calendar_name: str, object_name: str) -> list[CalEvent]:
        """Return the rows of an event found by get_all_events or get_event in the request.

        :raises BugException: for an event the request has not found: its path is resolved before it is read
        """
        rows: list[CalEvent] | None = self._events_by_name.get((calendar_name, object_name))
        if not rows:
            raise BugException(f"Event {object_name} of {calendar_name} read before being found")
        return rows

    def _owned_calendars(self) -> list[CalCalendar]:
        """Return the calendars owned by the user, read once."""
        if self._calendars is None:
            self._calendars = self.module.get_all_owned_calendars(self.user)
        return self._calendars

    def _find_calendar(self, name: str) -> CalCalendar:
        """Return the owned calendar named in a path: by its name, or the default calendar by its key. The name is
        case-sensitive.

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown calendar
        """
        for calendar in self._owned_calendars():
            if name in (self._calendar_name(calendar), calendar.key):
                return calendar
        raise RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND)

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

    def _matching_rows(
        self,
        calendar: CalCalendar,
        component_type: ComponentType | None,
        start: datetime | None,
        end: datetime | None,
        object_names: list[str] | None,
    ) -> list[CalEvent]:
        """Return the rows of the events a filter selects (see get_all_events_matching), of the named ones only or of
        all."""
        rows: dict[str, list[CalEvent]] = {}
        for row in self._listed_rows(
            calendar=calendar, expand=False, start=start, object_names=object_names, component_type=component_type
        ):
            rows.setdefault(row.require_object_name, []).append(row)
        matching: set[str]
        series: set[str]
        matching, series = InterfaceDavCalendar._select(rows=rows, start=start, end=end)
        if series:
            # The bounds of a range left open: no row of a series starts before the first start, and the latest
            # series has its first occurrence at its own start, unless removed
            starts: list[datetime] = [row.require_date_start for name in series for row in rows[name]]
            matching |= self._series_with_instances(
                calendar=calendar,
                object_names=series,
                start=start,
                end=end,
                component_type=component_type,
                starts=(min(starts), max(starts)),
            )
        if start is None:
            return [row for name in matching for row in rows[name]]
        # The rows ending before the range were not read, even for a single event: one made non-recurring keeps the
        # detached occurrences of its series. Its entity tag and its content are the ones of PROPFIND and GET
        return self._listed_rows(
            calendar=calendar, expand=False, object_names=sorted(matching), component_type=component_type
        )

    @staticmethod
    def _select(
        rows: dict[str, list[CalEvent]], start: datetime | None, end: datetime | None
    ) -> tuple[set[str], set[str]]:
        """Return the names of the events whose rows overlap a time range, then the ones of the other series starting
        before its end, whose occurrences may overlap it."""
        matching: set[str] = set()
        series: set[str] = set()
        for name, event_rows in rows.items():
            for row in event_rows:
                if row.recurrence_rule is None and InterfaceDavCalendar._overlaps(instance=row, start=start, end=end):
                    matching.add(name)
                elif row.recurrence_rule is not None and (end is None or row.require_date_start < end):
                    series.add(name)
        return matching, series - matching

    def _series_with_instances(
        self,
        calendar: CalCalendar,
        object_names: set[str],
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
            return object_names
        read_start: datetime = starts[0] if start is None else max(start, starts[0])
        if end is None:
            last: datetime = max(read_start, starts[1])
            end = last + min(InterfaceDavCalendar._EXPANSION_LENGTH, InterfaceDavCalendar._LAST_DAY - last)
        slice_length: timedelta = timedelta(days=MAX_EVENT_FETCH_DAYS)
        found: set[str] = set()
        for _ in range(InterfaceDavCalendar._MAX_SLICES):
            if read_start >= end or found == object_names:
                return found
            slice_end: datetime = end if end - read_start <= slice_length else read_start + slice_length
            found.update(
                self._read_instances(
                    calendar=calendar,
                    object_names=sorted(object_names - found),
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
                    object_names=sorted(object_names - found),
                    start=read_start,
                    end=end,
                    component_type=component_type,
                )
            )
        return found

    def _read_instances(
        self,
        calendar: CalCalendar,
        object_names: list[str],
        start: datetime,
        end: datetime,
        component_type: ComponentType | None = None,
    ) -> dict[str, list[CalEvent]]:
        """Return the instances of events overlapping a time range, by name of their event."""
        instances: dict[str, list[CalEvent]] = {}
        for instance in self._listed_rows(
            calendar=calendar,
            expand=True,
            start=start,
            end=end,
            object_names=object_names,
            component_type=component_type,
        ):
            if InterfaceDavCalendar._overlaps(instance=instance, start=start, end=end):
                instances.setdefault(instance.require_object_name, []).append(instance)
        return instances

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
        object_names: list[str] | None = None,
        component_type: ComponentType | None = None,
    ) -> list[CalEvent]:
        """Return the events then the tasks of a calendar listed by the calendar module, as stored, the ones still
        running at start, or expanded over [start, end], of the given type only, and of the named events only, by
        batches of _VALUES_PER_READ names, or of all."""
        batches: list[list[str] | None] = [None]
        if object_names is not None:
            batches = [list(batch) for batch in batched(object_names, InterfaceDavCalendar._VALUES_PER_READ)]
        rows: list[CalEvent] = []
        for batch in batches:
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
                        object_names=batch,
                    )
        return rows

    @staticmethod
    def _group_by_object(rows: list[CalEvent]) -> dict[str, list[CalEvent]]:
        """Group rows by name of their object, the master first then the detached occurrences by recurrence id."""
        groups: dict[str, list[CalEvent]] = {}
        for row in rows:
            groups.setdefault(row.require_object_name, []).append(row)
        for group in groups.values():
            # The master has no recurrence id: it sorts before its occurrences, whose ISO dates in UTC sort by time
            group.sort(key=lambda row: row.recurrence_id.isoformat() if row.recurrence_id else "")
        return groups
