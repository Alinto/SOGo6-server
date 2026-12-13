from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.module.calendar.model.CalEventFile import CalEventFile


@dataclass(frozen=True)
class ImipFile:
    """A file of an event attached to an invitation mail, cited by its iCalendar object as cid:<content_id> (RFC 6047
    section 5.1, RFC 2392)."""

    file: CalEventFile
    data: bytes
    content_id: str
