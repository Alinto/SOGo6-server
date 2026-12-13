from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from typing import TYPE_CHECKING

from icalendar import (
    Alarm,
    Calendar,
    Component,
    Event,
    Parameters,
    Todo,
    vBinary,
    vCalAddress,
    vDatetime,
    vRecur,
    vText,
)

from app.module.calendar.CalendarConst import EXTRA_PROPERTIES_PREFIXES
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.serializer.EnvelopeIcal import EnvelopeIcal
from app.module.calendar.serializer.IcalConst import ALARM_WRITTEN_PROPS, EVENT_MAPPED_PROPS, PROPOSED_NEW_TIME_PARAM
from app.module.calendar.model.CalAttachment import CalAttachment
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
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
from app.module.calendar.serializer.CalEventSerializer import CalEventSerializer
from app.utils.datetime.DateTimeUtils import to_utc
from app.utils.logger.logger import logger_calendar

if TYPE_CHECKING:
    from app.module.calendar.model.CalEvent import CalEvent

# Module-level reverse mapping tables - enum -> RFC 5545 string value.

_STATUS_OUT: dict[EventStatus, str] = {
    EventStatus.CONFIRMED: "CONFIRMED",
    EventStatus.TENTATIVE: "TENTATIVE",
    EventStatus.CANCELLED: "CANCELLED",
}

_CLASS_OUT: dict[EventVisibility, str] = {
    EventVisibility.PUBLIC: "PUBLIC",
    EventVisibility.PRIVATE: "PRIVATE",
    EventVisibility.CONFIDENTIAL: "CONFIDENTIAL",
}

_ROLE_OUT: dict[AttendeeRole, str] = {
    AttendeeRole.CHAIR: "CHAIR",
    AttendeeRole.REQUIRED: "REQ-PARTICIPANT",
    AttendeeRole.OPTIONAL: "OPT-PARTICIPANT",
    AttendeeRole.NON_PARTICIPANT: "NON-PARTICIPANT",
}

_PARTSTAT_OUT: dict[AttendeeStatus, str] = {
    AttendeeStatus.NEEDS_ACTION: "NEEDS-ACTION",
    AttendeeStatus.ACCEPTED: "ACCEPTED",
    AttendeeStatus.DECLINED: "DECLINED",
    AttendeeStatus.TENTATIVE: "TENTATIVE",
    AttendeeStatus.DELEGATED: "DELEGATED",
}

_CUTYPE_OUT: dict[CalUserType, str] = {
    CalUserType.INDIVIDUAL: "INDIVIDUAL",
    CalUserType.GROUP: "GROUP",
    CalUserType.RESOURCE: "RESOURCE",
    CalUserType.ROOM: "ROOM",
    CalUserType.UNKNOWN: "UNKNOWN",
}

_SCHEDULE_AGENT_OUT: dict[ScheduleAgent, str] = {
    ScheduleAgent.SERVER: "SERVER",
    ScheduleAgent.CLIENT: "CLIENT",
    ScheduleAgent.NONE: "NONE",
}

_FREQ_OUT: dict[RecurrenceFrequency, str] = {
    RecurrenceFrequency.SECONDLY: "SECONDLY",
    RecurrenceFrequency.MINUTELY: "MINUTELY",
    RecurrenceFrequency.HOURLY: "HOURLY",
    RecurrenceFrequency.DAILY: "DAILY",
    RecurrenceFrequency.WEEKLY: "WEEKLY",
    RecurrenceFrequency.MONTHLY: "MONTHLY",
    RecurrenceFrequency.YEARLY: "YEARLY",
}

_ACTION_OUT: dict[ReminderMethod, str] = {
    ReminderMethod.POPUP: "DISPLAY",
    ReminderMethod.EMAIL: "EMAIL",
    ReminderMethod.NONE: "NONE",
}

_STATUS_OUT_VTODO: dict[EventStatus, str] = {
    EventStatus.NEEDS_ACTION: "NEEDS-ACTION",
    EventStatus.IN_PROCESS: "IN-PROCESS",
    EventStatus.COMPLETED: "COMPLETED",
    EventStatus.CANCELLED: "CANCELLED",
}

