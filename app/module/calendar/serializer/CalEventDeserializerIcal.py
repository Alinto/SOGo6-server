from __future__ import annotations

import base64
from datetime import date, datetime, timedelta, timezone
from typing import Any, NamedTuple

from icalendar import Calendar, Parameters, vDatetime
from icalendar.timezone.windows_to_olson import WINDOWS_TO_OLSON

from app.module.calendar.CalendarConst import EXTRA_PROPERTIES_PREFIXES
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.serializer.IcalConst import (
    ALARM_WRITTEN_PROPS,
    COMP_VALARM,
    COMP_VEVENT,
    COMP_VTODO,
    EVENT_MAPPED_PROPS,
    PROPOSED_NEW_TIME_PARAM,
)
from app.module.calendar.serializer.ParserIcal import ParserIcal
from app.module.calendar.model.CalAttachment import CalAttachment
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalEventFile import CalEventFile
from app.module.calendar.model.CalEventRelation import CalEventRelation
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
from app.module.calendar.model.CalReminder import CalReminder
from app.module.calendar.model.enums.AttendeeRole import AttendeeRole
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.CalUserType import CalUserType
from app.module.calendar.model.enums.EventStatus import EventStatus
from app.module.calendar.model.enums.EventVisibility import EventVisibility
from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.module.calendar.model.enums.RelationType import RelationType
from app.module.calendar.model.enums.ReminderMethod import ReminderMethod
from app.module.calendar.model.enums.ScheduleAgent import ScheduleAgent
from app.module.calendar.model.enums.ShowAs import ShowAs
from app.module.calendar.serializer.CalEventDeserializer import CalEventDeserializer
from app.module.calendar.serializer.CalEventFileDeserializerIcal import CalEventFileDeserializerIcal
from app.utils.datetime.DateTimeUtils import anchor_to_utc, iana_tz_names, to_utc
from app.utils.errors import ERROR_CALENDAR_ICS_PARSE_FAILED
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_calendar

# Module-level mapping tables - built once, reused on every call.

_FREQ_MAP: dict[str, RecurrenceFrequency] = {
    "SECONDLY": RecurrenceFrequency.SECONDLY,
    "MINUTELY": RecurrenceFrequency.MINUTELY,
    "HOURLY": RecurrenceFrequency.HOURLY,
    "DAILY": RecurrenceFrequency.DAILY,
    "WEEKLY": RecurrenceFrequency.WEEKLY,
    "MONTHLY": RecurrenceFrequency.MONTHLY,
    "YEARLY": RecurrenceFrequency.YEARLY,
}

_ROLE_MAP: dict[str, AttendeeRole] = {
    "CHAIR": AttendeeRole.CHAIR,
    "REQ-PARTICIPANT": AttendeeRole.REQUIRED,
    "OPT-PARTICIPANT": AttendeeRole.OPTIONAL,
    "NON-PARTICIPANT": AttendeeRole.NON_PARTICIPANT,
}

_PARTSTAT_MAP: dict[str, AttendeeStatus] = {
    "NEEDS-ACTION": AttendeeStatus.NEEDS_ACTION,
    "ACCEPTED": AttendeeStatus.ACCEPTED,
    "DECLINED": AttendeeStatus.DECLINED,
    "TENTATIVE": AttendeeStatus.TENTATIVE,
    "DELEGATED": AttendeeStatus.DELEGATED,
}

_CUTYPE_MAP: dict[str, CalUserType] = {
    "INDIVIDUAL": CalUserType.INDIVIDUAL,
    "GROUP": CalUserType.GROUP,
    "RESOURCE": CalUserType.RESOURCE,
    "ROOM": CalUserType.ROOM,
    "UNKNOWN": CalUserType.UNKNOWN,
}

# SCHEDULE-AGENT (RFC 6638 section 7.1): absent, the server schedules; a value it does not know is read as NONE
_SCHEDULE_AGENT_MAP: dict[str, ScheduleAgent] = {
    "SERVER": ScheduleAgent.SERVER,
    "CLIENT": ScheduleAgent.CLIENT,
    "NONE": ScheduleAgent.NONE,
}

_STATUS_MAP: dict[str, EventStatus] = {
    # VEVENT statuses (RFC 5545 §3.8.1.11)
    "CONFIRMED": EventStatus.CONFIRMED,
    "TENTATIVE": EventStatus.TENTATIVE,
    "CANCELLED": EventStatus.CANCELLED,
    # VTODO statuses (RFC 5545 §3.8.1.11)
    "NEEDS-ACTION": EventStatus.NEEDS_ACTION,
    "IN-PROCESS": EventStatus.IN_PROCESS,
    "COMPLETED": EventStatus.COMPLETED,
}

_CLASS_MAP: dict[str, EventVisibility] = {
    "PUBLIC": EventVisibility.PUBLIC,
    "PRIVATE": EventVisibility.PRIVATE,
    "CONFIDENTIAL": EventVisibility.CONFIDENTIAL,
}

