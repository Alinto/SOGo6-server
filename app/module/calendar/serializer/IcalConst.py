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
