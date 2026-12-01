from __future__ import annotations

from icalendar.parser import Contentlines

from app.module.calendar.serializer.IcalConst import COMP_VCALENDAR, COMP_VTIMEZONE
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_calendar
from app.utils.serializer.Deserializer import Deserializer


class CalCalendarTimezoneDeserializerIcal(Deserializer[str, str]):
    """Deserializes the VCALENDAR of a time zone, as CalCalendarTimezoneSerializerIcal writes it, into the name of
    this time zone.

    The content lines are read one by one, without Calendar.from_ical: it keeps a time zone it does not know for the
    whole process, then used for the events of every user, and computing its rules may never end. The rules are thus
    neither returned nor checked: a time zone whose name is not an IANA one cannot be computed, a known gap with
    RFC 4791 section 9.8.
    """

    _TIMEZONE: list[str] = [COMP_VCALENDAR, COMP_VTIMEZONE]
    _RULES: frozenset[str] = frozenset({"STANDARD", "DAYLIGHT"})
    _RULE_PROPERTIES: frozenset[str] = frozenset({"DTSTART", "TZOFFSETFROM", "TZOFFSETTO"})

    def deserialize(self, data: str) -> str:
        """Return the name of the time zone, as received.

        Raises RequestException for a text that is not one VCALENDAR, holding one VTIMEZONE with its name and its
        rules, whose required properties are present (RFC 5545 section 3.6.5).
        """
        path: list[str] = []
        roots: list[str] = []
        timezones: int = 0
        names: list[str] = []
        rules: list[set[str]] = []
        for name, value in self._lines(data):
            in_timezone: bool = path == self._TIMEZONE
            if name == "BEGIN":
                path.append(value.upper())
                if len(path) == 1:
                    roots.append(path[0])
                elif path == self._TIMEZONE:
                    timezones += 1
                elif in_timezone and path[-1] in self._RULES:
                    rules.append(set())
            elif name == "END":
                if not path or path.pop() != value.upper():
                    raise RequestException(error=err.ERROR_CALENDAR_ICS_PARSE_FAILED)
            elif in_timezone and name == "TZID":
                names.append(value)
            elif len(path) == 3 and path[:2] == self._TIMEZONE and path[2] in self._RULES:
                rules[-1].add(name)
        if path or roots != [COMP_VCALENDAR] or timezones != 1 or len(names) != 1 or not names[0]:
            raise RequestException(error=err.ERROR_CALENDAR_ICS_PARSE_FAILED)
        if not rules or not all(self._RULE_PROPERTIES <= rule for rule in rules):
            raise RequestException(error=err.ERROR_CALENDAR_ICS_PARSE_FAILED)
        return names[0]

    @staticmethod
    def _lines(data: str) -> list[tuple[str, str]]:
        """Return the name, in upper case, and the value of the content lines, unfolded.

        Raises RequestException for a line that is not one of iCalendar.
        """
        lines: list[tuple[str, str]] = []
        try:
            for line in Contentlines.from_ical(data):
                if line:
                    name, _, value = line.parts()
                    lines.append((name.upper(), value))
        except ValueError as ex:
            logger_calendar.warning("Failed to parse the VCALENDAR of a time zone: %.200r", ex)
            raise RequestException(error=err.ERROR_CALENDAR_ICS_PARSE_FAILED) from ex
        return lines
