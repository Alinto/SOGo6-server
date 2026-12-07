"""Constants of the WebDAV, CalDAV and CardDAV protocols, shared by the DAV server and DAV clients.

Element and property names use the Clark notation of ElementTree: "{namespace}name".
"""

# XML namespaces (RFC 4918 section 21.2, RFC 4791 section 1.2, RFC 6352 section 2), plus the extensions of
# CalendarServer (getctag) and Apple (calendar color) that clients rely on.
NS_DAV: str = "DAV:"
NS_CALDAV: str = "urn:ietf:params:xml:ns:caldav"
NS_CARDDAV: str = "urn:ietf:params:xml:ns:carddav"
NS_CALENDARSERVER: str = "http://calendarserver.org/ns/"
NS_APPLE_ICAL: str = "http://apple.com/ns/ical/"

# Prefixes of the namespaces in the responses. Clients log the responses: fixed prefixes keep these logs
# readable, where ElementTree would number them (ns0, ns1...).
NS_PREFIXES: dict[str, str] = {
    "D": NS_DAV,
    "C": NS_CALDAV,
    "CR": NS_CARDDAV,
    "CS": NS_CALENDARSERVER,
    "IC": NS_APPLE_ICAL,
}

# Elements of a PROPFIND request (RFC 4918 section 14).
DAV_PROPFIND: str = "{DAV:}propfind"
DAV_ALLPROP: str = "{DAV:}allprop"
DAV_PROPNAME: str = "{DAV:}propname"
DAV_PROP: str = "{DAV:}prop"
DAV_INCLUDE: str = "{DAV:}include"

# Elements of a PROPPATCH request (RFC 4918 section 14), whose prop elements are the ones of a PROPFIND.
DAV_PROPERTYUPDATE: str = "{DAV:}propertyupdate"
DAV_SET: str = "{DAV:}set"
DAV_REMOVE: str = "{DAV:}remove"

# Elements of a multistatus response (RFC 4918 section 14).
DAV_MULTISTATUS: str = "{DAV:}multistatus"
DAV_RESPONSE: str = "{DAV:}response"
DAV_HREF: str = "{DAV:}href"
DAV_PROPSTAT: str = "{DAV:}propstat"
DAV_STATUS: str = "{DAV:}status"

# Properties locating the account of the user (RFC 4918 section 15, RFC 5397 section 3, RFC 3744 section 4,
# RFC 4791 section 6.2.1, RFC 6638 section 2.4.1, RFC 6352 section 7.1.1).
DAV_RESOURCETYPE: str = "{DAV:}resourcetype"
DAV_DISPLAYNAME: str = "{DAV:}displayname"
DAV_CURRENT_USER_PRINCIPAL: str = "{DAV:}current-user-principal"
DAV_PRINCIPAL_URL: str = "{DAV:}principal-URL"
DAV_ALTERNATE_URI_SET: str = "{DAV:}alternate-URI-set"
DAV_GROUP_MEMBERSHIP: str = "{DAV:}group-membership"
CALDAV_CALENDAR_HOME_SET: str = "{urn:ietf:params:xml:ns:caldav}calendar-home-set"
CALDAV_CALENDAR_USER_ADDRESS_SET: str = "{urn:ietf:params:xml:ns:caldav}calendar-user-address-set"
CARDDAV_ADDRESSBOOK_HOME_SET: str = "{urn:ietf:params:xml:ns:carddav}addressbook-home-set"

# Properties of a resource that is not a collection (RFC 4918 sections 15.4, 15.5 and 15.6).
DAV_GETCONTENTLENGTH: str = "{DAV:}getcontentlength"
DAV_GETCONTENTTYPE: str = "{DAV:}getcontenttype"
DAV_GETETAG: str = "{DAV:}getetag"

# Properties defined by WebDAV (RFC 4918 section 15), the only live properties an allprop returns (RFC 4918
# section 9.1): the specifications of the other ones ask not to return them (RFC 3253, RFC 3744, RFC 4791,
# RFC 6352, RFC 6638) or leave it to the server (RFC 5397).
DAV_ALLPROP_PROPERTIES: frozenset[str] = frozenset(
    {
        "{DAV:}creationdate",
        DAV_DISPLAYNAME,
        "{DAV:}getcontentlanguage",
        DAV_GETCONTENTLENGTH,
        DAV_GETCONTENTTYPE,
        DAV_GETETAG,
        "{DAV:}getlastmodified",
        "{DAV:}lockdiscovery",
        DAV_RESOURCETYPE,
        "{DAV:}supportedlock",
    }
)

