from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from app.module.calendar.model.enums.AttendeeRole import AttendeeRole
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.CalUserType import CalUserType
from app.module.calendar.model.enums.ScheduleAgent import ScheduleAgent


@dataclass
class CalAttendee:  # pylint: disable=too-many-instance-attributes
    """
    Attendee of a calendar event (RFC 5545 §3.8.4.1 ATTENDEE).
    """
    # RFC 5545 §3.3.3 CAL-ADDRESS - mailto: URI of the attendee
    email: str
    # RFC 5545 §3.2.2 CN parameter - common name for display
    name: str | None = None
    # RFC 5545 §3.2.16 ROLE parameter - participation role
    role: AttendeeRole = field(default=AttendeeRole.REQUIRED)
    # RFC 5545 §3.2.12 PARTSTAT parameter - participation status
    status: AttendeeStatus = field(default=AttendeeStatus.NEEDS_ACTION)
    # RFC 5545 §3.2.17 RSVP parameter - reply requested
    rsvp: bool = False
    # RFC 5545 §3.2.3 CUTYPE parameter - calendar user type
    cutype: CalUserType = field(default=CalUserType.INDIVIDUAL)
    # RFC 5545 §3.2.4 DELEGATED-FROM parameter - who delegated to this attendee
    delegated_from: str | None = None
    # RFC 5545 §3.2.5 DELEGATED-TO parameter - who this attendee delegated to
    delegated_to: str | None = None
    # RFC 5545 §3.2.18 SENT-BY parameter - acting on behalf of
    sent_by: str | None = None
    # RFC 5545 §3.2.6 DIR parameter - URI to directory entry (e.g. LDAP)
    dir_ref: str | None = None
    # RFC 6638 §7.1 SCHEDULE-AGENT parameter - who sends the scheduling messages to this attendee
    schedule_agent: ScheduleAgent = field(default=ScheduleAgent.SERVER)
    # RFC 7986 §6.2 EMAIL parameter - the address of the attendee as its client wrote it, Apple Calendar always does
    email_param: str | None = None
    # The CUTYPE parameter was written by the client, INDIVIDUAL included: written back as read
    cutype_explicit: bool = False

    # Organizer-side bookkeeping mandated by RFC 5546 §2.1.5: the SEQUENCE and DTSTAMP of this
    # attendee's last applied response, so an earlier response delivered out of order can be
    # discarded. Persisted in the event blob, never exposed through the API nor emitted to iCal.
    reply_sequence: int | None = None
    reply_dtstamp: datetime | None = None
    # The start of the event this attendee proposes instead (iTIP COUNTER, RFC 5546 section 3.2.7), in UTC: Apple
    # Calendar writes it on the line of the attendee of its copy. Travels with the answer, stored only when set
    proposed_date_start: datetime | None = None

    def __post_init__(self) -> None:
        """Keep the addresses in lowercase, the case a client or a directory writes them in changing no attendee."""
        self.email = self.email.lower()
        self.sent_by = self.sent_by.lower() if self.sent_by else self.sent_by
        self.delegated_from = self.delegated_from.lower() if self.delegated_from else self.delegated_from
        self.delegated_to = self.delegated_to.lower() if self.delegated_to else self.delegated_to
