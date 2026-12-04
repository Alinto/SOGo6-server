from __future__ import annotations

import re
from calendar import monthrange
from threading import Lock
from typing import cast

from icalendar import Calendar, vRecur
from icalendar.parser import Contentline, Contentlines
from icalendar.timezone import tzp

from app.module.calendar.serializer.IcalConst import COMP_VTIMEZONE
from app.utils.datetime.DateTimeUtils import iana_tz_names


class ParserIcal:
    """Parses the iCalendar texts received, the only place calling Calendar.from_ical. Without precaution, it reads a
    text on one line as the path of a file, keeps the time zones it does not know for the next texts of any user, and
    computes their rules for each date, however many times they recur.
    """

    # Values a part of the RRULE of a time zone may have: it recurs once a year, as Outlook, Lotus or Apple write it
    _RRULE_PARTS: dict[str, int] = {
        "FREQ": 1,
        "INTERVAL": 1,
        "UNTIL": 1,
        "COUNT": 1,
        "WKST": 1,
        "BYMONTH": 1,
        "BYDAY": 1,
        "BYMONTHDAY": 7,
        "BYHOUR": 1,
        "BYMINUTE": 1,
        "BYSECOND": 1,
    }
    # Limits of one time zone. Outlook starts the rules of every time zone in 1601.
    _MAX_CHARS: int = 100_000
    _MAX_COMPONENTS: int = 200
    _MAX_RRULES: int = 12
    _MAX_RDATES: int = 500
    _MIN_YEAR: str = "1601"
    # Limits of a text: the time zones to compute, their RRULE, and the dates they are computed for, each rule being
    # unrolled up to their year
    _MAX_TEXT_TIMEZONES: int = 100
    _MAX_TEXT_RRULES: int = 200
    _MAX_TEXT_DATES: int = 20_000
    _MAX_TEXT_YEAR: str = "2200"
    # Controls a text holds only as its line breaks, besides HTAB (RFC 5545 section 3.1): a NUL could not be stored
    _CONTROL_CHARS: re.Pattern[str] = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

    # The time zones the library keeps are the ones of the text being parsed, by one thread at a time
    _lock: Lock = Lock()

    @staticmethod
    def parse(text: str) -> Calendar:
        """
        Parse a VCALENDAR.

        :param text: The text received
        :type text: str
        :raises ValueError: for a malformed text, a control character, or a time zone that would be too long to
            compute
        :return: The VCALENDAR
        :rtype: Calendar
        """
        if ParserIcal._CONTROL_CHARS.search(text):
            raise ValueError("Control character")
        # Bytes are never read as the path of a file
        data: bytes = text.encode("utf-8")
        lines: list[Contentline] = Contentlines.from_ical(data)
        timezones: list[list[tuple[str, str]]] = ParserIcal._timezones(lines)
        unknown: list[list[tuple[str, str]]] = [zone for zone in timezones if not ParserIcal._is_known(zone)]
        if unknown:
            ParserIcal._check_text(lines=lines, timezones=unknown)
        for timezone in unknown:
            ParserIcal._check_timezone(timezone)
        with ParserIcal._lock:
            try:
                calendar: Calendar = cast(Calendar, Calendar.from_ical(data))
            except AttributeError as ex:
                # Raised by the library for a time zone with several names, or closed by the end of another component
                raise ValueError("Malformed time zone") from ex
            finally:
                tzp.use_default()
        if len(calendar.walk(COMP_VTIMEZONE)) != len(timezones):
            # One was not checked, nested in another one or read in another way by the library
            raise ValueError("Time zone not recognized")
        return calendar

    @staticmethod
    def _timezones(lines: list[Contentline]) -> list[list[tuple[str, str]]]:
        """Return the name and the value of the lines of each VTIMEZONE. The other lines are not split: it takes time.

        :raises ValueError: for a malformed line, one holding a line break, a component of a VTIMEZONE that is not
            closed, or a VTIMEZONE too long
        """
        timezones: list[list[tuple[str, str]]] = []
        path: list[str] = []
        chars: int = 0
        for line in lines:
            # As the library does, the spaces of a name are ignored
            begins: bool = "".join(line.partition(":")[0].partition(";")[0].split()).upper() == "BEGIN"
            if not line or (not path and not begins):
                continue
            name, _, value = line.parts()
            name = name.upper()
            if name == "BEGIN" and (path or value.upper() == COMP_VTIMEZONE):
                path.append(value.upper())
                if len(path) == 1:
                    timezones.append([])
                    chars = 0
            elif name == "END" and path.pop() != value.upper():
                raise ValueError("Component of a time zone not closed")
            if path:
                # dateutil, which computes the rules, splits the lines at more characters
                if len(line.splitlines()) > 1:
                    raise ValueError("Line break in a time zone")
                chars += len(line)
                if chars > ParserIcal._MAX_CHARS:
                    raise ValueError("Time zone too long")
                timezones[-1].append((name, value))
        return timezones

    @staticmethod
    def _is_known(timezone: list[tuple[str, str]]) -> bool:
        """Return whether the library knows a time zone by its name: its rules are then never computed."""
        names: list[str] = [tzp.clean_timezone_id(value) for name, value in timezone if name == "TZID"]
        return len(names) == 1 and names[0] in iana_tz_names()

    @staticmethod
    def _check_text(lines: list[Contentline], timezones: list[list[tuple[str, str]]]) -> None:
        """Check that a text does not hold too many time zones to compute, rules in them, or dates to compute: the ones
        whose TZID is not an IANA name.

        :raises ValueError: for a text holding too many, or a date too far
        """
        rrules: int = sum(name == "RRULE" for timezone in timezones for name, _ in timezone)
        dates: int = 0
        for line in lines:
            if "TZID" not in line.upper():
                continue
            try:
                _, params, value = line.parts()
            except ValueError:
                # Skipped in an event by the library, refused elsewhere
                continue
            tzid: str | list[str] | None = params.get("TZID")
            if tzid is not None and tzp.clean_timezone_id(str(tzid)) not in iana_tz_names():
                # A period is two dates, or a date and its duration
                values: list[str] = value.replace("/", ",").split(",")
                dates += len(values)
                if any(date[:4] > ParserIcal._MAX_TEXT_YEAR and date[0] != "P" for date in values):
                    raise ValueError("Date too far to be computed")
        if (
            len(timezones) > ParserIcal._MAX_TEXT_TIMEZONES
            or rrules > ParserIcal._MAX_TEXT_RRULES
            or dates > ParserIcal._MAX_TEXT_DATES
        ):
            raise ValueError("Too many time zones, rules or dates to compute")

    @staticmethod
    def _check_timezone(timezone: list[tuple[str, str]]) -> None:
        """Check that the rules of a time zone can be computed in a short time.

        :raises ValueError: for a time zone that cannot
        """
        components: int = 0
        rrules: int = 0
        rdates: int = 0
        for name, value in timezone:
            if name == "BEGIN":
                components += 1
            elif name == "RRULE":
                rrules += 1
                ParserIcal._check_rrule(value)
            elif name in ("RDATE", "EXDATE"):
                rdates += 1 + value.count(",")
            elif name == "EXRULE" or (name == "DTSTART" and value < ParserIcal._MIN_YEAR):
                raise ValueError("Rule of a time zone not supported")
        if (
            components > ParserIcal._MAX_COMPONENTS
            or rrules > ParserIcal._MAX_RRULES
            or rdates > ParserIcal._MAX_RDATES
        ):
            raise ValueError("Too many rules in a time zone")

    @staticmethod
    def _check_rrule(value: str) -> None:
        """Check that the RRULE of a time zone recurs once a year at most, on a day that exists: dateutil looks for
        the other ones until the year 9999.

        :raises ValueError: for another RRULE
        """
        rrule: vRecur = vRecur.from_ical(value)
        yearly: bool = rrule.get("FREQ") == ["YEARLY"] and rrule.get("INTERVAL", [1])[0] >= 1
        few_values: bool = all(len(values) <= ParserIcal._RRULE_PARTS.get(part, 0) for part, values in rrule.items())
        if not (yearly and few_values and ParserIcal._is_one_day(rrule)):
            raise ValueError("Rule of a time zone not supported")

    @staticmethod
    def _is_one_day(rrule: vRecur) -> bool:
        """Return whether a yearly RRULE recurs on one day that exists: the one of its DTSTART, a day of a month, or a
        day of the week, by its rank in the month or the days of the month it is on."""
        days: list[int] = [abs(int(day)) for day in rrule.get("BYMONTHDAY", [])]
        ranks: list[int] = [abs(day.relative or 0) for day in rrule.get("BYDAY", [])]
        if not days and not ranks:
            return "BYMONTH" not in rrule
        month: int = int(rrule.get("BYMONTH", [0])[0])
        if not 1 <= month <= 12:
            return False
        if not ranks:
            return len(days) == 1 and 1 <= days[0] <= monthrange(2000, month)[1]
        if not days:
            return 1 <= ranks[0] <= 5
        return ranks[0] == 0 and all(1 <= day <= monthrange(2000, month)[1] for day in days)
