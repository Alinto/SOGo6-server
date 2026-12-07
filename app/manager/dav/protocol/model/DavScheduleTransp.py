from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DavScheduleTransp:
    """Value of the schedule-calendar-transp property (RFC 6638 section 9.1): ``opaque`` when the objects of the
    calendar make its owner busy, transparent otherwise."""

    opaque: bool
