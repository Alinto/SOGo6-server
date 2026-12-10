from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DavScheduleRecipient:
    """Answer to a busy time request for one calendar user (RFC 6638 section 10.2).

    ``address`` is the calendar address of the user as asked, ``status`` its scheduling status (RFC 5546 section
    3.6) and ``calendar_data`` the VCALENDAR of its busy time, None when there is none to give.
    """

    address: str
    status: str
    calendar_data: str | None = None
