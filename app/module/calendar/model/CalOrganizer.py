from __future__ import annotations

from dataclasses import dataclass

from app.module.calendar.model.enums.AttendeeRole import AttendeeRole
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.ScheduleAgent import ScheduleAgent


@dataclass
class CalOrganizer:  # pylint: disable=too-many-instance-attributes
    """
    Organizer of a calendar event (RFC 5545 §3.8.4.3 ORGANIZER).
    """
    # RFC 5545 §3.3.3 CAL-ADDRESS - mailto: URI of the organizer
    email: str
    # RFC 5545 §3.2.2 CN parameter - common name for display
    name: str | None = None
    # RFC 5545 §3.2.16 ROLE parameter - organizational role (e.g. CHAIR)
    role: AttendeeRole | None = None
    # RFC 5545 §3.2.12 PARTSTAT parameter - participation status of the organizer
    status: AttendeeStatus | None = None
    # RFC 5545 §3.2.18 SENT-BY parameter - acting on behalf of another calendar user
    sent_by: str | None = None
    # RFC 5545 §3.2.6 DIR parameter - URI to a directory entry (e.g. ldap://...)
    dir_ref: str | None = None
    # RFC 6638 §7.1 SCHEDULE-AGENT parameter - on the copy of an attendee, who sends its replies to the organizer
    schedule_agent: ScheduleAgent = ScheduleAgent.SERVER
    # RFC 7986 §6.2 EMAIL parameter - the address of the organizer as its client wrote it, Apple Calendar always does
    email_param: str | None = None
