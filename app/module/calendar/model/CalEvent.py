from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any, ClassVar

from app.module.calendar.model.CalAttachment import CalAttachment
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalConferenceData import CalConferenceData
from app.module.calendar.model.CalEventFile import CalEventFile
from app.module.calendar.model.CalEventRelation import CalEventRelation
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
from app.module.calendar.model.CalReminder import CalReminder
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.model.enums.EventStatus import EventStatus
from app.module.calendar.model.enums.EventVisibility import EventVisibility
from app.module.calendar.model.enums.ScheduleAgent import ScheduleAgent
from app.module.calendar.model.enums.ShowAs import ShowAs
from app.module.calendar.CalendarConst import (DEFAULT_REMINDER_MINUTES, MAX_EVENT_DESCRIPTION_LENGTH,
                                               MAX_EVENT_DURATION_HOURS, MAX_EVENT_ALL_DAY_DURATION_HOURS,
                                               MAX_EVENT_LOCATION_LENGTH, MAX_EVENT_TITLE_LENGTH, MAX_EVENT_UID_LENGTH)
from app.utils import errors as err
from app.utils.exceptions import BugException, RequestException
from app.utils.strings import same_address


@dataclass
class CalEvent:  # pylint: disable=too-many-instance-attributes,invalid-name,too-many-public-methods
    """
    Format-agnostic representation of a calendar event/task/journal.
    """
    # RFC 5545 §3.8.4.7
    uid: str | None = None
    # RFC 5545 §3.8.1.12 (SUMMARY)
    title: str | None = None
    # RFC 5545 §3.8.2.4 (DTSTART)
    date_start: datetime | None = None
    # RFC 5545 §3.8.2.2 (DTEND) or DUE (VTODO / TASK)
    date_end: datetime | None = None

    # Internal - database primary key, never exposed in the API
    db_id: int | None = None
    # Opaque public identifier exposed in the API (JSON field "key")
    key: str | None = None
    # Name of the object of the event in its calendar, shared by all the rows of its UID: given by the client that
    # created it, else set when the event is stored (see CalendarSourceDb.insert_event) - not exposed in the API
    object_name: str | None = None
    # UUID key of the parent calendar - stored in DB and exposed in the API
    calendar_key: str | None = None
    # IANA timezone of the parent calendar - transient, not persisted, set by CalendarSource
    calendar_timezone: str | None = None
    # Domain type of the component - drives serialization dispatch
    component_type: ComponentType = ComponentType.UNDEFINED
    # RFC 5545 §3.3.4 - DATE value type vs DATE-TIME
    all_day: bool | None = None
    # RFC 5545 §3.2.19 (TZID parameter)
    timezone: str = "UTC"

    # RFC 5545 §3.8.1.5 (DESCRIPTION)
    description: str | None = None
    # RFC 5545 §3.8.1.7 (LOCATION)
    location: str | None = None
    # RFC 5545 §3.8.4.6 (URL)
    url: str | None = None
    # RFC 5545 §3.8.1.11 (STATUS - CONFIRMED, TENTATIVE, CANCELLED)
    status: EventStatus = field(default=EventStatus.UNDEFINED)
    # RFC 5545 §3.8.1.3 (CLASS - PUBLIC, PRIVATE, CONFIDENTIAL)
    visibility: EventVisibility = field(default=EventVisibility.UNDEFINED)
    # RFC 5545 §3.8.2.7 (TRANSP - OPAQUE/TRANSPARENT maps to BUSY/FREE)
    show_as: ShowAs = field(default=ShowAs.UNDEFINED)
    # RFC 7986 §5.9 (COLOR)
    color: str | None = None
    # RFC 5545 §3.8.7.4 (SEQUENCE)
    sequence: int = 0
    # RFC 5545 §3.8.1.9 (PRIORITY) - 0 = undefined, 1 = highest, 9 = lowest
    priority: int = 0
    # RFC 5545 §3.8.7.2 (DTSTAMP) - required in every component
    dtstamp: datetime | None = None

    # RFC 5545 §3.8.4.3 (ORGANIZER)
    organizer: CalOrganizer | None = None
    # RFC 5545 §3.8.4.1 (ATTENDEE)
    attendees: list[CalAttendee] = field(default_factory=list)
    # RFC 5545 §3.6.6 (VALARM)
    reminders: list[CalReminder] = field(default_factory=list)
    # RFC 5545 §3.8.1.1 (ATTACH)
    attachments: list[CalAttachment] = field(default_factory=list)
    # Files stored by the calendar module (RFC 8607 managed attachments): never read from an iCalendar, so not among the
    # _MUTABLE_FIELDS an update copies, but propagated to the copies of the attendees
    files: list[CalEventFile] = field(default_factory=list)
    # Files an iCalendar read cites by their MANAGED-ID, as the client describes them: never stored, the calendar module
    # resolves them when the organizer writes the event (see EventFileProcessor)
    files_cited: list[CalEventFile] = field(default_factory=list)
    # Google Calendar API (conferenceData) - no RFC basis
    conference_data: CalConferenceData | None = None
    # RFC 5545 §3.8.1.2 (CATEGORIES)
    categories: list[str] = field(default_factory=list)
    # RFC 5545 §3.8.4.5 (RELATED-TO)
    related_to: list[CalEventRelation] = field(default_factory=list)

    # RFC 5545 §3.8.5.3 (RRULE)
    recurrence_rule: CalRecurrenceRule | None = None
    # RFC 5545 §3.8.5.1 (EXDATE)
    recurrence_exceptions: list[datetime] = field(default_factory=list)
    # RFC 5545 §3.8.4.4 (RECURRENCE-ID)
    recurrence_id: datetime | None = None
    # RFC 5545 §3.8.5.3 RANGE=THISANDFUTURE - None or 'THISANDFUTURE'
    recurrence_range: str | None = None
    # UID of the original series this event was split from (THISANDFUTURE operation).
    # Set on the new master created during a split so the history is traceable.
    # Never used for business logic - informational only, serialized to iCal as
    # RELATED-TO;RELTYPE=X-SOGO-SPLIT-FROM per the SOGo 6 extension.
    uid_parent_split: str | None = None

    # RFC 5545 §3.8.1.8 (PERCENT-COMPLETE) - VTODO only
    percent_complete: int | None = None
    # RFC 5545 §3.8.2.1 (COMPLETED) - VTODO only
    completed_at: datetime | None = None

    # Properties not modelled, kept as received (see CalEventDeserializerIcal): the name followed by its parameters,
    # the value in iCalendar
    extra_properties: dict[str, str] = field(default_factory=dict)

    # RFC 5545 §3.8.7.1 (CREATED)
    created_at: datetime | None = None
    # RFC 5545 §3.8.7.3 (LAST-MODIFIED)
    updated_at: datetime | None = None

    # Fields that can be modified by a partial update.
    _MUTABLE_FIELDS: ClassVar[frozenset[str]] = frozenset({
        "title", "description", "location", "url", "date_start", "date_end",
        "all_day", "timezone", "status", "visibility", "show_as", "color",
        "sequence", "priority", "organizer", "attendees", "reminders", "conference_data",
        "attachments", "categories", "related_to", "extra_properties",
        "recurrence_rule", "recurrence_exceptions", "percent_complete", "completed_at",
    })

    # Fields computed at serialization time - never persisted in the DB blob.
    _UNPERSISTED_FIELDS: ClassVar[frozenset[str]] = frozenset({"dates_with_tz"})

    # Fields propagated from the organizer's copy to attendee copies on event update.
    # Excludes reminders, conference_data and show_as - each attendee manages their own.
    _PROPAGATABLE_FIELDS: ClassVar[frozenset[str]] = frozenset({
        "title", "description", "location", "url", "date_start", "date_end",
        "all_day", "timezone", "status", "visibility", "color",
        "sequence", "organizer", "attendees", "attachments", "categories",
        "related_to", "extra_properties", "recurrence_rule", "recurrence_exceptions", "priority", "files",
    })

    # Fields each attendee owns on their own copy (their VALARM, conference data and TRANSP). An attendee
    # who is not the organizer may edit only these; the organizer never propagates them (RFC 6638 §3.2.2.1).
    _PERSONAL_FIELDS: ClassVar[frozenset[str]] = frozenset({"reminders", "conference_data", "show_as"})

    def apply_defaults(
        self,
        default_visibility: EventVisibility | None = None,
        default_duration_min: int | None = None,
    ) -> None:
        """Fill in creation-time defaults for fields left at their UNDEFINED/None sentinel.

        The parent calendar's own defaults take precedence over the global fallbacks:
        default_visibility for the CLASS, default_duration_min to derive a missing DTEND.
        Pass None on either to fall back to the global default. Reminder offsets and the
        all-day DTEND invariant are resolved later, at the persistence boundary
        (CalendarSourceDb), so they apply to updates too.
        """
        if self.component_type == ComponentType.UNDEFINED:
            self.component_type = ComponentType.EVENT
        if self.status == EventStatus.UNDEFINED:
            self.status = EventStatus.CONFIRMED
        if self.visibility == EventVisibility.UNDEFINED:
            self.visibility = default_visibility or EventVisibility.PUBLIC
        if self.show_as == ShowAs.UNDEFINED:
            self.show_as = ShowAs.BUSY
        if self.all_day is None:
            self.all_day = False
        self._apply_default_duration(default_duration_min)

    def normalize_all_day(self) -> None:
        """Ensure an all-day event has a valid exclusive DTEND (RFC 5545 §3.6.1).

        For all-day events DTEND must be strictly greater than DTSTART; if it is not,
        advance it to date_start + 1 day. Idempotent once the invariant holds. The due date
        of a task is not exclusive: it may be the day of the start. On the last day of the calendar, which has no next
        day, the end is the end of this day, an end the iCalendar form writes without DTEND.
        """
        if self.component_type == ComponentType.TASK:
            return
        if self.all_day and self.date_end is not None and self.date_start is not None and self.date_end <= self.date_start:
            try:
                self.date_end = self.date_start + timedelta(days=1)
            except OverflowError:
                self.date_end = self.date_start.replace(hour=23, minute=59, second=59, microsecond=0)

    def _apply_default_duration(self, default_duration_min: int | None) -> None:
        """Derive a missing DTEND from a calendar default duration, for timed events only.

        Skipped for tasks/journals (DUE is legitimately optional), all-day events (a
        minute-based duration is meaningless) and events that already carry an end.
        """
        if default_duration_min is None:
            return
        if self.component_type != ComponentType.EVENT:
            return
        if self.all_day or self.date_start is None or self.date_end is not None:
            return
        self.date_end = self.date_start + timedelta(minutes=default_duration_min)

    def resolve_reminder_offsets(self, default_minutes: int | None) -> None:
        """Fill reminders left without an explicit offset using the calendar default, or the global fallback."""
        fallback: int = default_minutes if default_minutes is not None else DEFAULT_REMINDER_MINUTES
        for reminder in self.reminders:
            if reminder.minutes_before is None:
                reminder.minutes_before = fallback

    def validate(self) -> None:
        """Run business validations. Raises RequestException on failure.

        The end of an event, or the due date of a task, is never before the start (RFC 5545 §3.8.2.2, §3.8.2.3); an
        end at the start is accepted, an event without duration. A task has no duration limit: its due date may be far
        from its start.
        """
        if self.component_type == ComponentType.EVENT and self.date_end is None:
            raise RequestException(error=err.ERROR_CALENDAR_JSON_PARSE_FAILED)
        if self.date_start is not None and self.date_end is not None:
            if self.date_end < self.date_start:
                raise RequestException(error=err.ERROR_CALENDAR_END_BEFORE_START)
            if self.component_type != ComponentType.TASK:
                hours: int = MAX_EVENT_ALL_DAY_DURATION_HOURS if self.all_day else MAX_EVENT_DURATION_HOURS
                if self.date_end - self.date_start > timedelta(hours=hours):
                    raise RequestException(error=err.ERROR_CALENDAR_EVENT_DURATION_TOO_LONG)
        if self.title and len(self.title) > MAX_EVENT_TITLE_LENGTH:
            raise RequestException(error=err.ERROR_CALENDAR_JSON_PARSE_FAILED)
        if self.description and len(self.description) > MAX_EVENT_DESCRIPTION_LENGTH:
            raise RequestException(error=err.ERROR_CALENDAR_JSON_PARSE_FAILED)
        if self.location and len(self.location) > MAX_EVENT_LOCATION_LENGTH:
            raise RequestException(error=err.ERROR_CALENDAR_JSON_PARSE_FAILED)
        if self.uid and len(self.uid) > MAX_EVENT_UID_LENGTH:
            raise RequestException(error=err.ERROR_CALENDAR_JSON_PARSE_FAILED)

    def sanitize(self) -> None:
        """Truncate oversized text fields to their maximum allowed length. Used for external ICS imports."""
        if self.title and len(self.title) > MAX_EVENT_TITLE_LENGTH:
            self.title = self.title[:MAX_EVENT_TITLE_LENGTH]
        if self.description and len(self.description) > MAX_EVENT_DESCRIPTION_LENGTH:
            self.description = self.description[:MAX_EVENT_DESCRIPTION_LENGTH]
        if self.location and len(self.location) > MAX_EVENT_LOCATION_LENGTH:
            self.location = self.location[:MAX_EVENT_LOCATION_LENGTH]

    @property
    def is_detached(self) -> bool:
        """True when this is a detached occurrence (has recurrence_id but no recurrence_rule)."""
        return self.recurrence_id is not None and self.recurrence_rule is None

    def is_organized_by(self, email: str) -> bool:
        """True when this event's ORGANIZER matches the given email, its case ignored (False when no organizer)."""
        return self.organizer is not None and same_address(self.organizer.email, email)

    def accepts_revision(self, incoming_sequence: int) -> bool:
        """True when incoming_sequence is not older than this event's revision (RFC 5546 §3.2.2).

        Guards every entry point that applies an incoming scheduling message against a stale
        revision: an attendee replying to a slot the organizer has since moved carries the
        SEQUENCE it was shown, lower than the stored one. Only a strictly lower revision is
        refused - an equal or higher one is applied, so a lagging local copy never silently
        drops a valid message.
        """
        return incoming_sequence >= self.sequence

    def attendee_for(self, email: str) -> CalAttendee | None:
        """Return the attendee matching email, its case ignored, or None when not on the guest list."""
        for attendee in self.attendees:
            if same_address(attendee.email, email):
                return attendee
        return None

    def attendance_status_for(self, email: str) -> AttendeeStatus | None:
        """Return the participation status of the attendee matching email, or None if not an attendee."""
        attendee: CalAttendee | None = self.attendee_for(email)
        return attendee.status if attendee else None

    def proposed_start_for(self, email: str) -> datetime | None:
        """Return the start the attendee matching email proposes instead, or None."""
        attendee: CalAttendee | None = self.attendee_for(email)
        return attendee.proposed_date_start if attendee else None

    def participation_for(self, addresses: frozenset[str]) -> AttendeeStatus | None:
        """Return how a person takes part in the event, from its addresses in lowercase: ACCEPTED when it organizes
        the event, else the status of its attendee line, else None (None as well without address). The addresses are
        compared without their case."""
        if self.organizer is not None and self.organizer.email.lower() in addresses:
            return AttendeeStatus.ACCEPTED
        for attendee in self.attendees:
            if attendee.email.lower() in addresses:
                return attendee.status
        return None

    def set_attendance(
        self, email: str, status: AttendeeStatus,
        reply_sequence: int | None = None, reply_dtstamp: datetime | None = None,
        proposed_date_start: datetime | None = None,
    ) -> bool:
        """Set the PARTSTAT of the attendee matching email, and the start it proposes with it (iTIP COUNTER), None
        removing the one of its previous answer. Return True if an attendee was updated.

        The reply couple is atomic: it is recorded as the attendee's last applied response
        (RFC 5546 §2.1.5) only when both reply_sequence and reply_dtstamp are given - half a
        couple cannot arbitrate anything and is ignored.
        """
        attendee: CalAttendee | None = self.attendee_for(email)
        if attendee is None:
            return False
        attendee.status = status
        attendee.proposed_date_start = proposed_date_start
        if reply_sequence is not None and reply_dtstamp is not None:
            attendee.reply_sequence = reply_sequence
            attendee.reply_dtstamp = reply_dtstamp
        return True

    def is_attending(self, email: str) -> bool:
        """True unless email is an attendee who has not committed (declined / needs-action / delegated).

        The organizer and anyone absent from the attendee list (a personal event) count as attending;
        an attendee counts only once they have accepted or tentatively accepted. Used to decide whether
        a reminder should fire for this copy's owner.
        """
        status: AttendeeStatus | None = self.attendance_status_for(email)
        return status is None or status in (AttendeeStatus.ACCEPTED, AttendeeStatus.TENTATIVE)

    def overlaps(self, start: datetime | None, end: datetime | None) -> bool:
        """True when the event overlaps [start, end[ as RFC 4791 section 9.9 reads a time range, the end of the range
        excluded, a bound None being open. An event without duration, or a task without due date, overlaps it when it
        starts in it; a task with a due date also when it ends in it."""
        date_start: datetime = self.require_date_start
        date_end: datetime | None = self.date_end
        if self.component_type == ComponentType.TASK and date_end is not None:
            return (start is None or start < date_end or start <= date_start) and (
                end is None or end > date_start or end >= date_end
            )
        if date_end is None or date_end <= date_start:
            return (start is None or start <= date_start) and (end is None or date_start < end)
        return (start is None or start < date_end) and (end is None or end > date_start)

    @property
    def require_uid(self) -> str:
        """UID, guaranteed on any persisted or fully-built event (RFC 5545 requires it)."""
        if self.uid is None:
            raise BugException("CalEvent.uid accessed before it was set")
        return self.uid

    @property
    def require_object_name(self) -> str:
        """Name of the object of the event in its calendar, guaranteed once the event has been persisted/loaded."""
        if self.object_name is None:
            raise BugException("CalEvent.object_name accessed before the event was persisted")
        return self.object_name

    @property
    def require_key(self) -> str:
        """Opaque public key, guaranteed once the event has been persisted/loaded."""
        if self.key is None:
            raise BugException("CalEvent.key accessed before the event was persisted")
        return self.key

    @property
    def require_calendar_key(self) -> str:
        """Parent calendar key, guaranteed once the event is attached to a calendar."""
        if self.calendar_key is None:
            raise BugException("CalEvent.calendar_key accessed before the event was attached")
        return self.calendar_key

    @property
    def require_date_start(self) -> datetime:
        """Start datetime, guaranteed on any scheduled component (RFC 5545 DTSTART)."""
        if self.date_start is None:
            raise BugException("CalEvent.date_start accessed before it was set")
        return self.date_start

    @property
    def require_date_end(self) -> datetime:
        """End datetime, guaranteed for a VEVENT (DTEND). A VTODO may have none (no DUE)."""
        if self.date_end is None:
            raise BugException("CalEvent.date_end accessed before it was set")
        return self.date_end

    @property
    def duration(self) -> timedelta:
        """Span from start to end/due. Zero when there is no end (e.g. a task without a due date)."""
        if self.date_start is None or self.date_end is None:
            return timedelta(0)
        return self.date_end - self.date_start

    @property
    def require_recurrence_id(self) -> datetime:
        """Recurrence id, guaranteed on a detached occurrence (RFC 5545 RECURRENCE-ID)."""
        if self.recurrence_id is None:
            raise BugException("CalEvent.recurrence_id accessed on a non-detached event")
        return self.recurrence_id

    def apply_update(self, updates: dict[str, Any]) -> None:
        """Apply a partial update dict to this event, ignoring unknown or immutable fields."""
        for field_name, value in updates.items():
            if field_name in self._MUTABLE_FIELDS:
                setattr(self, field_name, value)

    @staticmethod
    def is_mutable_field(field_name: str) -> bool:
        """Return True if the field accepts partial updates."""
        return field_name in CalEvent._MUTABLE_FIELDS

    @staticmethod
    def strip_unpersisted_fields(blob: dict[str, Any]) -> None:
        """Drop fields that are computed at serialization time from a DB blob, in place."""
        for field_name in CalEvent._UNPERSISTED_FIELDS:
            blob.pop(field_name, None)

    def _copy_fields(self, source: CalEvent, field_names: frozenset[str]) -> None:
        for field_name in field_names:
            setattr(self, field_name, getattr(source, field_name))

    def apply_personal_fields(self, source: CalEvent) -> None:
        """Copy the attendee-owned fields (VALARM, conference data, TRANSP) from another copy."""
        self._copy_fields(source, self._PERSONAL_FIELDS)

    def apply_content_fields(self, source: CalEvent) -> None:
        """Copy the organizer-controlled content from another copy, but the attendees, the organizer and the SEQUENCE:
        the changes the client of an attendee keeps in its copy."""
        self._copy_fields(source, self._MUTABLE_FIELDS - self._PERSONAL_FIELDS - {"attendees", "organizer", "sequence"})

    def apply_propagatable_fields(self, source: CalEvent) -> None:
        """Copy the organizer-controlled fields from the master copy onto an attendee copy. The SCHEDULE-AGENT of the
        organizer stays the one the attendee chose, those of the master copy are not delivered."""
        agent: ScheduleAgent = self.organizer.schedule_agent if self.organizer else ScheduleAgent.SERVER
        self._copy_fields(source.without_schedule_agent(), self._PROPAGATABLE_FIELDS)
        if self.organizer is not None:
            self.organizer.schedule_agent = agent

    def files_within(self, size_limit: int | None) -> list[CalEventFile]:
        """Return the files of the event its invitation mail attaches: in their order while their total stays within
        ``size_limit`` octets (None: no limit), one the limit no longer holds left out, a smaller one after it may
        still fit."""
        within: list[CalEventFile] = []
        total: int = 0
        for file in self.files:
            if size_limit is None or total + file.size <= size_limit:
                within.append(file)
                total += file.size
        return within

    def without_schedule_agent(self) -> CalEvent:
        """Return a copy of the event as the server delivers it to a calendar user: without the SCHEDULE-AGENT of its
        organizer and its attendees, which a scheduling message never carries (RFC 6638 section 7.1)."""
        return replace(
            self,
            organizer=replace(self.organizer, schedule_agent=ScheduleAgent.SERVER) if self.organizer else None,
            attendees=[replace(attendee, schedule_agent=ScheduleAgent.SERVER) for attendee in self.attendees],
        )

    def keep_proposals_of(self, stored: CalEvent) -> None:
        """Give back to each attendee the start it proposes on the stored event: it travels with the answer of the
        attendee, never written by the organizer, whose client may not write it back."""
        for attendee in self.attendees:
            attendee.proposed_date_start = stored.proposed_start_for(attendee.email)

    def with_attendees_of(self, occurrences: list[CalEvent]) -> CalEvent:
        """Return a copy of a series listing after its attendees the ones of its detached occurrences it does not list,
        as the CANCEL of the whole series names them (RFC 5546 section 3.2.5): an attendee invited to one occurrence
        only learns the series is cancelled."""
        listed: set[str] = {attendee.email for attendee in self.attendees}
        added: list[CalAttendee] = []
        for occurrence in occurrences:
            for attendee in occurrence.attendees:
                if attendee.email not in listed:
                    listed.add(attendee.email)
                    added.append(attendee)
        return replace(self, attendees=[*self.attendees, *added]) if added else self

    def without_proposals(self) -> CalEvent:
        """Return a copy of the event without the start its attendees propose (iTIP COUNTER)."""
        return replace(self, attendees=[replace(attendee, proposed_date_start=None) for attendee in self.attendees])

    def moved_to(self, date_start: datetime) -> CalEvent:
        """Return a copy of the event moved to a start, its duration kept, the occurrences a series excludes and its
        last one (UNTIL) moved with it: none comes back, none is lost.

        :raises OverflowError: when a date moved would pass the last one of the calendar
        """
        shift: timedelta = date_start - self.require_date_start
        rule: CalRecurrenceRule | None = self.recurrence_rule
        return replace(
            self,
            date_start=date_start,
            date_end=self.date_end + shift if self.date_end is not None else None,
            recurrence_exceptions=[exdate + shift for exdate in self.recurrence_exceptions],
            recurrence_rule=replace(rule, until=rule.until + shift) if rule and rule.until else rule,
        )

    def apply_organizer_content(self, source: CalEvent) -> None:
        """Copy the shared content fields from an organizer update, leaving personal fields untouched."""
        self._copy_fields(source, self._MUTABLE_FIELDS - self._PERSONAL_FIELDS)

    def has_content_changes(self, other: CalEvent) -> bool:
        """Return True if any mutable field differs from the other event."""
        return any(getattr(self, field_name) != getattr(other, field_name) for field_name in self._MUTABLE_FIELDS)

    def has_organizer_content_changes(self, other: CalEvent) -> bool:
        """Return True if any organizer-owned content field differs (attendee-personal fields excluded)."""
        return any(getattr(self, field_name) != getattr(other, field_name)
                   for field_name in self._MUTABLE_FIELDS - self._PERSONAL_FIELDS)

    def has_revision_changes(self, other: CalEvent) -> bool:
        """Return True if a field that makes a new revision for the attendees differs: the content of the organizer but
        its X- properties, extensions of its client such as the state of its alarms, and the parameters a client writes
        for itself on the organizer and the attendees, the EMAIL parameter and the CUTYPE written by Apple Calendar,
        that another client of the organizer drops."""
        mine: CalEvent = self._without_client_parameters()
        theirs: CalEvent = other._without_client_parameters()  # pylint: disable=protected-access
        return any(
            getattr(mine, field_name) != getattr(theirs, field_name)
            for field_name in self._MUTABLE_FIELDS - self._PERSONAL_FIELDS - {"extra_properties"}
        )

    def _without_client_parameters(self) -> CalEvent:
        """Return a copy without the EMAIL parameters of the organizer and the attendees, with the CUTYPE of the
        attendees not marked as written by the client, and without the start they propose, which a client of the
        organizer may not write back."""
        return replace(
            self,
            organizer=replace(self.organizer, email_param=None) if self.organizer else None,
            attendees=[
                replace(attendee, email_param=None, cutype_explicit=False, proposed_date_start=None)
                for attendee in self.attendees
            ],
        )

    def has_scheduling_changes(self, other: CalEvent) -> bool:
        """Return True if a field that requires attendees to re-confirm differs (RFC 5546 significant change).

        A reschedule of the start/end, all-day flag, timezone or recurrence pattern invalidates prior
        replies; cosmetic edits (title, description, ...) do not. Nor does an instance taken out of the series, by an
        EXDATE or by an earlier end: only an instance added, moved or reinstated is rescheduled (RFC 6638 section
        3.2.8).
        """
        scheduling_fields: tuple[str, ...] = ("date_start", "date_end", "all_day", "timezone")
        if any(getattr(self, field_name) != getattr(other, field_name) for field_name in scheduling_fields):
            return True
        if not set(self.recurrence_exceptions or []) <= set(other.recurrence_exceptions or []):
            return True
        if self.recurrence_rule is None or other.recurrence_rule is None:
            return self.recurrence_rule != other.recurrence_rule
        return not other.recurrence_rule.only_shortens(self.recurrence_rule)

    def reset_attendee_responses(self) -> None:
        """Reset every non-organizer attendee's PARTSTAT to NEEDS-ACTION and request a fresh reply.

        Called after a significant change so attendees must re-confirm (RFC 5546 §2.1.4), the times
        they proposed for the previous revision dropped. The organizer's own entry, implicitly
        accepted, is left untouched.
        """
        for attendee in self.attendees:
            if self.organizer is not None and attendee.email == self.organizer.email:
                continue
            attendee.status = AttendeeStatus.NEEDS_ACTION
            attendee.rsvp = True
            attendee.proposed_date_start = None
