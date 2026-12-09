"""Calendar interface of the DAV server.

Like ``InterfaceAgentCalendar``: no Flask context, no HTTP response formatting. The ``RequestException`` of the
module goes up to the DAV dispatcher, which answers its HTTP status.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.config.settings.DomainSettings import MailSettings, MailSettingsObj
from app.config.settings.UserSettings import UserCalendarGeneralSettings
from app.manager.dav.protocol.model.enums.DavComponent import DavComponent
from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.module.calendar.freebusy.FreeBusyEngine import FreeBusyPrefs
from app.module.calendar.imip.ImipBuilder import ImipBuilder
from app.module.calendar.imip.ImipSender import ImipSender
from app.module.calendar.model.CalFreeBusyResult import CalFreeBusyResult
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.serializer.CalCalendarTimezoneDeserializerIcal import CalCalendarTimezoneDeserializerIcal
from app.module.calendar.serializer.CalEventDeserializerIcal import CalEventDeserializerIcal
from app.module.calendar.serializer.CalEventSerializerIcal import CalEventSerializerIcal
from app.module.calendar.serializer.CalEventsDeserializerIcal import CalEventsDeserializerIcal
from app.module.calendar.serializer.CalEventsSerializerIcal import CalEventsSerializerIcal
from app.module.calendar.serializer.CalFreeBusyPeriodsSerializerIcal import CalFreeBusyPeriodsSerializerIcal
from app.module.calendar.serializer.CalObjectDeserializerIcal import CalObjectDeserializerIcal
from app.module.calendar.serializer.CalObjectInstancesSerializerIcal import CalObjectInstancesSerializerIcal
from app.module.calendar.serializer.CalObjectSerializerIcal import CalObjectSerializerIcal
from app.module.mail.ModuleMailOutgoing import ModuleMailOutgoing
from app.module.user.ModuleUserProfile import ModuleUserProfile
from app.utils import errors as err
from app.utils.exceptions import BugException, RequestException

if TYPE_CHECKING:
    from datetime import datetime

    from app.auth.User import User
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.manager.cache.ClientRedis import ClientRedis
    from app.manager.dav.protocol.model.CalendarFilter import CalendarFilter
    from app.manager.dav.protocol.model.DavProps import DavProps
    from app.module.calendar.model.CalCalendar import CalCalendar
    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.imip.ImipMessage import ImipMessage
    from app.module.calendar.model.CalFreeBusyPeriod import CalFreeBusyPeriod
    from app.utils.serializer.Deserializer import Deserializer
    from app.utils.serializer.Serializer import Serializer


class InterfaceDavCalendar:  # pylint: disable=too-many-instance-attributes
    """Calendars of the user of a DAV request and their events, as the properties of their resources.

    An event here is a calendar object (RFC 4791 section 4.1): the components of one UID as the calendar module stores
    them, a recurring master with its detached occurrences, a single event or a task. Its name in the path is the name
    of its object, shared by its components (CalEvent.object_name): the one its client gave it when creating it
    (RFC 4791 section 5.3.2), or its UID followed by ".ics". The interface lives for one request: what it reads is
    kept until the end of the request.
    """

    # Types of a filter
    _COMPONENTS: dict[DavComponent | None, ComponentType] = {
        DavComponent.VEVENT: ComponentType.EVENT,
        DavComponent.VTODO: ComponentType.TASK,
    }

    def __init__(
        self,
        process_setting: ProcessSetting,
        user: User,
        user_domain_settings: dict,
        cache: ClientRedis,
        calendar_serializer: Serializer[CalCalendar, DavProps],
        calendar_deserializer: Deserializer[DavProps, CalCalendar],
        events_serializer: Serializer[list[CalEvent], DavProps],
        default_calendar_name: str,
    ) -> None:
        """The choices of the DAV server are given by DavResourceResolver, so that the interface does not depend on
        it. ``user_domain_settings`` are the settings of the user and its domain, as for the REST API: the outgoing
        mails of the iMIP messages, the preferences of the user. ``calendar_serializer`` converts a calendar into the
        properties of its collection (CalCalendarSerializerDavProps), ``calendar_deserializer`` applies to it the
        properties a PROPPATCH sets and removes (CalCalendarDeserializerDavProps), ``events_serializer`` converts the
        components of an event into the properties of its resource (CalEventsSerializerDavProps),
        ``default_calendar_name`` is the name of the default calendar in the paths.
        """
        self.user: User = user
        self.module: ModuleCalendar = ModuleCalendar(process_setting, cache=cache)
        self._mail_outgoing: ModuleMailOutgoing = ModuleMailOutgoing(
            user, MailSettingsObj(user_domain_settings[MailSettings.subparent])
        )
        self._user_module: ModuleUserProfile = ModuleUserProfile(process_setting, user_domain_settings)
        self._schedules: bool | None = None
        self._calendar_user: CalendarUser = CalendarUser(user=user, owner=user)
        self._calendar_serializer: Serializer[CalCalendar, DavProps] = calendar_serializer
        self._calendar_deserializer: Deserializer[DavProps, CalCalendar] = calendar_deserializer
        self._events_serializer: Serializer[list[CalEvent], DavProps] = events_serializer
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
        # Components of each event found, by name of its calendar and name of the event in the path
        self._events_by_name: dict[tuple[str, str], list[CalEvent]] = {}
        # Instances read for an expand, by name of the calendar and time range, then by name of their event: each event
        # read has its entry, empty without instance in the range
        self._instances: dict[tuple[str, datetime, datetime], dict[str, list[CalEvent]]] = {}

    def get_all_calendars(self) -> dict[str, DavProps]:
        """Return the properties of the calendars owned by the user, whatever their source, by name in the path.
        The calendars shared with the user are not listed: a shared default calendar would take the name of the
        default calendar of the user."""
        return {
            self._calendar_name(calendar): self._calendar_serializer.serialize(calendar)
            for calendar in self.module.get_all_owned_calendars(self.user)
        }

    def get_calendar(self, name: str) -> DavProps:
        """Return the properties of a calendar listed by get_all_calendars, from its name in the path (see
        _require_calendar)."""
        return self._calendar_serializer.serialize(self._require_calendar(name))

    def update_calendar(self, calendar_name: str, props: DavProps) -> None:
        """Write the properties of a calendar listed by get_all_calendars, the ones a PROPPATCH sets and removes: all
        of them, or none when one is refused (see ``calendar_deserializer``).

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown calendar, or the error of the writing
        :raises DavPropertyException: naming each property refused, before anything is written
        """
        calendar: CalCalendar = self._require_calendar(calendar_name)
        updated: CalCalendar = self._calendar_deserializer.deserialize_with_update(calendar, props)
        self.module.update_calendar(user=self.user, key=calendar.require_key, calendar=updated)

    def get_all_events(self, calendar_name: str, object_names: list[str] | None = None) -> dict[str, DavProps]:
        """
        Return the properties of the events and the tasks of a calendar, by name of the event in the path.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param object_names: The names of the events asked, or None for all the events of the calendar, read at once.
            An unknown name is left out
        :type object_names: list[str] | None
        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown calendar
        :return: The properties of the events, by name
        :rtype: dict[str, DavProps]
        """
        calendar_key: str = self._require_calendar(calendar_name).require_key
        names: list[str] | None = None if object_names is None else sorted(set(object_names))
        events: list[CalEvent] = self.module.get_all_events(
            self._calendar_user,
            start=None,
            end=None,
            search=None,
            calendar_key=calendar_key,
            expand=False,
            object_names=names,
        )
        tasks: list[CalEvent] = self.module.get_all_tasks(
            self._calendar_user,
            start=None,
            end=None,
            search=None,
            calendar_key=calendar_key,
            expand=False,
            object_names=names,
        )
        return self._keep_found(calendar_name=calendar_name, events=events + tasks)

    def get_all_events_matching(
        self,
        calendar_name: str,
        calendar_filter: CalendarFilter,
        timezone_ics: str | None,
        object_names: list[str] | None = None,
    ) -> dict[str, DavProps]:
        """
        Return the properties of the events a filter selects in a calendar, by name of the event, as get_all_events
        (RFC 4791 section 9.7): the ones of the type asked overlapping its time range (see
        ModuleCalendar.get_all_events_overlapping). The dates are compared in UTC, as the calendar module stores them:
        the time zone of the report, which reads the floating dates (RFC 4791 section 9.8), is checked but not used,
        the dates of SOGo never being floating.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param calendar_filter: The type of the events and their time range
        :type calendar_filter: CalendarFilter
        :param timezone_ics: The VCALENDAR of the time zone of the report, or None
        :type timezone_ics: str | None
        :param object_names: The names of the events to select from, or None for all the events of the calendar
        :type object_names: list[str] | None
        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown calendar, the error of
            CalCalendarTimezoneDeserializerIcal for a time zone that is not one VCALENDAR holding one VTIMEZONE
        :return: The properties of the events, by name
        :rtype: dict[str, DavProps]
        """
        calendar_key: str = self._require_calendar(calendar_name).require_key
        if timezone_ics is not None:
            self._timezone_deserializer.deserialize(timezone_ics)
        component_type: ComponentType | None = InterfaceDavCalendar._COMPONENTS.get(calendar_filter.component)
        names: list[str] | None = None if object_names is None else sorted(set(object_names))
        events: list[CalEvent] = []
        tasks: list[CalEvent] = []
        if component_type != ComponentType.TASK:
            events = self.module.get_all_events_overlapping(
                self._calendar_user,
                calendar_key=calendar_key,
                start=calendar_filter.start,
                end=calendar_filter.end,
                expand=False,
                object_names=names,
            )
        if component_type != ComponentType.EVENT:
            tasks = self.module.get_all_tasks_overlapping(
                self._calendar_user,
                calendar_key=calendar_key,
                start=calendar_filter.start,
                end=calendar_filter.end,
                expand=False,
                object_names=names,
            )
        return self._keep_found(calendar_name=calendar_name, events=events + tasks)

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
        calendar: CalCalendar = self._require_calendar(calendar_name)
        periods: list[CalFreeBusyPeriod] = []
        if objects:
            periods = self.module.get_freebusy(
                calendar.user_uid, start=start, end=end, prefs=FreeBusyPrefs(), calendar_key=calendar.require_key
            )
        return self._free_busy_serializer.serialize(
            CalFreeBusyResult(periods_by_uid={calendar.user_uid: periods}, start=start, end=end)
        )

    def get_event(self, calendar_name: str, object_name: str) -> DavProps | None:
        """Return the properties of an event of a calendar, from the names of the calendar and of the event in the
        path, or None for an unknown event (see get_all_events)."""
        return self.get_all_events(calendar_name=calendar_name, object_names=[object_name]).get(object_name)

    def get_event_ics(self, calendar_name: str, object_name: str) -> str:
        """Return an event found by get_all_events or get_event in the request, as a VCALENDAR holding its
        components, from the ones already read."""
        return self._ics_serializer.serialize(self._found_events(calendar_name=calendar_name, object_name=object_name))

    def get_event_instances_ics(
        self, calendar_name: str, object_name: str, start: datetime, end: datetime
    ) -> str | None:
        """
        Return an event found in the request as a VCALENDAR holding its instances over a time range, without
        recurrence rule (RFC 4791 section 9.6.5), or None without instance in the range: a VCALENDAR holds at least
        one component (RFC 5545 section 3.6).

        The instances are the ones overlapping the range (see ModuleCalendar.get_all_events_overlapping), every date
        in UTC. They are read with the ones of all the events found in the calendar, on the first event asked.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param object_name: The name of the event in the path
        :type object_name: str
        :param start: The start of the time range
        :type start: datetime
        :param end: The end of the time range
        :type end: datetime
        :raises RequestException: ERROR_CALENDAR_DATE_RANGE_TOO_LARGE for a range longer than the calendar module
            expands
        :raises BugException: for an event not found in the request
        :return: The VCALENDAR of the instances, or None
        :rtype: str | None
        """
        first_event: CalEvent = self._found_events(calendar_name=calendar_name, object_name=object_name)[0]
        instances: dict[str, list[CalEvent]] | None = self._instances.get((calendar_name, start, end))
        if instances is None or object_name not in instances:
            calendar_key: str = self._require_calendar(calendar_name).require_key
            names: list[str] = sorted(found_name for name, found_name in self._events_by_name if name == calendar_name)
            instances = {name: [] for name in names}
            for instance in self.module.get_all_events_overlapping(
                self._calendar_user,
                calendar_key=calendar_key,
                start=start,
                end=end,
                expand=True,
                object_names=names,
            ) + self.module.get_all_tasks_overlapping(
                self._calendar_user,
                calendar_key=calendar_key,
                start=start,
                end=end,
                expand=True,
                object_names=names,
            ):
                instances.setdefault(instance.require_object_name, []).append(instance)
            self._instances[(calendar_name, start, end)] = instances
        found: list[CalEvent] | None = instances.get(object_name)
        if not found:
            return None
        # The first component of the event is the master, or an occurrence of an unknown series
        series_all_day: bool | None = bool(first_event.all_day) if first_event.recurrence_id is None else None
        serializer: CalObjectInstancesSerializerIcal = CalObjectInstancesSerializerIcal(
            CalObjectSerializerIcal(CalEventsSerializerIcal(CalEventSerializerIcal(), series_all_day=series_all_day))
        )
        return serializer.serialize(found)

    def schedules(self) -> bool:
        """Return whether the server sends the iMIP messages of the writes of the user over DAV (RFC 6638): unless
        the user lets its DAV client send them (SOGO_U_DO_NOT_SEND_INVIT_FROM_DAV). Read once in the request."""
        if self._schedules is None:
            preferences: dict = self._user_module.get_partial_user_preferences(
                self.user.uid, UserCalendarGeneralSettings.subparent.lower()
            )
            self._schedules = not preferences.get(UserCalendarGeneralSettings.subparent, {}).get(
                "SOGO_U_DO_NOT_SEND_INVIT_FROM_DAV", False
            )
        return self._schedules

    def create_event(self, calendar_name: str, object_name: str, body: str) -> None:
        """
        Create an event or a task in a calendar from the VCALENDAR of a client, as the REST API does: the series, then
        each of its modified occurrences as "this occurrence" (see CalObjectDeserializerIcal). Its floating dates are
        read in the time zone of the calendar. When the server schedules (see schedules), each component of an event
        the user organizes sends its REQUEST, as by the REST API.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param object_name: The name the client gives the event in the path
        :type object_name: str
        :param body: The VCALENDAR of the event
        :type body: str
        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown calendar,
            ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED for an invitation with occurrences, the errors of the
            deserializer, of CalEvent.validate for an occurrence, before anything is written, or of the calendar module
        """
        calendar: CalCalendar = self._require_calendar(calendar_name)
        deserializer: CalObjectDeserializerIcal = CalObjectDeserializerIcal(
            CalEventsDeserializerIcal(CalEventDeserializerIcal(default_timezone=calendar.timezone))
        )
        series: CalEvent
        occurrences: list[CalEvent]
        series, *occurrences = deserializer.deserialize(body)
        # The calendar module writes the series then each occurrence: they are checked before the first write
        for occurrence in occurrences:
            occurrence.validate()
        series.object_name = object_name
        if series.component_type == ComponentType.TASK:
            self.module.create_task(self._calendar_user, calendar.require_key, series)
            return
        # The occurrences of an invitation are not written: refused before its series is
        if occurrences and series.organizer is not None and not self._calendar_user.organizes(series):
            raise RequestException(error=err.ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED)
        organizer: CalOrganizer = CalOrganizer(email=self._calendar_user.owner.mail)
        created: CalEvent = self.module.create_event(
            calendar_user=self._calendar_user, calendar_key=calendar.require_key, event=series, organizer=organizer
        )
        self._send(ImipBuilder.build_request(created, self._calendar_user))
        for occurrence in deserializer.deserialize_with_update([created], body)[1:]:
            written: CalEvent = self.module.update_event(
                calendar_user=self._calendar_user,
                event_key=occurrence.require_key,
                event_update=occurrence,
                organizer=organizer,
            )
            self._send(ImipBuilder.build_request(written, self._calendar_user))

    def update_event(self, calendar_name: str, object_name: str, body: str) -> None:
        """
        Replace an event or a task found in the request (see get_event) by the VCALENDAR of a client, as the REST API
        does (see CalObjectDeserializerIcal.deserialize_with_update): the detached occurrences it no longer holds are
        deleted, but the ones an attendee excludes from the series, which it declines (RFC 6638 section 3.2.2.3), then
        the series and each of its occurrences are updated, a new one as "this occurrence". The calendar module writes
        only what changed, and takes from an attendee only what an attendee may change, on each component. Its floating
        dates are read in the time zone of the event replaced. When the server schedules (see schedules), the iMIP
        messages are sent as by the REST API, by component: the CANCEL of an occurrence deleted, the REQUEST of a new
        revision of an event the user organizes, the REPLY of a new answer of the user.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param object_name: The name of the event in the path
        :type object_name: str
        :param body: The VCALENDAR of the event
        :type body: str
        :raises RequestException: the errors of the deserializer, of CalEvent.validate, before anything is written, or
            of the calendar module
        :raises BugException: for an event not found in the request
        """
        stored: list[CalEvent] = self._found_events(calendar_name=calendar_name, object_name=object_name)
        deserializer: CalObjectDeserializerIcal = CalObjectDeserializerIcal(
            CalEventsDeserializerIcal(CalEventDeserializerIcal(default_timezone=stored[0].timezone))
        )
        events: list[CalEvent] = deserializer.deserialize_with_update(stored, body)
        # The calendar module writes each component in turn: they are checked before the first write
        for event in events:
            event.validate()
        if events[0].component_type == ComponentType.TASK:
            self.module.update_task(self._calendar_user, events[0].require_key, events[0])
        else:
            slots: set[datetime | None] = {event.recurrence_id for event in events}
            for occurrence in stored:
                if occurrence.recurrence_id is None or occurrence.recurrence_id in slots:
                    continue
                # An attendee who removes an occurrence and excludes it from the series received declines it (RFC 6638
                # section 3.2.2.3), as an occurrence not detached (see ModuleCalendar.update_event)
                if (
                    events[0].recurrence_id is None
                    and occurrence.recurrence_id in events[0].recurrence_exceptions
                    and occurrence.organizer is not None
                    and not self._calendar_user.organizes(occurrence)
                ):
                    declined: CalEvent = self.module.set_attendance_status(
                        calendar_user=self._calendar_user,
                        event_key=occurrence.require_key,
                        status=AttendeeStatus.DECLINED,
                        sequence=occurrence.sequence,
                    )
                    self._send(self._message(stored=occurrence, written=declined))
                    continue
                cancelled: CalEvent | None = self.module.delete_event(
                    calendar_user=self._calendar_user, event_key=occurrence.require_key
                )
                self._send(None if cancelled is None else ImipBuilder.build_cancel(cancelled))
            by_slot: dict[datetime | None, CalEvent] = {component.recurrence_id: component for component in stored}
            organizer: CalOrganizer = CalOrganizer(email=self._calendar_user.owner.mail)
            for event in events:
                written: CalEvent = self.module.update_event(
                    calendar_user=self._calendar_user,
                    event_key=event.require_key,
                    event_update=event,
                    organizer=organizer,
                )
                # A new occurrence is compared with its series
                self._send(self._message(stored=by_slot.get(event.recurrence_id, stored[0]), written=written))
        del self._events_by_name[(calendar_name, object_name)]

    def delete_event(self, calendar_name: str, object_name: str, reply: bool = True) -> None:
        """
        Delete an event found in the request (see get_event), with all its components: the master of a series, which
        takes its detached occurrences along, a task, or each occurrence of an invitation to some occurrences only.
        The calendar module propagates the deletion to the copies of the attendees when the user organizes the
        event. When the server schedules (see schedules), it sends the CANCEL of an event the user organizes, else
        the REPLY declining the invitation the user deletes (RFC 6638 section 3.2.2.4), unless its client asked for no
        reply.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param object_name: The name of the event in the path
        :type object_name: str
        :param reply: False when the client asks for no reply (Schedule-Reply: F, RFC 6638 section 8.1)
        :type reply: bool
        :raises RequestException: the error of the calendar module, as ERROR_CALENDAR_ACCESS_DENIED
        :raises BugException: for an event not found in the request
        """
        events: list[CalEvent] = self._found_events(calendar_name=calendar_name, object_name=object_name)
        # The components of a task are all deleted with its first one; the master of an event comes first
        if events[0].component_type == ComponentType.TASK:
            self.module.delete_task(self._calendar_user, events[0].require_key)
        else:
            for event in events[:1] if events[0].recurrence_id is None else events:
                cancelled: CalEvent | None = self.module.delete_event(self._calendar_user, event.require_key)
                if cancelled is not None:
                    self._send(ImipBuilder.build_cancel(cancelled))
                elif reply:
                    self._send(ImipBuilder.build_decline(event, self._calendar_user))
        del self._events_by_name[(calendar_name, object_name)]

    def _message(self, stored: CalEvent, written: CalEvent) -> ImipMessage | None:
        """Return the iMIP message of a component written, compared with the one it replaced: the REQUEST of a new
        revision of an event the user organizes, a client sending its whole object back on any change, else the
        REPLY of a new answer of the user."""
        if self._calendar_user.organizes(written):
            if written.sequence <= stored.sequence:
                return None
            return ImipBuilder.build_request(written, self._calendar_user)
        mail: str = self._calendar_user.owner.mail
        if written.attendance_status_for(mail) == stored.attendance_status_for(mail):
            return None
        return ImipBuilder.build_reply(written, self._calendar_user)

    def _send(self, message: ImipMessage | None) -> None:
        """Send the iMIP message of a write, when the server schedules (see schedules)."""
        if message is not None and self.schedules():
            ImipSender.send(self._mail_outgoing, message)

    def _require_calendar(self, name: str) -> CalCalendar:
        """Return the owned calendar named in a path: by its name, or the default calendar by its key. The name is
        case-sensitive. The calendars are read once.

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown calendar
        """
        if self._calendars is None:
            self._calendars = self.module.get_all_owned_calendars(self.user)
        for calendar in self._calendars:
            if name in (self._calendar_name(calendar), calendar.key):
                return calendar
        raise RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND)

    def _calendar_name(self, calendar: CalCalendar) -> str:
        """Return the name of a calendar in its path: the default name for the default calendar, its key otherwise."""
        if calendar.is_default:
            return self._default_calendar_name
        return calendar.require_key

    def _keep_found(self, calendar_name: str, events: list[CalEvent]) -> dict[str, DavProps]:
        """Keep the components of the events of a calendar read for the request, by name of their event, the master
        first then the detached occurrences by recurrence id, and return the properties of each event by name."""
        by_name: dict[str, list[CalEvent]] = {}
        for event in events:
            by_name.setdefault(event.require_object_name, []).append(event)
        for object_name, components in by_name.items():
            # The master has no recurrence id: it sorts before its occurrences, whose ISO dates in UTC sort by time
            components.sort(key=lambda event: event.recurrence_id.isoformat() if event.recurrence_id else "")
            self._events_by_name[(calendar_name, object_name)] = components
        return {
            object_name: self._events_serializer.serialize(components) for object_name, components in by_name.items()
        }

    def _found_events(self, calendar_name: str, object_name: str) -> list[CalEvent]:
        """Return the components of an event found by get_all_events or get_event in the request, never empty.

        :raises BugException: for an event the request has not found: its path is resolved before it is read
        """
        events: list[CalEvent] | None = self._events_by_name.get((calendar_name, object_name))
        if not events:
            raise BugException(f"Event {object_name} of {calendar_name} read before being found")
        return events