# Properties of a calendar collection (RFC 4791 section 5.2), plus the change tag of CalendarServer and the color
# of Apple.
CALDAV_CALENDAR_DESCRIPTION: str = "{urn:ietf:params:xml:ns:caldav}calendar-description"
CALDAV_CALENDAR_TIMEZONE: str = "{urn:ietf:params:xml:ns:caldav}calendar-timezone"
CALDAV_SUPPORTED_CALENDAR_COMPONENT_SET: str = "{urn:ietf:params:xml:ns:caldav}supported-calendar-component-set"
CALDAV_COMP: str = "{urn:ietf:params:xml:ns:caldav}comp"
CALENDARSERVER_GETCTAG: str = "{http://calendarserver.org/ns/}getctag"
APPLE_ICAL_CALENDAR_COLOR: str = "{http://apple.com/ns/ical/}calendar-color"

# Whether the objects of a calendar make its owner busy, and its two values (RFC 6638 section 9.1).
CALDAV_SCHEDULE_CALENDAR_TRANSP: str = "{urn:ietf:params:xml:ns:caldav}schedule-calendar-transp"
CALDAV_OPAQUE: str = "{urn:ietf:params:xml:ns:caldav}opaque"
CALDAV_TRANSPARENT: str = "{urn:ietf:params:xml:ns:caldav}transparent"

# Privileges of a resource (RFC 3744 sections 3, 5.3 and 5.4, RFC 4791 section 6.1).
DAV_SUPPORTED_PRIVILEGE_SET: str = "{DAV:}supported-privilege-set"
DAV_SUPPORTED_PRIVILEGE: str = "{DAV:}supported-privilege"
DAV_CURRENT_USER_PRIVILEGE_SET: str = "{DAV:}current-user-privilege-set"
DAV_PRIVILEGE: str = "{DAV:}privilege"
DAV_ABSTRACT: str = "{DAV:}abstract"
DAV_DESCRIPTION: str = "{DAV:}description"
DAV_READ: str = "{DAV:}read"
DAV_WRITE: str = "{DAV:}write"
DAV_WRITE_PROPERTIES: str = "{DAV:}write-properties"
DAV_WRITE_CONTENT: str = "{DAV:}write-content"
DAV_BIND: str = "{DAV:}bind"
DAV_UNBIND: str = "{DAV:}unbind"
DAV_WRITE_ACL: str = "{DAV:}write-acl"
CALDAV_READ_FREE_BUSY: str = "{urn:ietf:params:xml:ns:caldav}read-free-busy"

# Language attribute of the descriptions (XML 1.0 section 2.12).
XML_LANG: str = "{http://www.w3.org/XML/1998/namespace}lang"

# RFC 3744 section 5.3 requires the language of every privilege description (xml:lang). The descriptions are
# written in the code, in English, and not translated after Accept-Language: one language for all of them.
DAV_DESCRIPTION_LANGUAGE: str = "en"

# Resource types (RFC 4918 section 14.3, RFC 3744 section 4, RFC 4791 section 4.2).
DAV_COLLECTION: str = "{DAV:}collection"
DAV_PRINCIPAL: str = "{DAV:}principal"
CALDAV_CALENDAR: str = "{urn:ietf:params:xml:ns:caldav}calendar"

