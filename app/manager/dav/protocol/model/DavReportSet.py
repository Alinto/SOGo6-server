from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavName import DavName


@dataclass(frozen=True)
class DavReportSet:
    """Value of the supported-report-set property (RFC 3253 section 3.1.5).

    ``reports`` holds the names of the reports served on the resource, as CALDAV:calendar-multiget.
    """

    reports: tuple[DavName, ...]
