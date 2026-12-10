from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavScheduleRecipient import DavScheduleRecipient


@dataclass(frozen=True)
class DavScheduleResponse:
    """Answer to a busy time request posted to a scheduling outbox (RFC 6638 section 5): one answer per calendar
    user asked, in the order of the request."""

    recipients: tuple[DavScheduleRecipient, ...]
