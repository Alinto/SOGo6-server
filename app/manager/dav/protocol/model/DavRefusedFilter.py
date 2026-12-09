from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavName import DavName


@dataclass(frozen=True)
class DavRefusedFilter:
    """Filter of a report that is not supported, named in the response (RFC 4791 section 7.8): its element, as
    CALDAV:prop-filter, and what it filters, as "SUMMARY"."""

    element: DavName
    name: str