_RELTYPE_MAP: dict[str, RelationType] = {
    "PARENT": RelationType.PARENT,
    "CHILD": RelationType.CHILD,
    "SIBLING": RelationType.SIBLING,
}

_MS_BUSYSTATUS_MAP: dict[str, ShowAs] = {
    "FREE": ShowAs.FREE,
    "BUSY": ShowAs.BUSY,
    "TENTATIVE": ShowAs.TENTATIVE,
    "OOF": ShowAs.OUT_OF_OFFICE,
}

_ALARM_ACTION_MAP: dict[str, ReminderMethod] = {
    "DISPLAY": ReminderMethod.POPUP,
    "EMAIL": ReminderMethod.EMAIL,
    "NONE": ReminderMethod.NONE,
    # AUDIO has no direct equivalent; treat as POPUP.
    "AUDIO": ReminderMethod.POPUP,
}

_EMPTY_START = datetime(1970, 1, 1, tzinfo=timezone.utc)


class _TextFields(NamedTuple):
    """Scalar text properties extracted from a VEVENT block."""

    uid: str
    title: str
    description: str | None
    location: str | None
    url: str | None
    sequence: int


class _ParticipantFields(NamedTuple):
    """Participant and list properties extracted from a VEVENT block."""

    organizer: CalOrganizer | None
    attendees: list[CalAttendee]
    attachments: list[CalAttachment]
    files_cited: list[CalEventFile]
    categories: list[str]
    related_to: list[CalEventRelation]
    extra_properties: dict[str, str]
    uid_parent_split: str | None


class _RecurrenceFields(NamedTuple):
    """Recurrence properties extracted from RRULE/RDATE/EXDATE/RECURRENCE-ID."""

    rule: CalRecurrenceRule | None
    exceptions: list[datetime]
    recurrence_id: datetime | None