_RELTYPE_OUT: dict[RelationType, str] = {
    RelationType.PARENT: "PARENT",
    RelationType.CHILD: "CHILD",
    RelationType.SIBLING: "SIBLING",
}

# Name of a property (RFC 5545 section 3.1): letters, digits and dashes
_PROPERTY_NAME: re.Pattern[str] = re.compile(r"[A-Za-z0-9-]+")


class CalEventSerializerIcal(CalEventSerializer[str]):
    """
    Serializes calendar events to iCalendar format (RFC 5545).
    Uses the icalendar library for encoding, folding, and escaping.

    Architecture note - unlike the Dict serializer, sub-objects are mapped inline here rather
    than split into dedicated per-sub-object serializers. The iCalendar format does not decompose
    cleanly: a VALARM cannot be built from a CalReminder alone (it needs the event title and the
    resolved EMAIL recipients), ATTACH and the X-CONFERENCE-* extension emit several coupled
    properties / an encode flag onto the parent component, and RELATED-TO carries event-level
    X-SOGO-SPLIT-FROM handling. Only organizer/attendee/rrule would extract cleanly, so a partial
    split would leave a less consistent layout than one cohesive format serializer. Keeping the
    RFC 5545 reverse-mapping tables and the icalendar dependency together here also honours the
    rule that icalendar stays confined to *Ical.py.
    """

    # Public interface

    def serialize(self, event: CalEvent) -> str:  # pylint: disable=arguments-renamed
        """Serialize a single CalEvent as a standalone VCALENDAR document (RFC 5545).

        The output uses CRLF line endings and 75-octet line folding. Serializing a whole
        calendar collection (with its calendar-level header) is CalCalendarSerializerIcal's job.
        """
        cal: Calendar = EnvelopeIcal.new_vcalendar()
        component = self.to_vtodo(event) if event.component_type == ComponentType.TASK else self.to_vevent(event)
        cal.add_component(component)
        return cal.to_ical().decode("utf-8")

    def to_vevent(self, event: CalEvent) -> Event:
        """Build a VEVENT component from a CalEvent without the VCALENDAR wrapper."""
        return self._build_vevent(event)

    def to_vtodo(self, event: CalEvent) -> Todo:
        """Build a VTODO component from a CalEvent without the VCALENDAR wrapper."""
        return self._build_vtodo(event)

    # VEVENT builder

    def _build_vevent(self, event: CalEvent) -> Event:
        """Build a complete VEVENT component from a CalEvent."""
        vevent: Event = Event()
        self._add_core(vevent, event)
        self._add_dates(vevent, event)
        self._add_status(vevent, event)
        self._add_participants(vevent, event)
        self._add_recurrence(vevent, event)
        self._add_attachments(vevent, event)
        self._add_conference(vevent, event)
        self._add_alarms(vevent, event)
        self._add_extra_properties(vevent, event)
        return vevent

    def _build_vtodo(self, event: CalEvent) -> Todo:
        """Build a complete VTODO component from a CalEvent."""
        vtodo: Todo = Todo()
        self._add_core(vtodo, event)
        self._add_dates_todo(vtodo, event)
        self._add_status_todo(vtodo, event)
        self._add_participants(vtodo, event)
        self._add_recurrence(vtodo, event)
        self._add_attachments(vtodo, event)
        self._add_alarms(vtodo, event)
        if event.percent_complete is not None:
            vtodo.add("percent-complete", event.percent_complete)
        if event.completed_at is not None:
            vtodo.add("completed", event.completed_at)
        self._add_extra_properties(vtodo, event)
        return vtodo

    # Property group builders

    def _add_core(self, vevent: Component, event: CalEvent) -> None:
        """Add UID, SUMMARY, DESCRIPTION, LOCATION, URL, SEQUENCE, PRIORITY, CATEGORIES, COLOR."""
        vevent.add("uid", event.uid)
        vevent.add("summary", event.title)
        if event.description:
            vevent.add("description", event.description)
        if event.location:
            vevent.add("location", event.location)
        if event.url:
            vevent.add("url", event.url)
        vevent.add("sequence", event.sequence)
        # RFC 5545 §3.8.1.9: PRIORITY is 0-9 where 0 means "undefined" - omit when unset.
        # Clamp on the way out to guarantee a compliant value even if the model drifted.
        if event.priority:
            vevent.add("priority", max(0, min(9, event.priority)))
        if event.categories:
            vevent.add("categories", event.categories)
        for rel in event.related_to:
            rel_val = vText(rel.uid)
            rel_val.params["RELTYPE"] = _RELTYPE_OUT.get(rel.relation_type, "PARENT")
            vevent.add("related-to", rel_val, encode=False)
        if event.uid_parent_split:
            # SOGo extension: records the UID of the series this event was split from.
            split_rel = vText(event.uid_parent_split)
            split_rel.params["RELTYPE"] = "X-SOGO-SPLIT-FROM"
            vevent.add("related-to", split_rel, encode=False)
        if event.color:
            vevent.add("color", event.color)

    def _add_dates(self, vevent: Component, event: CalEvent) -> None:
        """Add DTSTART, DTEND, DTSTAMP, CREATED, LAST-MODIFIED, RECURRENCE-ID."""
        if event.all_day:
            vevent.add("dtstart", event.require_date_start.date())
            dtend: date | None = self._format_all_day_end(event)
            if dtend is not None:
                vevent.add("dtend", dtend)
        else:
            vevent.add("dtstart", event.date_start)
            vevent.add("dtend", event.date_end)
        vevent.add("dtstamp", datetime.now(timezone.utc))
        if event.created_at:
            vevent.add("created", event.created_at)
        if event.updated_at:
            vevent.add("last-modified", event.updated_at)
        if event.recurrence_id:
            recid = event.recurrence_id.date() if event.all_day else event.recurrence_id
            vevent.add("recurrence-id", recid)

    def _add_dates_todo(self, vtodo: Todo, event: CalEvent) -> None:
        """Add DTSTART, DUE, DTSTAMP, CREATED, LAST-MODIFIED, RECURRENCE-ID for a VTODO component.

        A VTODO may have no DUE (a task without a due date); the property is then omitted. DUE is later than DTSTART
        (RFC 5545 §3.8.2.3): a task due at its start is written without DTSTART, unless its rule, its slot or the
        trigger of its reminders needs it.
        """
        if event.all_day:
            vtodo.add("dtstart", event.require_date_start.date())
            if event.date_end is not None:
                vtodo.add("due", event.date_end.date())
        else:
            vtodo.add("dtstart", event.date_start)
            if event.date_end is not None:
                vtodo.add("due", event.date_end)
        start_needed: bool = bool(event.recurrence_rule or event.recurrence_id or event.reminders)
        if "DUE" in vtodo and vtodo.decoded("DUE") == vtodo.decoded("DTSTART") and not start_needed:
            del vtodo["DTSTART"]
        vtodo.add("dtstamp", datetime.now(timezone.utc))
        if event.created_at:
            vtodo.add("created", event.created_at)
        if event.updated_at:
            vtodo.add("last-modified", event.updated_at)
        if event.recurrence_id:
            vtodo.add("recurrence-id", event.recurrence_id.date() if event.all_day else event.recurrence_id)

    def _add_status(self, vevent: Component, event: CalEvent) -> None:
        """Add STATUS, CLASS, TRANSP, and optional X-MICROSOFT-CDO-BUSYSTATUS."""
        vevent.add("status", _STATUS_OUT.get(event.status, "CONFIRMED"))
        vevent.add("class", _CLASS_OUT.get(event.visibility, "PUBLIC"))
        vevent.add("transp", "TRANSPARENT" if event.show_as == ShowAs.FREE else "OPAQUE")
        if event.show_as == ShowAs.TENTATIVE:
            vevent.add("x-microsoft-cdo-busystatus", "TENTATIVE")
        elif event.show_as == ShowAs.OUT_OF_OFFICE:
            vevent.add("x-microsoft-cdo-busystatus", "OOF")

    def _add_status_todo(self, vtodo: Todo, event: CalEvent) -> None:
        """Add STATUS and CLASS for a VTODO component."""
        vtodo.add("status", _STATUS_OUT_VTODO.get(event.status, "NEEDS-ACTION"))
        vtodo.add("class", _CLASS_OUT.get(event.visibility, "PUBLIC"))

    def _add_participants(self, vevent: Component, event: CalEvent) -> None:
        """Add ORGANIZER and ATTENDEE properties."""
        if event.organizer:
            vevent.add("organizer", self._format_organizer(event.organizer), encode=False)
        for attendee in event.attendees:
            vevent.add("attendee", self._format_attendee(attendee), encode=False)

    def _add_recurrence(self, vevent: Component, event: CalEvent) -> None:
        """Add RRULE, RDATE, and EXDATE properties, with the value type of DTSTART: dates for an all-day event (RFC
        5545 §3.8.5.1, §3.8.5.2).

        A detached occurrence keeps the exceptions of its series in the database, but EXDATE belongs to a recurring
        component: it is written without them.
        """
        if event.recurrence_rule:
            vevent.add("rrule", self._format_rrule(event.recurrence_rule, bool(event.all_day)))
            for rdate in event.recurrence_rule.additional_dates:
                vevent.add("rdate", rdate.date() if event.all_day else rdate)
        if event.recurrence_id is None:
            for exdate in event.recurrence_exceptions:
                vevent.add("exdate", self._format_exdate(event, exdate))

    def _add_attachments(self, vevent: Component, event: CalEvent) -> None:
        """Add ATTACH properties for each attachment."""
        for attach in event.attachments:
            self._add_attach(vevent, attach)

    def _add_extra_properties(self, component: Component, event: CalEvent) -> None:
        """Add the properties kept in extra_properties (see CalEventDeserializerIcal._extra_properties), named by one of
        the prefixes of EXTRA_PROPERTIES_PREFIXES."""
        named: dict[str, str] = {
            key: value
            for key, value in event.extra_properties.items()
            if not EXTRA_PROPERTIES_PREFIXES or key.upper().startswith(EXTRA_PROPERTIES_PREFIXES)
        }
        if len(named) < len(event.extra_properties):
            logger_calendar.warning("Extra property of event %s left out: name not kept", event.uid)
        self._add_properties(component=component, properties=named, uid=event.uid, written=EVENT_MAPPED_PROPS)

    def _add_properties(
        self, component: Component, properties: dict[str, str], uid: str | None, written: frozenset[str]
    ) -> None:
        """Add the properties kept as they were read, by the name of the property followed by its parameters, with its
        value in iCalendar, read again with the type of the property. A property the component writes itself
        (``written``), one whose name is not a name of iCalendar or with a line break is left out, and a TZID among
        the parameters too, as when reading."""
        for key, value in properties.items():
            name, _, params = key.partition(";")
            name = name.upper()
            if name in written or not _PROPERTY_NAME.fullmatch(name) or "\r" in key + value or "\n" in key + value:
                logger_calendar.warning("Extra property of event %s left out: name not kept, or line break", uid)
                continue
            try:
                parameters: Parameters = Parameters.from_ical(params) if params else Parameters()
                parameters.pop("TZID", None)
                component.add(name, component.types_factory.from_ical(name, value), parameters=parameters)
            except ValueError:
                logger_calendar.warning("Extra property of event %s left out: not valid in iCalendar", uid)

    def _add_conference(self, vevent: Component, event: CalEvent) -> None:
        """Add X-CONFERENCE extension properties from conference_data."""
        if not event.conference_data:
            return
        cd = event.conference_data
        if cd.url:
            vevent.add("x-conference-url", cd.url)
        if cd.conference_id:
            vevent.add("x-conference-id", cd.conference_id)
        for ep in cd.entry_points:
            ep_val = vText(ep.uri)
            ep_val.params["TYPE"] = ep.type
            if ep.label:
                ep_val.params["LABEL"] = ep.label
            vevent.add("x-conference-entrypoint", ep_val, encode=False)

    def _add_alarms(self, vevent: Component, event: CalEvent) -> None:
        """Add VALARM sub-components for each reminder.

        Per RFC 5545 §3.6.6, ACTION=EMAIL requires SUMMARY (subject) and at least one
        ATTENDEE (recipient) in addition to ACTION/TRIGGER/DESCRIPTION. The alarm uses the
        event's title for SUMMARY/DESCRIPTION and routes ATTENDEEs to the event attendees,
        falling back to the organizer. An EMAIL alarm with no resolvable recipient is
        downgraded to DISPLAY (otherwise the message could not be delivered). An alarm that never fires (ACTION:NONE,
        RFC 9074) is written as read, without DESCRIPTION: its TRIGGER at a date when it had one.
        """
        for reminder in event.reminders:
            action: str = _ACTION_OUT.get(reminder.method, "DISPLAY")
            recipients: list[vCalAddress] = []
            if action == "EMAIL":
                recipients = [self._format_attendee(a) for a in event.attendees]
                if not recipients and event.organizer:
                    recipients = [self._format_organizer(event.organizer)]
                if not recipients:
                    logger_calendar.warning(
                        "VALARM EMAIL on event %s has no recipient - downgrading to DISPLAY", event.uid,
                    )
                    action = "DISPLAY"

            alarm: Alarm = Alarm()
            alarm.add("action", action)
            if reminder.trigger_at is not None:
                alarm.add("trigger", reminder.trigger_at, parameters={"VALUE": "DATE-TIME"})
            else:
                alarm.add("trigger", timedelta(minutes=-reminder.require_minutes_before))
            if action != "NONE":
                alarm.add("description", event.title or "Reminder")
            if action == "EMAIL":
                alarm.add("summary", event.title or "Reminder")
                for recipient in recipients:
                    alarm.add("attendee", recipient, encode=False)
            self._add_properties(
                component=alarm, properties=reminder.extra_properties, uid=event.uid, written=ALARM_WRITTEN_PROPS
            )
            vevent.add_component(alarm)

    # Component formatters

    @staticmethod
    def _format_organizer(organizer: CalOrganizer) -> vCalAddress:
        """Format a CalOrganizer as a vCalAddress with parameters."""
        addr: vCalAddress = vCalAddress(f"mailto:{organizer.email}")
        if organizer.name:
            addr.params["CN"] = organizer.name
        if organizer.sent_by:
            addr.params["SENT-BY"] = f"mailto:{organizer.sent_by}"
        if organizer.dir_ref:
            addr.params["DIR"] = organizer.dir_ref
        if organizer.schedule_agent != ScheduleAgent.SERVER:
            addr.params["SCHEDULE-AGENT"] = _SCHEDULE_AGENT_OUT[organizer.schedule_agent]
        if organizer.email_param:
            addr.params["EMAIL"] = organizer.email_param
        return addr

    @staticmethod
    def _format_attendee(attendee: CalAttendee) -> vCalAddress:
        """Format a CalAttendee as a vCalAddress with parameters. CUTYPE is written when it is not the default,
        INDIVIDUAL, or when the client wrote it: Apple Calendar reads a missing CUTYPE as UNKNOWN. The start the
        attendee proposes is written as Apple Calendar writes it (see PROPOSED_NEW_TIME_PARAM)."""
        addr: vCalAddress = vCalAddress(f"mailto:{attendee.email}")
        if attendee.name:
            addr.params["CN"] = attendee.name
        addr.params["ROLE"] = _ROLE_OUT.get(attendee.role, "REQ-PARTICIPANT")
        addr.params["PARTSTAT"] = _PARTSTAT_OUT.get(attendee.status, "NEEDS-ACTION")
        cutype = _CUTYPE_OUT.get(attendee.cutype, "INDIVIDUAL")
        if cutype != "INDIVIDUAL" or attendee.cutype_explicit:
            addr.params["CUTYPE"] = cutype
        if attendee.rsvp:
            addr.params["RSVP"] = "TRUE"
        if attendee.delegated_from:
            addr.params["DELEGATED-FROM"] = f"mailto:{attendee.delegated_from}"
        if attendee.delegated_to:
            addr.params["DELEGATED-TO"] = f"mailto:{attendee.delegated_to}"
        if attendee.sent_by:
            addr.params["SENT-BY"] = f"mailto:{attendee.sent_by}"
        if attendee.dir_ref:
            addr.params["DIR"] = attendee.dir_ref
        if attendee.schedule_agent != ScheduleAgent.SERVER:
            addr.params["SCHEDULE-AGENT"] = _SCHEDULE_AGENT_OUT[attendee.schedule_agent]
        if attendee.email_param:
            addr.params["EMAIL"] = attendee.email_param
        if attendee.proposed_date_start:
            proposed: str = vDatetime(to_utc(attendee.proposed_date_start)).to_ical().decode("ascii")
            addr.params[PROPOSED_NEW_TIME_PARAM] = f"DTSTART:{proposed};STATUS:;"
        return addr

    @staticmethod
    def _format_all_day_end(event: CalEvent) -> date | None:
        """Return the DTEND of an all-day event, the day after its last one (RFC 5545 §3.6.1), or None after 9999-12-31:
        an event without DTEND lasts one day.

        An end at the last minute of a day (23:59:59), or on the day of the start, includes this day. The other ends are
        exclusive, even at another time than midnight UTC: some clients send the midnight of their time zone.
        """
        end: date = event.require_date_end.date()
        last_day: bool = event.require_date_end.time() >= time(23, 59) or end <= event.require_date_start.date()
        if not last_day:
            return end
        return end + timedelta(days=1) if end < date.max else None

    @staticmethod
    def _format_exdate(event: CalEvent, exdate: datetime) -> date | datetime:
        """Return an exception of the event as a date for an all-day event, as a date-time otherwise.

        An exception of an all-day event at another time than its start excludes no occurrence of the series: its
        date would exclude one, so it stays a date-time.
        """
        exdate_utc: datetime = to_utc(exdate)
        if event.all_day and exdate_utc.time() == to_utc(event.require_date_start).time():
            return exdate_utc.date()
        return exdate

    @staticmethod
    def _format_rrule(rule: CalRecurrenceRule, all_day: bool) -> vRecur:  # pylint: disable=too-many-branches
        """Format a CalRecurrenceRule as a vRecur object.

        UNTIL has the value type of DTSTART: a date for an all-day event, a UTC date-time otherwise (RFC 5545
        §3.3.10).
        """
        parts = [f"FREQ={_FREQ_OUT[rule.frequency]}"]
        if rule.interval != 1:
            parts.append(f"INTERVAL={rule.interval}")
        if rule.until is not None:
            parts.append(f"UNTIL={rule.until.strftime('%Y%m%d' if all_day else '%Y%m%dT%H%M%SZ')}")
        elif rule.count is not None:
            parts.append(f"COUNT={rule.count}")
        if rule.by_day:
            parts.append(f"BYDAY={','.join(rule.by_day)}")
        if rule.by_month_day:
            parts.append(f"BYMONTHDAY={','.join(str(d) for d in rule.by_month_day)}")
        if rule.by_month:
            parts.append(f"BYMONTH={','.join(str(m) for m in rule.by_month)}")
        if rule.by_year_day:
            parts.append(f"BYYEARDAY={','.join(str(d) for d in rule.by_year_day)}")
        if rule.by_week_no:
            parts.append(f"BYWEEKNO={','.join(str(w) for w in rule.by_week_no)}")
        if rule.by_set_pos:
            parts.append(f"BYSETPOS={','.join(str(p) for p in rule.by_set_pos)}")
        if rule.by_hour:
            parts.append(f"BYHOUR={','.join(str(h) for h in rule.by_hour)}")
        if rule.by_minute:
            parts.append(f"BYMINUTE={','.join(str(m) for m in rule.by_minute)}")
        if rule.by_second:
            parts.append(f"BYSECOND={','.join(str(s) for s in rule.by_second)}")
        if rule.week_start != "MO":
            parts.append(f"WKST={rule.week_start}")
        return vRecur.from_ical(";".join(parts))

    @staticmethod
    def _add_attach(vevent: Component, attach: CalAttachment) -> None:
        """Add an ATTACH property for a CalAttachment (URI or binary)."""
        if attach.data is not None:
            bin_val = vBinary(attach.data)
            if attach.mime_type:
                bin_val.params["FMTTYPE"] = attach.mime_type
            vevent.add("attach", bin_val)
        elif attach.url:
            # URI attachment: use vText with encode=False to avoid URI escaping
            url_val = vText(attach.url)
            url_val.params.clear()
            if attach.filename:
                url_val.params["FILENAME"] = attach.filename
            if attach.mime_type:
                url_val.params["FMTTYPE"] = attach.mime_type
            if attach.size is not None:
                url_val.params["SIZE"] = str(attach.size)
            vevent.add("attach", url_val, encode=False)
