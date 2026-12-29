"""Calendar interface of the DAV server.

Like ``InterfaceAgentCalendar``: no Flask context, no HTTP response formatting. The ``RequestException`` of the
module goes up to the DAV dispatcher, which answers its HTTP status.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from app.manager.cache.CacheLock import CacheLock
from app.manager.dav.protocol.DavPropertyException import DavPropertyException
from app.manager.dav.protocol.DavProtocolConst import CALDAV_SUPPORTED_CALENDAR_COMPONENT_SET
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.enums.DavComponent import DavComponent
from app.module.calendar.CalendarConst import CALENDAR_EVENT_LOCK_PREFIX
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.serializer.CalEventDeserializerIcal import CalEventDeserializerIcal
from app.module.calendar.serializer.CalEventFileSerializerIcal import CalEventFileSerializerIcal
from app.module.calendar.serializer.CalEventSerializerIcal import CalEventSerializerIcal
from app.module.calendar.serializer.CalEventsDeserializerIcal import CalEventsDeserializerIcal
from app.module.calendar.serializer.CalEventsSerializerIcal import CalEventsSerializerIcal
from app.module.calendar.serializer.CalObjectDeserializerIcal import CalObjectDeserializerIcal
from app.module.calendar.serializer.CalObjectInstancesSerializerIcal import CalObjectInstancesSerializerIcal
from app.module.calendar.serializer.CalObjectSerializerIcal import CalObjectSerializerIcal
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_dav
from app.interface.calendar.InterfaceDavCalendarFreeBusy import InterfaceDavCalendarFreeBusy
from app.interface.calendar.InterfaceDavCalendarEventFile import InterfaceDavCalendarEventFile

if TYPE_CHECKING:
    from collections.abc import Iterable

    from app.manager.dav.protocol.model.CalendarFilter import CalendarFilter
    from app.manager.dav.protocol.model.DavName import DavName
    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.model.CalEventFile import CalEventFile
    from app.module.calendar.imip.ImipMessage import ImipMessage


class InterfaceDavCalendar(InterfaceDavCalendarFreeBusy, InterfaceDavCalendarEventFile):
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

    def get_all_calendars(self) -> dict[str, DavProps]:
        """Return the properties of the calendars of the home, by name in the path: the ones the user owns, whatever
        their source, then the ones shared with the user and subscribed to, under the name the user gave them (see
        ModuleCalendar.get_all_calendars and _calendar_name)."""
        return {
            self._calendar_name(calendar): self._calendar_serializer.serialize(calendar) for calendar in self._listed()
        }

    def get_calendar(self, name: str) -> DavProps:
        """Return the properties of a calendar from its name in the path (see _require_calendar)."""
        return self._calendar_serializer.serialize(self._require_calendar(name))

    def update_calendar(self, calendar_name: str, props: DavProps) -> None:
        """Write the properties of a calendar, the ones a PROPPATCH sets and removes: all of them, or none when one is
        refused (see ``calendar_deserializer``). On a calendar shared with the user and subscribed to, only its name
        changes, the name the user gives it for itself, kept with its subscription as by the REST API
        (InterfaceApiCalendarCalendar.update_calendar): a property changing anything else is its owner's, refused
        alone, one sent unchanged is accepted (RFC 4918 section 9.2.1), as one the client writes at each synchronization
        whatever the calendar (see _accepted_without_being_kept): the subscription keeps only a name.

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown calendar, ERROR_CALENDAR_ACCESS_DENIED
            for a shared calendar not subscribed to, or the error of the writing
        :raises DavPropertyException: naming each property refused, before anything is written
        """
        calendar: CalCalendar = self._require_calendar(calendar_name)
        updated: CalCalendar = self._calendar_deserializer.deserialize_with_update(calendar, props)
        if calendar.user_uid == self.user.uid:
            self.module.update_calendar(user=self.user, key=calendar.require_key, calendar=updated)
            return
        if not calendar.subscribed:
            raise RequestException(error=err.ERROR_CALENDAR_ACCESS_DENIED)
        refused: dict[DavName, err.E] = {
            name: err.ERROR_DAV_PROPERTY_NOT_WRITABLE
            for name in [*props.values, *props.removed]
            if not self._accepted_without_being_kept(name)
            and self._changes_more_than_name(calendar=calendar, props=props, name=name)
        }
        if refused:
            raise DavPropertyException(refused=refused)
        if updated.name != calendar.name:
            self._user_module.update_folder_personal_settings(
                uid=self.user.uid,
                resource="CALENDAR",
                folder_id=calendar.require_key,
                settings={"name": updated.name},
                owner_key="SUBS",
            )

    def create_calendar(self, name: str, props: DavProps) -> None:
        """Create a calendar of the user under a name, kept as its key, with the properties a MKCALENDAR or an extended
        MKCOL sets, all of them or none (see ``calendar_deserializer``): named as its key and in the time zone of the
        user without them, added to the folders of the user, as by the REST API
        (InterfaceApiCalendarCalendar.create_calendar). The components it names are accepted without being kept: a
        calendar holds events and tasks.

        :raises RequestException: ERROR_CALENDAR_DUPLICATE for a key another calendar has, or the error of the creation
        :raises DavPropertyException: naming each property refused, before anything is created
        """
        calendar: CalCalendar = CalCalendar(
            user_uid=self.user.uid,
            name=name,
            key=name,
            source_type=CalendarSourceType.LOCAL,
            timezone=self._user_timezone(self.user.uid),
        )
        kept: DavProps = DavProps(
            values={
                prop: value for prop, value in props.values.items() if prop != CALDAV_SUPPORTED_CALENDAR_COMPONENT_SET
            }
        )
        created: CalCalendar = self.module.create_calendar(
            user=self.user, cal=self._calendar_deserializer.deserialize_with_update(calendar, kept)
        )
        self._user_module.add_folder_key(uid=self.user.uid, folder_type="CALENDAR", key=created.require_key)

    def delete_calendar(self, calendar_name: str) -> None:
        """Delete a calendar of the user and its objects, the users it was shared with unsubscribed from it, as by the
        REST API (InterfaceApiCalendarCalendar.delete_calendar). The calendar module refuses the default calendar and
        a calendar shared with the user.

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown calendar, ERROR_CALENDAR_ACCESS_DENIED
            for a calendar shared with the user, ERROR_CALENDAR_DEFAULT_NOT_DELETABLE for the default calendar
        """
        key: str = self._require_calendar(calendar_name).require_key
        shared_uids: list[str] = self.module.delete_calendar(user=self.user, key=key)
        self._remove_folder_subs_keys(uids=shared_uids, key=key)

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
        calendar: CalCalendar = self._require_calendar(calendar_name)
        calendar_key: str = calendar.require_key
        calendar_user: CalendarUser = self._calendar_user_for(calendar)
        names: list[str] | None = None if object_names is None else sorted(set(object_names))
        events: list[CalEvent] = self.module.get_all_events(
            calendar_user,
            start=None,
            end=None,
            search=None,
            calendar_key=calendar_key,
            expand=False,
            object_names=names,
        )
        tasks: list[CalEvent] = self.module.get_all_tasks(
            calendar_user,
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
        calendar: CalCalendar = self._require_calendar(calendar_name)
        calendar_key: str = calendar.require_key
        calendar_user: CalendarUser = self._calendar_user_for(calendar)
        if timezone_ics is not None:
            self._timezone_deserializer.deserialize(timezone_ics)
        component_type: ComponentType | None = InterfaceDavCalendar._COMPONENTS.get(calendar_filter.component)
        names: list[str] | None = None if object_names is None else sorted(set(object_names))
        events: list[CalEvent] = []
        tasks: list[CalEvent] = []
        if component_type != ComponentType.TASK:
            events = self.module.get_all_events_overlapping(
                calendar_user,
                calendar_key=calendar_key,
                start=calendar_filter.start,
                end=calendar_filter.end,
                expand=False,
                object_names=names,
            )
        if component_type != ComponentType.EVENT:
            tasks = self.module.get_all_tasks_overlapping(
                calendar_user,
                calendar_key=calendar_key,
                start=calendar_filter.start,
                end=calendar_filter.end,
                expand=False,
                object_names=names,
            )
        return self._keep_found(calendar_name=calendar_name, events=events + tasks)

    def get_event(self, calendar_name: str, object_name: str) -> DavProps | None:
        """Return the properties of an event of a calendar, from the names of the calendar and of the event in the
        path, or None for an unknown event (see get_all_events)."""
        return self.get_all_events(calendar_name=calendar_name, object_names=[object_name]).get(object_name)

    def lock_event(self, calendar_name: str, object_name: str) -> CacheLock:
        """Return the lock of an event found in the request, by its UID (see CALENDAR_EVENT_LOCK_PREFIX), held while a
        client reads it again, checks its entity tag and writes it: the answers of its attendees write its copies
        too."""
        events: list[CalEvent] = self._found_events(calendar_name=calendar_name, object_name=object_name)
        return CacheLock(self._cache, CALENDAR_EVENT_LOCK_PREFIX + events[0].require_uid)

    def get_event_ics(self, calendar_name: str, object_name: str, object_url: str | None = None) -> str:
        """Return an event found by get_all_events or get_event in the request, as a VCALENDAR holding its
        components, from the ones already read. With ``object_url``, the absolute URL of the event, its files are
        written as ATTACH under it (RFC 8607 section 4)."""
        events: list[CalEvent] = self._shown(
            self._found_events(calendar_name=calendar_name, object_name=object_name)
        )
        if object_url is None:
            return self._ics_serializer.serialize(events)
        return CalObjectSerializerIcal(
            CalEventsSerializerIcal(CalEventSerializerIcal()), file_serializer=CalEventFileSerializerIcal(object_url)
        ).serialize(events)

    def get_event_instances_ics(  # pylint: disable=too-many-locals
        self, calendar_name: str, object_name: str, start: datetime, end: datetime, object_url: str | None = None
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
        :param object_url: The absolute URL of the event, under which the files of its instances are written as ATTACH,
            or None to write none
        :type object_url: str | None
        :raises RequestException: ERROR_CALENDAR_DATE_RANGE_TOO_LARGE for a range longer than the calendar module
            expands
        :raises BugException: for an event not found in the request
        :return: The VCALENDAR of the instances, or None
        :rtype: str | None
        """
        first_event: CalEvent = self._found_events(calendar_name=calendar_name, object_name=object_name)[0]
        instances: dict[str, list[CalEvent]] | None = self._instances.get((calendar_name, start, end))
        if instances is None or object_name not in instances:
            calendar: CalCalendar = self._require_calendar(calendar_name)
            calendar_key: str = calendar.require_key
            calendar_user: CalendarUser = self._calendar_user_for(calendar)
            names: list[str] = sorted(found_name for name, found_name in self._events_by_name if name == calendar_name)
            instances = {name: [] for name in names}
            for instance in self.module.get_all_events_overlapping(
                calendar_user,
                calendar_key=calendar_key,
                start=start,
                end=end,
                expand=True,
                object_names=names,
            ) + self.module.get_all_tasks_overlapping(
                calendar_user,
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
            CalObjectSerializerIcal(
                CalEventsSerializerIcal(CalEventSerializerIcal(), series_all_day=series_all_day),
                file_serializer=CalEventFileSerializerIcal(object_url) if object_url is not None else None,
            )
        )
        return serializer.serialize(self._shown(found))

    def create_event(self, calendar_name: str, object_name: str, body: str) -> None:
        """
        Create an event or a task in a calendar from the VCALENDAR of a client, as the REST API does: the series, then
        each of its modified occurrences as "this occurrence" (see CalObjectDeserializerIcal). Its floating dates are
        read in the time zone of the calendar. When the server schedules (see schedules), an event the user organizes
        sends its REQUEST once written, the series and its occurrences in one message per attendee.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param object_name: The name the client gives the event in the path
        :type object_name: str
        :param body: The VCALENDAR of the event
        :type body: str
        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown calendar,
            ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED for an invitation with occurrences, the errors of the
            deserializer, of CalEvent.validate for an occurrence or of _require_owner_organizer, before anything is
            written, or of the calendar module
        """
        calendar: CalCalendar = self._require_calendar(calendar_name)
        calendar_user: CalendarUser = self._calendar_user_for(calendar)
        deserializer: CalObjectDeserializerIcal = CalObjectDeserializerIcal(
            CalEventsDeserializerIcal(CalEventDeserializerIcal(default_timezone=calendar.timezone))
        )
        series: CalEvent
        occurrences: list[CalEvent]
        series, *occurrences = deserializer.deserialize(body)
        # The calendar module writes the series then each occurrence: they are checked before the first write
        for occurrence in occurrences:
            occurrence.validate()
        InterfaceDavCalendar._require_owner_organizer(calendar_user=calendar_user, events=[series, *occurrences])
        series.object_name = object_name
        if series.component_type == ComponentType.TASK:
            self.module.create_task(calendar_user, calendar.require_key, series)
            return
        # The occurrences of an invitation are not written: refused before its series is
        if occurrences and series.organizer is not None and not calendar_user.organizes(series):
            raise RequestException(error=err.ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED)
        organizer: CalOrganizer = CalOrganizer(email=calendar_user.owner.mail)
        created: CalEvent = self.module.create_event(
            calendar_user=calendar_user, calendar_key=calendar.require_key, event=series, organizer=organizer
        )
        for occurrence in deserializer.deserialize_with_update([created], body)[1:]:
            self.module.update_event(
                calendar_user=calendar_user,
                event_key=occurrence.require_key,
                event_update=occurrence,
                organizer=organizer,
            )
        # The series and its occurrences in one REQUEST per attendee
        for message in self.module.build_imip_requests(calendar_user, created.require_key, self._calendar_settings):
            self._send(message)

    def update_event(  # pylint: disable=too-many-locals,too-many-branches
        self, calendar_name: str, object_name: str, body: str, keep_answers: bool = False
    ) -> None:
        """
        Replace an event or a task found in the request (see get_event) by the VCALENDAR of a client, as the REST API
        does (see CalObjectDeserializerIcal.deserialize_with_update): the detached occurrences it no longer holds are
        deleted, but the ones an attendee excludes from the series, which it declines (RFC 6638 section 3.2.2.3), then
        the series and each of its occurrences are updated, a new one as "this occurrence". The calendar module writes
        only what changed, and takes from an attendee only what an attendee may change, or what its client keeps (see
        _client_keeps_attendee_changes), on each component, once given back what the client of an attendee rewrites
        (see _object_deserializer). Its floating dates are read in the time zone of the event replaced.
        When the server schedules (see schedules), the iMIP messages are sent as by the REST
        API: the CANCEL of an occurrence deleted and the REPLY of a new answer of the user, or the COUNTER of a new time
        it proposes, by component, and for a new
        revision of an event the user organizes, or files it no longer cites removed (see _files_left_out), the whole
        object once written, in one REQUEST per attendee with the files left.

        :param calendar_name: The name of the calendar in the path
        :type calendar_name: str
        :param object_name: The name of the event in the path
        :type object_name: str
        :param body: The VCALENDAR of the event
        :type body: str
        :param keep_answers: Whether the client writes on the version of its schedule tag: the answers of the other
            attendees the server applied since are kept (see ModuleCalendar.keep_answers), as they always are on
            the copy of an attendee
        :type keep_answers: bool
        :raises RequestException: the errors of the deserializer, of CalEvent.validate for the components of their
            organizer or of _require_owner_organizer, before anything is written, or of the calendar module
        :raises BugException: for an event not found in the request
        """
        stored: list[CalEvent] = self._found_events(calendar_name=calendar_name, object_name=object_name)
        calendar: CalCalendar = self._require_calendar(calendar_name)
        calendar_user: CalendarUser = self._calendar_user_for(calendar)
        deserializer: CalObjectDeserializerIcal = self._object_deserializer(
            default_timezone=stored[0].timezone, calendar_user=calendar_user
        )
        events: list[CalEvent] = deserializer.deserialize_with_update(stored, body)
        # An attendee never changes the answers of the others: its copy keeps the ones the server recorded, whatever the
        # version its client read, as Thunderbird overwriting its copy after a 412
        if keep_answers or (events[0].organizer is not None and not calendar_user.organizes(events[0])):
            self.module.keep_answers(calendar_user=calendar_user, stored=stored, events=events)
        # The calendar module writes each component in turn: the ones of their organizer are checked before the first
        # write. The attendee of an invitation received by mail answers it whatever its content; the changes its
        # client keeps in its copy are checked by the module as each component is written
        for event in events:
            if event.organizer is None or calendar_user.organizes(event):
                event.validate()
        InterfaceDavCalendar._require_owner_organizer(calendar_user=calendar_user, events=events)
        if events[0].component_type == ComponentType.TASK:
            self.module.update_task(calendar_user, events[0].require_key, events[0])
        else:
            # Read before the writes: the calendar module resolves what the components cite
            left_out: list[CalEventFile] = InterfaceDavCalendar._files_left_out(
                calendar_user=calendar_user, stored=stored, events=events
            )
            # By row: a series moved names its detached occurrences at their slots moved as much
            kept: set[str | None] = {event.key for event in events}
            for occurrence in stored:
                if occurrence.recurrence_id is None or occurrence.key in kept:
                    continue
                # An attendee who removes an occurrence and excludes it from the series received declines it (RFC 6638
                # section 3.2.2.3), as an occurrence not detached (see ModuleCalendar.update_event)
                if (
                    events[0].recurrence_id is None
                    and occurrence.recurrence_id in events[0].recurrence_exceptions
                    and occurrence.organizer is not None
                    and not calendar_user.organizes(occurrence)
                ):
                    declined: CalEvent = self.module.set_attendance_status(
                        calendar_user=calendar_user,
                        event_key=occurrence.require_key,
                        status=AttendeeStatus.DECLINED,
                        sequence=occurrence.sequence,
                    )
                    self._send(
                        self._reply(calendar_user=calendar_user, stored=occurrence, written=declined)
                    )
                    continue
                cancelled: CalEvent | None = self.module.delete_event(
                    calendar_user=calendar_user, event_key=occurrence.require_key
                )
                self._send(None if cancelled is None else self.module.build_imip_cancel(cancelled))
            by_key: dict[str | None, CalEvent] = {component.key: component for component in stored}
            organizer: CalOrganizer = CalOrganizer(email=calendar_user.owner.mail)
            # Files removed or a new revision: the whole object goes once written, its files removed
            revised: bool = bool(left_out)
            # The components the organizer wrote, with the ones they replace, for the attendees taken off
            removals: list[tuple[CalEvent, CalEvent]] = []
            for event in events:
                written: CalEvent = self.module.update_event(
                    calendar_user=calendar_user,
                    event_key=event.require_key,
                    event_update=event,
                    organizer=organizer,
                    keep_attendee_changes=self._client_keeps_attendee_changes(),
                    # A client gives the time of each occurrence it keeps: a series it moves moves only their slots
                    keep_occurrence_times=True,
                )
                # A new occurrence, written on the row of its series, is compared with it
                previous: CalEvent = by_key.get(event.key, stored[0])
                if not calendar_user.organizes(written):
                    self._send(
                        self._reply(calendar_user=calendar_user, stored=previous, written=written)
                    )
                    continue
                removals.append((previous, written))
                if written.sequence > previous.sequence:
                    # A client sends its whole object back on any change: a REQUEST for a new revision only
                    revised = True
            # The attendees taken off are told, once each with every component they were taken off (RFC 6638 section
            # 3.2.1.2)
            for message in self.module.build_imip_removal_cancels(removals):
                self._send(message)
            for file in left_out:
                self.module.delete_event_file(
                    calendar_user=calendar_user, event_key=stored[0].require_key, file_key=file.key
                )
            if revised:
                # One REQUEST per attendee, with the whole object and its files (RFC 8607 section 3.12.6)
                for message in self.module.build_imip_requests(
                    calendar_user, stored[0].require_key, self._calendar_settings
                ):
                    self._send(message)
        del self._events_by_name[(calendar_name, object_name)]

    def delete_event(self, calendar_name: str, object_name: str, reply: bool = True) -> None:
        """
        Delete an event found in the request (see get_event), with all its components: the master of a series, which
        takes its detached occurrences along, a task, or each occurrence of an invitation to some occurrences only.
        The calendar module propagates the deletion to the copies of the attendees when the user organizes the
        event, but for one its client moves to another calendar of the user (see CalendarSources.reaches_copies),
        which is neither cancelled nor declined. An invitation the user deletes is declined first (RFC 6638 section
        3.2.2.4), as an answer written by PUT: the organizer reads it on its event, as Outlook declines an invitation by
        removing it. When the server schedules (see schedules), it sends the CANCEL of an event the user organizes, else
        the REPLY declining the invitation.
        Neither the answer nor the REPLY when the client asks for no reply, nor the REPLY for a client that sends it
        itself (see _client_sends_its_replies).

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
        calendar: CalCalendar = self._require_calendar(calendar_name)
        calendar_user: CalendarUser = self._calendar_user_for(calendar)
        # A delegate not allowed to delete answers nothing: its deletion is refused below
        declines: bool = reply and (calendar.permissions is None or calendar.permissions.can_delete)
        # The components of a task are all deleted with its first one; the master of an event comes first
        if events[0].component_type == ComponentType.TASK:
            self.module.delete_task(calendar_user, events[0].require_key)
        else:
            for event in events[:1] if events[0].recurrence_id is None else events:
                refused: bool = (
                    declines
                    and self.module.declined_by_removal(calendar_user=calendar_user, event=event)
                    and not self._decline(calendar_user=calendar_user, event=event)
                )
                cancelled: CalEvent | None = self.module.delete_event(calendar_user, event.require_key)
                if cancelled is not None:
                    self._send(self.module.build_imip_cancel(cancelled))
                # An event the user organizes, moved by its client to another of its calendars, is neither cancelled
                # nor declined; a delegate not allowed to answer deletes it without declining it
                elif reply and not refused and not (
                    calendar_user.organizes(event) or self._client_sends_its_replies()
                ):
                    self._send(self.module.build_imip_decline(event, calendar_user))
        del self._events_by_name[(calendar_name, object_name)]

    def _decline(self, calendar_user: CalendarUser, event: CalEvent) -> bool:
        """Record the answer declining an invitation the user removes, as an answer written by PUT. False for a
        delegate allowed to delete the event but not to answer for its owner, which deletes it without answering."""
        try:
            self.module.set_attendance_status(
                calendar_user=calendar_user,
                event_key=event.require_key,
                status=AttendeeStatus.DECLINED,
                sequence=event.sequence,
            )
        except RequestException as ex:
            if ex.error is not err.ERROR_CALENDAR_ACCESS_DENIED:
                raise
            return False
        return True

    def _client_keeps_attendee_changes(self) -> bool:
        """Return whether the client keeps in the copy of an attendee the changes its user makes to the content of the
        organizer: the calendar module then writes them instead of refusing them (see ModuleCalendar.update_event).
        False for a client of the RFCs, refused with 403 (RFC 6638 section 3.2.4.4)."""
        return False

    def _shown(self, events: list[CalEvent]) -> list[CalEvent]:
        """Return the components of an event as its client is shown them, as stored for a client reading the iCalendar
        of the RFCs: the subclass of a client that shows some of them otherwise overrides this, its object deserializer
        giving them back (see CalObjectDeserializerIcal._give_back_shown)."""
        return events

    def _object_deserializer_class(self) -> type[CalObjectDeserializerIcal]:
        """Return the class that reads the objects the client writes: the one of the iCalendar of the RFCs, which gives
        back nothing to the copy of an attendee. The subclass of a vendor whose client rewrites it overrides this."""
        return CalObjectDeserializerIcal

    # pylint: disable-next=unused-argument
    def _accepted_without_being_kept(self, name: DavName) -> bool:
        """Return whether a property a PROPPATCH sets on a calendar shared with the user is accepted without being kept:
        none from a client of the RFCs. The subclass of a vendor whose client writes one on every calendar at each
        synchronization overrides this."""
        return False

    def answers_by_creation(self, calendar_name: str, object_name: str) -> bool:
        """Return whether the client answers an invitation by creating again its copy the server delivered to the
        calendar: False for a client of the RFCs, which reads the copy there before answering it."""
        return False

    def _client_sends_its_replies(self) -> bool:
        """Return whether the client sends the answers of its user by mail itself, even when it removes an invitation:
        the server then sends none for it. False for a client of the RFCs, which leaves the scheduling to the server."""
        return False

    def _object_deserializer(self, default_timezone: str, calendar_user: CalendarUser) -> CalObjectDeserializerIcal:
        """Return the reader of an object the client of the request writes: the class of its vendor, which gives back to
        the copy of an attendee what this client rewrites, or the generic one.

        :param default_timezone: The time zone of the floating dates, the one of the event replaced
        :type default_timezone: str
        :param calendar_user: The user writing the object and the owner of its calendar
        :type calendar_user: CalendarUser
        :return: The reader of the object
        :rtype: CalObjectDeserializerIcal
        """
        return self._object_deserializer_class()(
            CalEventsDeserializerIcal(CalEventDeserializerIcal(default_timezone=default_timezone)),
            calendar_user=calendar_user,
        )

    @staticmethod
    def _require_owner_organizer(calendar_user: CalendarUser, events: list[CalEvent]) -> None:
        """Refuse an object the user organizes in a calendar shared with it: only an address of the owner of a calendar
        organizes a scheduling object of it (RFC 6638 section 3.1). A client of the user sets the user as organizer of
        the invitations it sends, whatever the calendar.

        :raises RequestException: ERROR_DAV_ORGANIZER_NOT_OWNER for a component organized by the user and not by the
            owner of the calendar
        """
        for event in events:
            if event.is_organized_by(calendar_user.user.mail) and not event.is_organized_by(calendar_user.owner.mail):
                raise RequestException(error=err.ERROR_DAV_ORGANIZER_NOT_OWNER)

    def _reply(self, calendar_user: CalendarUser, stored: CalEvent, written: CalEvent) -> ImipMessage | None:
        """Return the message of a component of an invitation written in a calendar: the COUNTER of a start the user
        proposes, which carries its answer, else the REPLY when the answer of the user changed from the one it
        replaced."""
        mail: str = calendar_user.owner.mail
        proposed: datetime | None = written.proposed_start_for(mail)
        if proposed is not None and proposed != stored.proposed_start_for(mail):
            return self.module.build_imip_counter(written, calendar_user)
        if written.attendance_status_for(mail) == stored.attendance_status_for(mail):
            return None
        return self.module.build_imip_reply(written, calendar_user)

    def _changes_more_than_name(self, calendar: CalCalendar, props: DavProps, name: DavName) -> bool:
        """True when a property of a PROPPATCH, applied alone, changes a calendar shared with the user beyond its
        name (see update_calendar)."""
        single: DavProps = (
            DavProps(values={name: props.values[name]}) if name in props.values else DavProps(removed=frozenset({name}))
        )
        changed: CalCalendar = self._calendar_deserializer.deserialize_with_update(calendar, single)
        return replace(changed, name=calendar.name) != calendar

    def _remove_folder_subs_keys(self, uids: Iterable[str], key: str) -> None:
        """Unsubscribe the given users from a calendar they lost access to (folders.CALENDAR.SUBS).

        Best-effort: the share is already gone, and a subscription without its share grants nothing.
        The "anyone" pseudo-user has no folders, and a user who never logged in has no profile yet.
        """
        for uid in uids:
            if uid == cs.ANYONE_TO_USER:
                continue
            try:
                self._user_module.remove_folder_key(uid=uid, folder_type="CALENDAR", key=key, owner_key="SUBS")
            except RequestException as ex:
                logger_dav.warning("Could not unsubscribe user %s from calendar %s: %s", uid, key, ex)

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

    @staticmethod
    def _files_left_out(
        calendar_user: CalendarUser, stored: list[CalEvent], events: list[CalEvent]
    ) -> list[CalEventFile]:
        """Return the files of an event the user organizes that its series, or its only component, about to be written
        cites no longer, by MANAGED-ID nor by their URL: Apple Calendar and Thunderbird remove a file that way (RFC 8607
        section 3.9). A file belongs to the series, whose occurrences take it: an occurrence written without it removes
        nothing, and one still citing it keeps nothing the series no longer cites."""
        series: CalEvent = stored[0]
        written: CalEvent = events[0]
        if written.recurrence_id is not None:
            return []
        if series.organizer is not None and not calendar_user.organizes(series):
            return []
        cited: set[str] = {file.key for file in written.files_cited}
        cited |= {
            urlsplit(attachment.url).path.rstrip("/").rsplit("/", 1)[-1]
            for attachment in written.attachments
            if attachment.url
        }
        return [file for file in series.files if file.key not in cited]
