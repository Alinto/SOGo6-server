"""
iCalendar RFC 5545 constants shared between the serializer and deserializer.
"""

# Product identifier emitted in PRODID property
PRODID = "-//SOGo//CalCalendarSerializer//EN"

# iCalendar standard version
ICAL_VERSION = "2.0"

# Calendar scale (only GREGORIAN is supported)
CALSCALE = "GREGORIAN"

# Component names - used to identify components during parsing
COMP_VCALENDAR = "VCALENDAR"
COMP_VEVENT = "VEVENT"
COMP_VTIMEZONE = "VTIMEZONE"
COMP_VALARM = "VALARM"
COMP_VTODO = "VTODO"
COMP_VJOURNAL = "VJOURNAL"
COMP_VFREEBUSY = "VFREEBUSY"

# Names never kept in the extra_properties of an event or a task, nor written from them: the delimiters of a component,
# and the properties read into the fields of the event and written from them
EVENT_MAPPED_PROPS: frozenset[str] = frozenset({
    "BEGIN", "END",
    "UID", "SUMMARY", "DESCRIPTION", "LOCATION", "URL", "SEQUENCE", "PRIORITY", "CATEGORIES", "COLOR",
    "X-APPLE-CALENDAR-COLOR",
    "DTSTART", "DTEND", "DUE", "DURATION", "DTSTAMP", "CREATED", "LAST-MODIFIED", "COMPLETED", "PERCENT-COMPLETE",
    "STATUS", "CLASS", "TRANSP",
    "RRULE", "RDATE", "EXDATE", "RECURRENCE-ID",
    "ORGANIZER", "ATTENDEE", "ATTACH", "RELATED-TO",
})

# Names of the properties of a VALARM a reminder holds, and which CalEventSerializerIcal writes from it: its other
# properties are kept as they are, as ACKNOWLEDGED and UID that clients write to remember an alarm dismissed (RFC 9074)
ALARM_WRITTEN_PROPS: frozenset[str] = frozenset({
    "BEGIN", "END", "ACTION", "TRIGGER", "DESCRIPTION", "SUMMARY", "ATTENDEE",
})

# Parameter of an ATTENDEE in which Apple Calendar writes the time its attendee proposes instead, the new start in UTC
# (TO-ALL-PROPOSED-NEW-TIME="DTSTART:20261213T173000Z;STATUS:;"), what an iTIP COUNTER carries (RFC 5546 section 3.2.7)
PROPOSED_NEW_TIME_PARAM: str = "TO-ALL-PROPOSED-NEW-TIME"
