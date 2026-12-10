from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from app.module.calendar.CalendarConst import MAX_FREEBUSY_ATTENDEES
from app.utils import errors as err
from app.utils.exceptions import RequestException


@dataclass
class CalFreeBusyRequest:
    """Format-agnostic representation of a parsed free/busy request."""

    start: datetime
    end: datetime
    attendees: list[str] = field(default_factory=list)
    organizer: str | None = None

    def validate(self) -> None:
        """Refuse a request asking more than MAX_FREEBUSY_ATTENDEES attendees, duplicates included as the ATTENDEE
        properties are counted (RFC 4791 section 5.2.9): each one may cost a lookup and a computation.

        :raises RequestException: ERROR_CALENDAR_FREEBUSY_TOO_MANY_ATTENDEES
        """
        if len(self.attendees) > MAX_FREEBUSY_ATTENDEES:
            raise RequestException(error=err.ERROR_CALENDAR_FREEBUSY_TOO_MANY_ATTENDEES)