# Body of an error response and the conditions it names (RFC 4918 sections 14.5 and 16, RFC 3253 section 3.6,
# RFC 4791 sections 5.3.2.1 and 7.8).
DAV_ERROR: str = "{DAV:}error"
DAV_PROPFIND_FINITE_DEPTH: str = "{DAV:}propfind-finite-depth"
DAV_SUPPORTED_REPORT: str = "{DAV:}supported-report"
# Privileges lacking, each one with its resource (RFC 3744 section 7.1.1).
DAV_NEED_PRIVILEGES: str = "{DAV:}need-privileges"
DAV_RESOURCE: str = "{DAV:}resource"
CALDAV_SUPPORTED_FILTER: str = "{urn:ietf:params:xml:ns:caldav}supported-filter"
CALDAV_VALID_FILTER: str = "{urn:ietf:params:xml:ns:caldav}valid-filter"
CALDAV_SUPPORTED_CALENDAR_DATA: str = "{urn:ietf:params:xml:ns:caldav}supported-calendar-data"
CALDAV_VALID_CALENDAR_DATA: str = "{urn:ietf:params:xml:ns:caldav}valid-calendar-data"
CALDAV_VALID_CALENDAR_OBJECT_RESOURCE: str = "{urn:ietf:params:xml:ns:caldav}valid-calendar-object-resource"
CALDAV_NO_UID_CONFLICT: str = "{urn:ietf:params:xml:ns:caldav}no-uid-conflict"
CALDAV_ALLOWED_ATTENDEE_CHANGE: str = "{urn:ietf:params:xml:ns:caldav}allowed-attendee-scheduling-object-change"
# A property of the calendars as well (RFC 4791 section 5.2.5)
CALDAV_MAX_RESOURCE_SIZE: str = "{urn:ietf:params:xml:ns:caldav}max-resource-size"

# Report of CalDAV and the iCalendar it answers for each resource, written as a property without being one: never
# answered by a PROPFIND (RFC 4791 sections 7.9 and 9.6).
CALDAV_CALENDAR_MULTIGET: str = "{urn:ietf:params:xml:ns:caldav}calendar-multiget"
CALDAV_CALENDAR_DATA: str = "{urn:ietf:params:xml:ns:caldav}calendar-data"
# Child of calendar-data asking the instances of the recurrences over a time range (RFC 4791 section 9.6.5)
CALDAV_EXPAND: str = "{urn:ietf:params:xml:ns:caldav}expand"

# Report of CalDAV on the objects a filter selects (RFC 4791 section 7.8).
CALDAV_CALENDAR_QUERY: str = "{urn:ietf:params:xml:ns:caldav}calendar-query"

# Report of CalDAV on the busy time of a calendar over a time range (RFC 4791 section 7.10).
CALDAV_FREE_BUSY_QUERY: str = "{urn:ietf:params:xml:ns:caldav}free-busy-query"

# Report on the properties of a resource and of the resources their hrefs name, and the property it asks, whose
# namespace is DAV: without attribute (RFC 3253 section 3.8).
DAV_EXPAND_PROPERTY: str = "{DAV:}expand-property"
DAV_PROPERTY: str = "{DAV:}property"
DAV_NAMESPACE: str = "DAV:"

# Filter of a report calendar-query, on the components of the calendar objects, nested in their VCALENDAR, and on
# their properties (RFC 4791 sections 9.7 and 9.9).
CALDAV_FILTER: str = "{urn:ietf:params:xml:ns:caldav}filter"
CALDAV_COMP_FILTER: str = "{urn:ietf:params:xml:ns:caldav}comp-filter"
CALDAV_PROP_FILTER: str = "{urn:ietf:params:xml:ns:caldav}prop-filter"
CALDAV_TIME_RANGE: str = "{urn:ietf:params:xml:ns:caldav}time-range"
ICAL_VCALENDAR: str = "VCALENDAR"
# Time zone of a report calendar-query, as iCalendar text (RFC 4791 section 9.8)
CALDAV_TIMEZONE: str = "{urn:ietf:params:xml:ns:caldav}timezone"

# Components a calendar holds (RFC 4791 section 5.2.3), the only ones its objects are filtered by.
CALDAV_COMPONENTS: tuple[str, ...] = ("VEVENT", "VTODO")

# Type of the content of a calendar object (RFC 4791 section 4.1), and the charsets it is received in, UTF-8 when the
# client names none (RFC 5545 sections 3.1.4 and 6).
CALDAV_CALENDAR_MEDIA_TYPE: str = "text/calendar"
ICAL_DEFAULT_CHARSET: str = "utf-8"
ICAL_CHARSETS: frozenset[str] = frozenset({ICAL_DEFAULT_CHARSET, "us-ascii"})

# Reports served on a resource (RFC 3253 section 3.1.5), each one named in a supported-report element.
DAV_SUPPORTED_REPORT_SET: str = "{DAV:}supported-report-set"
DAV_REPORT: str = "{DAV:}report"