class CalEventDeserializerIcal(CalEventDeserializer[str]):
    """
    Deserializes iCalendar format (RFC 5545) into calendar events.
    Uses the icalendar library for parsing.

    Architecture note - unlike the Dict deserializer, sub-objects are parsed inline here rather
    than split into dedicated per-sub-object deserializers. This mirrors the serializer side: the
    iCalendar format does not decompose symmetrically (no standalone conference parser - the
    X-CONFERENCE-* properties fall into extra_properties; RELATED-TO carries event-level
    X-SOGO-SPLIT-FROM handling), and the RFC 5545 mapping tables plus the icalendar dependency
    (confined to *Ical.py) stay cohesive in one place. Extracting only the few sub-objects that
    would decompose cleanly (organizer/attendee/rrule) would leave a less consistent layout than
    one cohesive format deserializer. The files an ATTACH cites by MANAGED-ID are the exception:
    CalEventFileDeserializerIcal reads them, as CalEventFileSerializerIcal writes them. Such an
    ATTACH stays a link too: the file of another server is only that.
    """

    def __init__(self, default_timezone: str | None = None) -> None:
        """``default_timezone`` is the time zone of an event whose DTSTART names none: its floating dates are read in
        it (RFC 5545 section 3.3.5). Without it, such an event is in UTC, and every floating date is read in UTC."""
        self._default_timezone: str | None = default_timezone
        self._file_deserializer: CalEventFileDeserializerIcal = CalEventFileDeserializerIcal()

    # Public interface

    def deserialize(self, text: str) -> CalEvent:  # pylint: disable=arguments-renamed
        """Parse an iCalendar text and return the first VEVENT or VTODO found."""
        vevents = self.iter_vevents(text)
        if vevents:
            return self._build_cal_event(vevents[0])
        vtodos = self.iter_vtodos(text)
        if vtodos:
            return self._build_cal_todo(vtodos[0])
        raise RequestException(error=ERROR_CALENDAR_ICS_PARSE_FAILED)

    def iter_vevents(self, text: str) -> list[Any]:
        """Parse a VCALENDAR string and return the raw VEVENT components."""
        try:
            cal: Calendar = ParserIcal.parse(text)
        except Exception as exc:  # pylint: disable=broad-except
            logger_calendar.exception("Failed to parse VCALENDAR")
            raise RequestException(error=ERROR_CALENDAR_ICS_PARSE_FAILED) from exc
        return [comp for comp in cal.walk() if comp.name == COMP_VEVENT]

    def iter_vtodos(self, text: str) -> list[Any]:
        """Parse a VCALENDAR string and return the raw VTODO components."""
        try:
            cal: Calendar = ParserIcal.parse(text)
        except Exception as exc:  # pylint: disable=broad-except
            logger_calendar.exception("Failed to parse VCALENDAR")
            raise RequestException(error=ERROR_CALENDAR_ICS_PARSE_FAILED) from exc
        return [comp for comp in cal.walk() if comp.name == COMP_VTODO]

    def deserialize_vevent(self, component: Any) -> CalEvent:
        """Deserialize a pre-parsed VEVENT component into a CalEvent."""
        return self._build_cal_event(component)

    def deserialize_vtodo(self, component: Any) -> CalEvent:
        """Deserialize a pre-parsed VTODO component into a CalEvent."""
        return self._build_cal_todo(component)

    # Component navigation

    # Property access helpers

    def _get_multi(self, component: Any, name: str) -> list[Any]:
        """Return all values of a possibly-repeated property as a list."""
        val = component.get(name)
        if val is None:
            return []
        return val if isinstance(val, list) else [val]

    def _get_str(self, component: Any, name: str, default: str = "") -> str:
        """Return a TEXT property as an unescaped Python string."""
        val = component.get(name)
        return str(val) if val is not None else default

    @staticmethod
    def _strip_mailto(value: str) -> str:
        """Remove the mailto: URI scheme prefix from a cal-address value."""
        if value.lower().startswith("mailto:"):
            return value[7:]
        return value

    @staticmethod
    def _extract_priority(component: Any) -> int:
        """Return PRIORITY as an int in the RFC 5545 §3.8.1.9 range [0, 9].

        0 means undefined; 1 is highest, 9 lowest. Out-of-range values from third-party
        producers are clamped instead of propagating non-compliant data into the model.
        """
        val = component.get("priority")
        if val is None:
            return 0
        return max(0, min(9, int(str(val))))

    def _parse_dt_prop(self, component: Any, name: str) -> tuple[datetime | None, bool, str | None]:
        """
        Parse a date/time property.
        Returns (utc_datetime, all_day, tzid_string).
        all_day is True when the property carries a DATE (not DATE-TIME) value.
        """
        prop = component.get(name)
        if prop is None:
            return None, False, None
        dt = prop.dt
        tzid: str | None = CalEventDeserializerIcal._iana_timezone(prop.params.get("TZID"))
        all_day = isinstance(dt, date) and not isinstance(dt, datetime)
        return anchor_to_utc(dt, self._floating_timezone(component)), all_day, tzid

    @staticmethod
    def _iana_timezone(tzid: str | None) -> str | None:
        """Return the IANA name of the TZID of a date, in which its series is computed and its floating dates read: the
        one of a Windows time zone, as Outlook and Exchange name them ("Romance Standard Time" for Europe/Paris), by the
        table of the library (CLDR). Another TZID is kept, an IANA one included: UTC stays UTC, which Windows names
        Etc/UTC."""
        if tzid is None or tzid in iana_tz_names():
            return tzid
        return WINDOWS_TO_OLSON.get(tzid, tzid)

    @staticmethod
    def _parse_utc_prop(component: Any, name: str) -> datetime | None:
        """Parse a property whose value is in UTC (DTSTAMP, CREATED, LAST-MODIFIED, COMPLETED: RFC 5545 sections
        3.8.7 and 3.8.2.1). A floating value is read in UTC, never in the default time zone."""
        prop: Any = component.get(name)
        return to_utc(prop.dt) if prop is not None else None

    def _floating_timezone(self, component: Any) -> str | None:
        """Return the time zone in which the floating dates of a component are read: the one of its DTSTART, else the
        default one. None, for UTC, without default time zone."""
        if self._default_timezone is None:
            return None
        dtstart: Any = component.get("dtstart")
        tzid: str | None = (
            CalEventDeserializerIcal._iana_timezone(dtstart.params.get("TZID")) if dtstart is not None else None
        )
        return tzid or self._default_timezone

    # Field extractors

    def _extract_text_fields(self, vevent: Any) -> _TextFields:
        """
        Extract scalar text properties: UID, SUMMARY, DESCRIPTION, LOCATION,
        URL, and SEQUENCE.
        """
        seq_val = vevent.get("sequence")
        seq = int(str(seq_val)) if seq_val is not None else 0

        url_val = vevent.get("url")
        url = str(url_val).strip() if url_val is not None else None

        desc_val = vevent.get("description")
        loc_val = vevent.get("location")

        return _TextFields(
            uid=self._get_str(vevent, "uid"),
            title=self._get_str(vevent, "summary"),
            description=str(desc_val) if desc_val is not None else None,
            location=str(loc_val) if loc_val is not None else None,
            url=url,
            sequence=seq,
        )

    def _extract_dates(self, vevent: Any) -> tuple[datetime, datetime, bool, str]:
        """
        Extract DTSTART, DTEND / DURATION.
        Returns (date_start_utc, date_end_utc, all_day, timezone_str).
        """
        date_start, all_day, tzid = self._parse_dt_prop(vevent, "dtstart")
        if date_start is None:
            date_start, all_day, tzid = _EMPTY_START, False, None

        timezone_str = self._timezone(component=vevent, tzid=tzid)

        date_end, _, _ = self._parse_dt_prop(vevent, "dtend")
        if date_end is None:
            duration_prop = vevent.get("duration")
            if duration_prop is not None:
                delta: timedelta = duration_prop.dt
                date_end = date_start + delta
            else:
                date_end = date_start

        return date_start, date_end, all_day, timezone_str

    def _extract_dates_todo(self, vtodo: Any) -> tuple[datetime, datetime | None, bool, str]:
        """Extract DTSTART and DUE / DURATION for a VTODO component.

        DUE is the VTODO equivalent of DTEND, None for a task without due date. DTSTART is optional for VTODO (RFC 5545
        §3.6.2) but a start is always stored: as in CalTaskDeserializerDict, it is then the due date, else the creation
        of the task.
        """
        date_start, all_day, tzid = self._parse_dt_prop(vtodo, "dtstart")
        date_due, due_all_day, due_tzid = self._parse_dt_prop(vtodo, "due")
        if date_start is None:
            created_at, _, _ = self._extract_timestamps(vtodo)
            date_start, all_day, tzid = date_due or created_at or _EMPTY_START, due_all_day, due_tzid

        duration_prop: Any = vtodo.get("duration")
        if date_due is None and duration_prop is not None:
            date_due = date_start + duration_prop.dt

        return date_start, date_due, all_day, self._timezone(component=vtodo, tzid=tzid)

    def _timezone(self, component: Any, tzid: str | None) -> str:
        """Return the time zone of a component, the one of the TZID of its start. Without TZID, UTC for a series
        starting at a UTC time, which is computed in UTC (RFC 5545 section 3.3.10), else the default time zone, in which
        its floating dates are read and its dates shown."""
        if tzid is not None:
            return tzid
        dtstart: Any = component.get("dtstart")
        utc_start: bool = dtstart is not None and isinstance(dtstart.dt, datetime) and dtstart.dt.tzinfo is not None
        if utc_start and (component.get("rrule") is not None or component.get("rdate") is not None):
            return "UTC"
        return self._default_timezone or "UTC"

    def _extract_status_fields(
        self,
        vevent: Any,
        default_status: EventStatus = EventStatus.CONFIRMED,
    ) -> tuple[EventStatus, EventVisibility, ShowAs]:
        """
        Extract STATUS, CLASS, TRANSP and Microsoft CDO extension.
        Returns (status, visibility, show_as).
        """
        status = _STATUS_MAP.get(self._get_str(vevent, "status", "").upper(), default_status)
        # RFC 5545 section 3.8.1.3: a class not recognized is treated as PRIVATE, none as PUBLIC
        visibility = _CLASS_MAP.get(self._get_str(vevent, "class", "PUBLIC").upper(), EventVisibility.PRIVATE)

        show_as = ShowAs.BUSY
        if self._get_str(vevent, "transp", "").upper() == "TRANSPARENT":
            show_as = ShowAs.FREE

        ms_status = self._get_str(vevent, "x-microsoft-cdo-busystatus", "").upper()
        if ms_status:
            show_as = _MS_BUSYSTATUS_MAP.get(ms_status, show_as)

        return status, visibility, show_as

    def _extract_categories(self, vevent: Any) -> list[str]:
        """Extract CATEGORIES into a flat list of strings."""
        cats_raw = self._get_multi(vevent, "categories")
        categories: list[str] = []
        for cat_prop in cats_raw:
            if hasattr(cat_prop, "cats"):
                categories.extend(str(c) for c in cat_prop.cats)
            else:
                categories.append(str(cat_prop))
        return categories

    def _extract_timestamps(self, vevent: Any) -> tuple[datetime | None, datetime | None, datetime | None]:
        """
        Extract CREATED / DTSTAMP and LAST-MODIFIED.
        Returns (created_at, updated_at, dtstamp).
        DTSTAMP is used as fallback for created_at when CREATED is absent, and is also returned on
        its own: in a scheduling message it stamps the emission time, which orders successive
        replies from one attendee (RFC 5546 sec 2.1.5).
        """
        dtstamp: datetime | None = self._parse_utc_prop(vevent, "dtstamp")
        created_at: datetime | None = self._parse_utc_prop(vevent, "created")
        if created_at is None:
            created_at = dtstamp

        updated_at: datetime | None = self._parse_utc_prop(vevent, "last-modified")
        return created_at, updated_at, dtstamp

    def _extract_color(self, vevent: Any) -> str | None:
        """Extract color from COLOR (RFC 7986) or X-APPLE-CALENDAR-COLOR."""
        color = vevent.get("color")
        if color is not None:
            return str(color).strip()
        apple = vevent.get("x-apple-calendar-color")
        if apple is not None:
            return str(apple).strip()
        return None

    def _extract_recurrence(self, vevent: Any) -> _RecurrenceFields:
        """Extract RRULE, RDATE, EXDATE, and RECURRENCE-ID."""
        recurrence_rule: CalRecurrenceRule | None = None
        floating_timezone: str | None = self._floating_timezone(vevent)
        rrule_prop = vevent.get("rrule")
        if rrule_prop is not None:
            try:
                recurrence_rule = self._parse_rrule(rrule_prop, floating_timezone=floating_timezone)
            except (ValueError, KeyError) as exc:
                logger_calendar.warning("Could not parse RRULE: %s", exc)

        if recurrence_rule is not None:
            additional: list[datetime] = []
            for rdate_prop in self._get_multi(vevent, "rdate"):
                for dt_entry in getattr(rdate_prop, "dts", [rdate_prop]):
                    dt_val = getattr(dt_entry, "dt", dt_entry)
                    additional.append(anchor_to_utc(dt_val, floating_timezone))
            recurrence_rule.additional_dates = additional

        exceptions: list[datetime] = []
        for exdate_prop in self._get_multi(vevent, "exdate"):
            for dt_entry in getattr(exdate_prop, "dts", [exdate_prop]):
                dt_val = getattr(dt_entry, "dt", dt_entry)
                exceptions.append(anchor_to_utc(dt_val, floating_timezone))

        recurrence_id: datetime | None = None
        recid_dt, _, _ = self._parse_dt_prop(vevent, "recurrence-id")
        if recid_dt is not None:
            recurrence_id = recid_dt

        return _RecurrenceFields(recurrence_rule, exceptions, recurrence_id)

    def _extract_participant_fields(self, vevent: Any) -> _ParticipantFields:
        """
        Extract ORGANIZER, ATTENDEE, ATTACH, CATEGORIES, RELATED-TO,
        and the properties kept in extra_properties (see _extra_properties).
        """
        organizer: CalOrganizer | None = None
        # One ORGANIZER at most (RFC 5545 section 3.6.1): Thunderbird writes it a second time when it invites
        # someone to an event without attendees; the first is read
        org_props: list[Any] = self._get_multi(vevent, "organizer")
        if org_props:
            organizer = self._parse_organizer(org_props[0])

        related_to: list[CalEventRelation] = []
        uid_parent_split: str | None = None
        for rel_prop in self._get_multi(vevent, "related-to"):
            reltype = rel_prop.params.get("RELTYPE", "PARENT").upper()
            if reltype == "X-SOGO-SPLIT-FROM":
                # SOGo extension: this event was split from the series identified by this UID.
                uid_parent_split = str(rel_prop)
            else:
                related_to.append(CalEventRelation(
                    uid=str(rel_prop),
                    relation_type=_RELTYPE_MAP.get(reltype, RelationType.PARENT),
                ))

        attach_props: list[Any] = self._get_multi(vevent, "attach")
        return _ParticipantFields(
            organizer=organizer,
            attendees=[self._parse_attendee(p) for p in self._get_multi(vevent, "attendee")],
            attachments=[self._parse_attach(p) for p in attach_props if not self._is_cid_attach(p)],
            files_cited=[self._file_deserializer.deserialize(p) for p in attach_props if self._cites_file(p)],
            categories=self._extract_categories(vevent),
            related_to=related_to,
            extra_properties=self._extra_properties(vevent),
            uid_parent_split=uid_parent_split,
        )

    def _extra_properties(self, component: Any) -> dict[str, str]:
        """
        Return the properties of a VEVENT or a VTODO not read into the fields of the event (EVENT_MAPPED_PROPS), named
        by one of the prefixes of EXTRA_PROPERTIES_PREFIXES, or all of them without prefixes. The ones of its VALARM are
        not its own, nor the status of Outlook of an event that show_as gives.

        The key is the name of the property, followed by its parameters when it has some
        ("X-ALT-DESC;FMTTYPE=text/html"), the value is its value in iCalendar: CalEventSerializerIcal writes them back
        as received. A TZID is left out: the value stays as written, without its time zone. A property repeated
        with the same parameters is kept once.
        """
        # The status of Outlook of an event, when _MS_BUSYSTATUS_MAP knows it, is its show_as, which the serializer
        # writes
        status_mapped: bool = (
            component.name == COMP_VEVENT
            and self._get_str(component, "x-microsoft-cdo-busystatus").upper() in _MS_BUSYSTATUS_MAP
        )
        extra_properties: dict[str, str] = {}
        for name, value in component.items():
            named: bool = not EXTRA_PROPERTIES_PREFIXES or name.startswith(EXTRA_PROPERTIES_PREFIXES)
            if name in EVENT_MAPPED_PROPS or not named or (status_mapped and name == "X-MICROSOFT-CDO-BUSYSTATUS"):
                continue
            extra_properties.update(self._property_values(name=name, value=value))
        return extra_properties

    def _alarm_properties(self, alarm: Any) -> dict[str, str]:
        """Return the properties of a VALARM its reminder does not hold (ALARM_WRITTEN_PROPS), kept as _extra_properties
        keeps the ones of an event."""
        properties: dict[str, str] = {}
        for name, value in alarm.items():
            if name not in ALARM_WRITTEN_PROPS:
                properties.update(self._property_values(name=name, value=value))
        return properties

    def _property_values(self, name: str, value: Any) -> dict[str, str]:
        """Return the values of a property, repeated or not, by its name followed by its parameters but TZID, as
        _extra_properties keeps them."""
        values: dict[str, str] = {}
        for prop in value if isinstance(value, list) else [value]:
            params: Parameters = Parameters({key: val for key, val in prop.params.items() if key != "TZID"})
            head: str = f"{name};{self._ical_text(params.to_ical())}" if params else name
            values[head] = self._ical_text(prop.to_ical())
        return values

    @staticmethod
    def _ical_text(value: bytes | str) -> str:
        """Return a value written in iCalendar as text: the library writes some of them as bytes, others as text."""
        return value.decode("utf-8") if isinstance(value, bytes) else value

    # Component parsers

    def _parse_organizer(self, prop: Any) -> CalOrganizer:
        """Build a CalOrganizer from an ORGANIZER property (RFC 5545 §3.8.4.3)."""
        params = prop.params
        sent_by_raw = params.get("SENT-BY", "")
        return CalOrganizer(
            email=self._strip_mailto(str(prop)),
            name=params.get("CN") or None,
            sent_by=self._strip_mailto(sent_by_raw) if sent_by_raw else None,
            dir_ref=params.get("DIR") or None,
            schedule_agent=_SCHEDULE_AGENT_MAP.get(params.get("SCHEDULE-AGENT", "SERVER").upper(), ScheduleAgent.NONE),
            email_param=self._single(params.get("EMAIL")),
        )

    def _parse_attendee(self, prop: Any) -> CalAttendee:
        """Build a CalAttendee from an ATTENDEE property (RFC 5545 §3.8.4.1)."""
        params = prop.params
        delegated_from_raw = params.get("DELEGATED-FROM", "")
        delegated_to_raw = params.get("DELEGATED-TO", "")
        sent_by_raw = params.get("SENT-BY", "")
        return CalAttendee(
            email=self._strip_mailto(str(prop)),
            name=params.get("CN") or None,
            role=_ROLE_MAP.get(params.get("ROLE", "REQ-PARTICIPANT").upper(), AttendeeRole.REQUIRED),
            status=_PARTSTAT_MAP.get(params.get("PARTSTAT", "NEEDS-ACTION").upper(), AttendeeStatus.NEEDS_ACTION),
            rsvp=params.get("RSVP", "FALSE").upper() == "TRUE",
            cutype=_CUTYPE_MAP.get(params.get("CUTYPE", "INDIVIDUAL").upper(), CalUserType.INDIVIDUAL),
            delegated_from=self._strip_mailto(delegated_from_raw) if delegated_from_raw else None,
            delegated_to=self._strip_mailto(delegated_to_raw) if delegated_to_raw else None,
            sent_by=self._strip_mailto(sent_by_raw) if sent_by_raw else None,
            dir_ref=params.get("DIR") or None,
            schedule_agent=_SCHEDULE_AGENT_MAP.get(params.get("SCHEDULE-AGENT", "SERVER").upper(), ScheduleAgent.NONE),
            email_param=self._single(params.get("EMAIL")),
            cutype_explicit="CUTYPE" in params,
            proposed_date_start=self._proposed_start(self._single(params.get(PROPOSED_NEW_TIME_PARAM))),
        )

    @staticmethod
    def _proposed_start(value: str | None) -> datetime | None:
        """Return the start an attendee proposes, read from the parameter Apple Calendar writes on its line (see
        PROPOSED_NEW_TIME_PARAM): its DTSTART, a time in UTC. None without one, or for a value that is not one."""
        for part in (value or "").split(";"):
            name, _, text = part.partition(":")
            if name.strip().upper() != "DTSTART":
                continue
            try:
                start: datetime | date = vDatetime.from_ical(text.strip())
            except ValueError:
                return None
            return to_utc(start) if isinstance(start, datetime) and start.tzinfo is not None else None
        return None

    def _parse_attach(self, prop: Any) -> CalAttachment:
        """
        Build a CalAttachment from an ATTACH property (RFC 5545 §3.8.1.1).
        Supports both URI-based and inline Base64-encoded binary attachments.
        """
        params = prop.params
        mime_type: str | None = self._single(params.get("FMTTYPE"))

        if self._is_binary(prop):
            # The value as written, BASE64 (RFC 5545 section 3.2.7): a vBinary cannot be converted to bytes
            data: bytes = base64.b64decode(prop.to_ical())
            # The name of an inline file: FILENAME (RFC 8607 section 4.2), or the parameter Apple writes
            filename: str | None = self._single(params.get("FILENAME")) or self._single(params.get("X-APPLE-FILENAME"))
            return CalAttachment(data=data, mime_type=mime_type, filename=filename)

        return CalAttachment(url=str(prop), mime_type=mime_type)

    @staticmethod
    def _is_binary(prop: Any) -> bool:
        """Return whether an ATTACH property holds the bytes of a file (RFC 5545 section 3.8.1.1)."""
        return prop.params.get("ENCODING", "").upper() == "BASE64" or prop.params.get("VALUE", "").upper() == "BINARY"

    @staticmethod
    def _is_cid_attach(prop: Any) -> bool:
        """Return whether an ATTACH property has the value cid:<id>: the Content-ID of a part of the mail that carried
        the iCalendar (RFC 2392, RFC 6047 section 5.1), which no longer exists once the iCalendar is read. It is
        ignored."""
        return not CalEventDeserializerIcal._is_binary(prop) and str(prop).lower().startswith("cid:")

    @staticmethod
    def _cites_file(prop: Any) -> bool:
        """Return whether an ATTACH property cites a file by its MANAGED-ID (RFC 8607 section 4.1): the URL of a file
        a server stores, rather than the bytes of a file."""
        return bool(CalEventDeserializerIcal._single(prop.params.get("MANAGED-ID"))) and not (
            CalEventDeserializerIcal._is_binary(prop)
        )

    @staticmethod
    def _single(value: Any) -> str | None:
        """Return a parameter of one value, or None for one missing, empty or of several values (a list)."""
        return value if isinstance(value, str) and value else None

    def _parse_rrule(self, prop: Any, floating_timezone: str | None) -> CalRecurrenceRule | None:
        """
        Build a CalRecurrenceRule from an RRULE property (RFC 5545 §3.3.10).
        prop is a vRecur dict-like object, floating_timezone the time zone of a floating UNTIL.
        """
        freq_list = prop.get("FREQ", [])
        if not freq_list:
            return None
        freq = _FREQ_MAP.get(str(freq_list[0]).upper())
        if freq is None:
            return None

        count_list = prop.get("COUNT", [])
        count = int(str(count_list[0])) if count_list else None

        until_list = prop.get("UNTIL", [])
        until: datetime | None = None
        if until_list and isinstance(until_list[0], (datetime, date)):
            until = anchor_to_utc(until_list[0], floating_timezone)

        interval_list = prop.get("INTERVAL", [])
        interval = int(str(interval_list[0])) if interval_list else 1
        # Positive integers (RFC 5545 section 3.3.10): another INTERVAL would never move to the next occurrence
        if interval < 1 or (count is not None and count < 1):
            raise ValueError(f"INTERVAL and COUNT must be positive, got {interval} and {count}")

        wkst_list = prop.get("WKST", [])
        week_start = str(wkst_list[0]).upper() if wkst_list else "MO"

        def _int_list(key: str, first: int, last: int, signed: bool = False) -> list[int] | None:
            values: list[int] = [int(str(v)) for v in prop.get(key, [])]
            # The range of the part (RFC 5545 section 3.3.10), a signed value counting from the end
            if not all(first <= (abs(value) if signed else value) <= last for value in values):
                raise ValueError(f"{key} out of range: {values}")
            return values or None

        by_day = [str(d) for d in prop.get("BYDAY", [])] or None

        return CalRecurrenceRule(
            frequency=freq,
            interval=interval,
            until=until,
            count=count,
            by_day=by_day,
            by_month_day=_int_list("BYMONTHDAY", first=1, last=31, signed=True),
            by_month=_int_list("BYMONTH", first=1, last=12),
            by_year_day=_int_list("BYYEARDAY", first=1, last=366, signed=True),
            by_week_no=_int_list("BYWEEKNO", first=1, last=53, signed=True),
            by_set_pos=_int_list("BYSETPOS", first=1, last=366, signed=True),
            by_hour=_int_list("BYHOUR", first=0, last=23),
            by_minute=_int_list("BYMINUTE", first=0, last=59),
            # The second 60 of a leap second read as 59, dates having none (RFC 5545 section 3.3.5)
            by_second=list(
                dict.fromkeys(min(second, 59) for second in _int_list("BYSECOND", first=0, last=60) or [])
            ) or None,
            week_start=week_start,
        )

    def _parse_alarms(self, vevent: Any, date_start: datetime) -> list[CalReminder]:
        """Build CalReminder list from all VALARM sub-components, relative to the start of the event or the task."""
        reminders: list[CalReminder] = []
        for subcomp in vevent.subcomponents:
            if subcomp.name != COMP_VALARM:
                continue
            reminder: CalReminder | None = self._parse_valarm(subcomp, date_start=date_start)
            if reminder is not None:
                reminders.append(reminder)
        return reminders

    def _parse_valarm(self, alarm: Any, date_start: datetime) -> CalReminder | None:
        """
        Build a CalReminder from a VALARM sub-component (RFC 5545 §3.6.6): its TRIGGER as minutes before the start
        (date_start). A TRIGGER at a date (VALUE=DATE-TIME) is converted, a CalReminder being relative to the start;
        a TRIGGER of another type gives 0 minutes. RELATED=END is not read: the duration is taken from the start. An
        alarm that never fires (ACTION:NONE, RFC 9074) also keeps its TRIGGER at a date, written back as read.
        """
        action = self._get_str(alarm, "action", "DISPLAY").upper()
        method = _ALARM_ACTION_MAP.get(action, ReminderMethod.POPUP)

        trigger_prop = alarm.get("trigger")
        if trigger_prop is None:
            return None

        trigger_val = trigger_prop.dt
        minutes_before: int = 0
        trigger_at: datetime | None = None
        if isinstance(trigger_val, timedelta):
            minutes_before = int(-trigger_val.total_seconds() / 60)
        elif isinstance(trigger_val, date):
            minutes_before = int((date_start - to_utc(trigger_val)).total_seconds() / 60)
            if method == ReminderMethod.NONE and isinstance(trigger_val, datetime):
                trigger_at = to_utc(trigger_val)
        return CalReminder(
            method=method,
            minutes_before=minutes_before,
            extra_properties=self._alarm_properties(alarm),
            trigger_at=trigger_at,
        )

    # CalEvent assembler

    def _build_cal_event(self, vevent: Any) -> CalEvent:  # pylint: disable=too-many-locals
        """Assemble a CalEvent from a parsed VEVENT component, with its alarms."""
        text = self._extract_text_fields(vevent)
        date_start, date_end, all_day, timezone_str = self._extract_dates(vevent)
        alarms: list[CalReminder] = self._parse_alarms(vevent, date_start=date_start)
        status, visibility, show_as = self._extract_status_fields(vevent)
        recur = self._extract_recurrence(vevent)
        created_at, updated_at, dtstamp = self._extract_timestamps(vevent)
        parts = self._extract_participant_fields(vevent)
        return CalEvent(
            uid=text.uid,
            title=text.title,
            date_start=date_start,
            date_end=date_end,
            all_day=all_day,
            timezone=timezone_str,
            description=text.description,
            location=text.location,
            status=status,
            visibility=visibility,
            show_as=show_as,
            color=self._extract_color(vevent),
            sequence=text.sequence,
            priority=self._extract_priority(vevent),
            url=text.url,
            organizer=parts.organizer,
            attendees=parts.attendees,
            reminders=alarms,
            attachments=parts.attachments,
            files_cited=parts.files_cited,
            categories=parts.categories,
            related_to=parts.related_to,
            recurrence_rule=recur.rule,
            recurrence_exceptions=recur.exceptions,
            recurrence_id=recur.recurrence_id,
            extra_properties=parts.extra_properties,
            uid_parent_split=parts.uid_parent_split,
            created_at=created_at,
            dtstamp=dtstamp,
            updated_at=updated_at,
            component_type=ComponentType.EVENT,
        )

    def _build_cal_todo(self, vtodo: Any) -> CalEvent:  # pylint: disable=too-many-locals
        """Assemble a CalEvent from a parsed VTODO component, with its alarms."""
        text = self._extract_text_fields(vtodo)
        date_start, date_end, all_day, timezone_str = self._extract_dates_todo(vtodo)
        alarms: list[CalReminder] = self._parse_alarms(vtodo, date_start=date_start)
        status, visibility, show_as = self._extract_status_fields(vtodo, EventStatus.NEEDS_ACTION)
        recur = self._extract_recurrence(vtodo)
        created_at, updated_at, dtstamp = self._extract_timestamps(vtodo)
        parts = self._extract_participant_fields(vtodo)

        pct_val = vtodo.get("percent-complete")
        percent_complete = int(str(pct_val)) if pct_val is not None else None
        completed_at: datetime | None = self._parse_utc_prop(vtodo, "completed")
        # A task holds no time proposed: an attendee proposes one for an event only
        for attendee in parts.attendees:
            attendee.proposed_date_start = None

        return CalEvent(
            uid=text.uid,
            title=text.title,
            date_start=date_start,
            date_end=date_end,
            all_day=all_day,
            timezone=timezone_str,
            description=text.description,
            location=text.location,
            status=status,
            visibility=visibility,
            show_as=show_as,
            color=self._extract_color(vtodo),
            sequence=text.sequence,
            priority=self._extract_priority(vtodo),
            url=text.url,
            organizer=parts.organizer,
            attendees=parts.attendees,
            reminders=alarms,
            attachments=parts.attachments,
            files_cited=parts.files_cited,
            categories=parts.categories,
            related_to=parts.related_to,
            recurrence_rule=recur.rule,
            recurrence_exceptions=recur.exceptions,
            recurrence_id=recur.recurrence_id,
            extra_properties=parts.extra_properties,
            uid_parent_split=parts.uid_parent_split,
            created_at=created_at,
            dtstamp=dtstamp,
            updated_at=updated_at,
            component_type=ComponentType.TASK,
            percent_complete=percent_complete,
            completed_at=completed_at,
        )
