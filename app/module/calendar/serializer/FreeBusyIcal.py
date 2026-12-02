from __future__ import annotations
from typing import TYPE_CHECKING

from icalendar import FreeBusy

from app.module.calendar.model.enums.FreeBusyType import FreeBusyType
from app.utils.datetime.DateTimeUtils import to_utc

if TYPE_CHECKING:
    from app.module.calendar.model.CalFreeBusyPeriod import CalFreeBusyPeriod

# RFC 5545 section 3.2.9 - FBTYPE parameter values
_FB_TYPE_MAP: dict[FreeBusyType, str] = {
    FreeBusyType.BUSY: "BUSY",
    FreeBusyType.TENTATIVE: "BUSY-TENTATIVE",
    FreeBusyType.UNAVAILABLE: "BUSY-UNAVAILABLE",
}


class FreeBusyIcal:
    """VFREEBUSY helpers shared by the serializers of free/busy periods, keeping the icalendar lib confined to a *Ical
    file."""

    @staticmethod
    def add_periods(fb: FreeBusy, periods: list[CalFreeBusyPeriod]) -> None:
        """Add to a VFREEBUSY one FREEBUSY property per type of the periods (RFC 5545 section 3.8.2.6)."""
        by_type: dict[FreeBusyType, list[CalFreeBusyPeriod]] = {}
        for period in periods:
            by_type.setdefault(period.fb_type, []).append(period)

        for fb_type, type_periods in by_type.items():
            fb.add(
                "freebusy",
                [(to_utc(p.date_start), to_utc(p.date_end)) for p in type_periods],
                parameters={"FBTYPE": _FB_TYPE_MAP[fb_type]},
            )
