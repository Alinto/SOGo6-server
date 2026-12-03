from __future__ import annotations

from functools import lru_cache

from icalendar import Calendar, Component, Timezone, vDDDLists

from app.module.calendar.serializer.IcalConst import CALSCALE, ICAL_VERSION, PRODID
from app.module.calendar.serializer.ParserIcal import ParserIcal
from app.utils.logger.logger import logger_calendar


class EnvelopeIcal:
    """VCALENDAR envelope helpers, keeping the icalendar lib confined to a *Ical file.

    Builds the RFC 5545 header shared by every serializer, adds the VTIMEZONE of the time zones named, and reads
    the iTIP METHOD from a payload, so no other module hand-parses raw iCalendar text.
    """

    @staticmethod
    def new_vcalendar(prodid: str = PRODID, calscale: str = CALSCALE, method: str | None = None) -> Calendar:
        """Create a VCALENDAR envelope with the mandatory RFC 5545 header properties.

        ``method`` adds the iTIP METHOD property (RFC 5546) for transport messages (iMIP, free/busy
        reply); leave it None for plain calendar documents.
        """
        cal: Calendar = Calendar()
        cal.add("prodid", prodid)
        cal.add("version", ICAL_VERSION)
        cal.add("calscale", calscale)
        if method:
            cal.add("method", method)
        return cal

    @staticmethod
    def add_timezones(cal: Calendar) -> None:
        """Add the VTIMEZONE of each time zone the components of cal name, before them, as add_missing_timezones of
        icalendar does, but built once per name: it takes a few milliseconds, for each object of a report."""
        for tzid in sorted(cal.get_missing_tzids()):
            timezone: Timezone | None = EnvelopeIcal._timezone(tzid)
            if timezone is not None:
                cal.subcomponents.insert(len(cal.timezones), timezone)

    @staticmethod
    @lru_cache(maxsize=64)
    def _timezone(tzid: str) -> Timezone | None:
        """Return the VTIMEZONE of a time zone, None for an unknown one, with one RDATE per date: Thunderbird reads the
        first date of an RDATE only. It is shared by the calendars written, which only read it."""
        try:
            timezone: Timezone = Timezone.from_tzid(tzid)
        except ValueError:
            return None
        for observance in timezone.subcomponents:
            rdates: vDDDLists | None = observance.pop("RDATE", None)
            for rdate in rdates.dts if rdates is not None else []:
                observance.add("rdate", rdate.dt)
        return timezone

    @staticmethod
    def read_method(text: str) -> str | None:
        """Return the iTIP METHOD property (uppercased) of a VCALENDAR string, or None when absent.

        Non-raising on malformed input: used as a cheap probe to recognise an iMIP attachment before
        committing to full processing.
        """
        try:
            cal: Component = ParserIcal.parse(text)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger_calendar.warning("Failed to read the method of a VCALENDAR: %.200r", exc)
            return None
        method = cal.get("method")
        return str(method).upper() if method else None
