from __future__ import annotations

from dataclasses import dataclass


@dataclass
class CalEventFile:
    """File of an event, stored by the calendar module rather than inline (RFC 8607 managed attachment).

    The bytes stay in the file storage: the event keeps their key, also the MANAGED-ID of the ATTACH a CalDAV client
    reads, and what a client shows of them.
    """

    key: str
    filename: str
    mime_type: str
    # Size in octets
    size: int
