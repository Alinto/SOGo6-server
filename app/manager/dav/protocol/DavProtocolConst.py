"""Constants of the WebDAV, CalDAV and CardDAV protocols, shared by the DAV server and DAV clients.

The elements of the grammar of the requests and responses are named in the Clark notation of ElementTree,
"{namespace}name". The names a model holds, of properties, resource types, reports, privileges and conditions, are
DavName.
"""

from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.enums.DavComponent import DavComponent
from app.manager.dav.protocol.model.DavPrivilege import DavPrivilege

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

# Most hrefs of a multiget report and most properties of a prop or include element, beyond which a request is refused:
# a response holds each href, and each property for each resource, a PROPFIND of Depth 1 for each member. Clients ask
# a few dozens of each; the same href or property named twice is counted once.
DAV_MAX_HREFS: int = 1000
DAV_MAX_PROPERTIES: int = 200
# Most conditions of the filter of an addressbook-query, each one evaluated on each card of the address book, and
# longest text of a text-match, folded for each property of each card
DAV_MAX_FILTERS: int = 100
DAV_MAX_TEXT_MATCH: int = 1000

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

# Elements of the body of a MKCALENDAR request and of an extended MKCOL request, whose set elements are the ones of a
# PROPPATCH, and of the response to a refused extended MKCOL (RFC 4791 section 5.3.1, RFC 5689 sections 3 and 5.1).
CALDAV_MKCALENDAR: str = "{urn:ietf:params:xml:ns:caldav}mkcalendar"
DAV_MKCOL: str = "{DAV:}mkcol"
DAV_MKCOL_RESPONSE: str = "{DAV:}mkcol-response"

# Elements of a multistatus response (RFC 4918 section 14).
DAV_MULTISTATUS: str = "{DAV:}multistatus"
DAV_RESPONSE: str = "{DAV:}response"
DAV_HREF: str = "{DAV:}href"
# Characters a path segment allows as they are in a URI path (RFC 3986 section 3.3): the others are percent-encoded,
# the "@" of the logins staying readable.
DAV_PATH_SAFE: str = "/@:!$&'()*+,;="
DAV_PROPSTAT: str = "{DAV:}propstat"
DAV_STATUS: str = "{DAV:}status"

# Properties locating the account of the user (RFC 4918 section 15, RFC 5397 section 3, RFC 3744 section 4,
# RFC 4791 section 6.2.1, RFC 6638 section 2.4.1, RFC 6352 section 7.1.1).
DAV_RESOURCETYPE: DavName = DavName(namespace=NS_DAV, name="resourcetype")
DAV_DISPLAYNAME: DavName = DavName(namespace=NS_DAV, name="displayname")
DAV_CURRENT_USER_PRINCIPAL: DavName = DavName(namespace=NS_DAV, name="current-user-principal")
DAV_PRINCIPAL_URL: DavName = DavName(namespace=NS_DAV, name="principal-URL")
DAV_ALTERNATE_URI_SET: DavName = DavName(namespace=NS_DAV, name="alternate-URI-set")
DAV_GROUP_MEMBERSHIP: DavName = DavName(namespace=NS_DAV, name="group-membership")
CALDAV_CALENDAR_HOME_SET: DavName = DavName(namespace=NS_CALDAV, name="calendar-home-set")
CALDAV_CALENDAR_USER_ADDRESS_SET: DavName = DavName(namespace=NS_CALDAV, name="calendar-user-address-set")
CARDDAV_ADDRESSBOOK_HOME_SET: DavName = DavName(namespace=NS_CARDDAV, name="addressbook-home-set")

# Properties of a resource that is not a collection (RFC 4918 sections 15.4, 15.5 and 15.6).
DAV_GETCONTENTLENGTH: DavName = DavName(namespace=NS_DAV, name="getcontentlength")
DAV_GETCONTENTTYPE: DavName = DavName(namespace=NS_DAV, name="getcontenttype")
DAV_GETETAG: DavName = DavName(namespace=NS_DAV, name="getetag")

# Properties defined by WebDAV (RFC 4918 section 15), the only live properties an allprop returns (RFC 4918
# section 9.1): the specifications of the other ones ask not to return them (RFC 3253, RFC 3744, RFC 4791,
# RFC 6352, RFC 6638) or leave it to the server (RFC 5397).
DAV_ALLPROP_PROPERTIES: frozenset[DavName] = frozenset(
    {
        DavName(namespace=NS_DAV, name="creationdate"),
        DAV_DISPLAYNAME,
        DavName(namespace=NS_DAV, name="getcontentlanguage"),
        DAV_GETCONTENTLENGTH,
        DAV_GETCONTENTTYPE,
        DAV_GETETAG,
        DavName(namespace=NS_DAV, name="getlastmodified"),
        DavName(namespace=NS_DAV, name="lockdiscovery"),
        DAV_RESOURCETYPE,
        DavName(namespace=NS_DAV, name="supportedlock"),
    }
)

# Properties of a calendar collection (RFC 4791 section 5.2), plus the change tag of CalendarServer and the color
# of Apple.
CALDAV_CALENDAR_DESCRIPTION: DavName = DavName(namespace=NS_CALDAV, name="calendar-description")
CALDAV_CALENDAR_TIMEZONE: DavName = DavName(namespace=NS_CALDAV, name="calendar-timezone")
CALDAV_SUPPORTED_CALENDAR_COMPONENT_SET: DavName = DavName(namespace=NS_CALDAV, name="supported-calendar-component-set")
CALDAV_COMP: str = "{urn:ietf:params:xml:ns:caldav}comp"
CALENDARSERVER_GETCTAG: DavName = DavName(namespace=NS_CALENDARSERVER, name="getctag")
APPLE_ICAL_CALENDAR_COLOR: DavName = DavName(namespace=NS_APPLE_ICAL, name="calendar-color")
APPLE_ICAL_CALENDAR_ORDER: DavName = DavName(namespace=NS_APPLE_ICAL, name="calendar-order")

# Whether the objects of a calendar make its owner busy, and its two values (RFC 6638 section 9.1).
CALDAV_SCHEDULE_CALENDAR_TRANSP: DavName = DavName(namespace=NS_CALDAV, name="schedule-calendar-transp")
CALDAV_SCHEDULE_TAG: DavName = DavName(namespace=NS_CALDAV, name="schedule-tag")
CALDAV_OPAQUE: str = "{urn:ietf:params:xml:ns:caldav}opaque"
CALDAV_TRANSPARENT: str = "{urn:ietf:params:xml:ns:caldav}transparent"

# Privileges of a resource (RFC 3744 sections 3, 5.3 and 5.4, RFC 4791 section 6.1).
DAV_SUPPORTED_PRIVILEGE_SET: DavName = DavName(namespace=NS_DAV, name="supported-privilege-set")
DAV_SUPPORTED_PRIVILEGE: str = "{DAV:}supported-privilege"
DAV_CURRENT_USER_PRIVILEGE_SET: DavName = DavName(namespace=NS_DAV, name="current-user-privilege-set")
DAV_PRIVILEGE: str = "{DAV:}privilege"
DAV_ABSTRACT: str = "{DAV:}abstract"
DAV_DESCRIPTION: str = "{DAV:}description"
DAV_READ: DavPrivilege = DavPrivilege(name=DavName(namespace=NS_DAV, name="read"))
DAV_WRITE: DavPrivilege = DavPrivilege(name=DavName(namespace=NS_DAV, name="write"))
DAV_WRITE_PROPERTIES: DavPrivilege = DavPrivilege(name=DavName(namespace=NS_DAV, name="write-properties"))
DAV_WRITE_CONTENT: DavPrivilege = DavPrivilege(name=DavName(namespace=NS_DAV, name="write-content"))
DAV_BIND: DavPrivilege = DavPrivilege(name=DavName(namespace=NS_DAV, name="bind"))
DAV_UNBIND: DavPrivilege = DavPrivilege(name=DavName(namespace=NS_DAV, name="unbind"))
DAV_WRITE_ACL: DavPrivilege = DavPrivilege(name=DavName(namespace=NS_DAV, name="write-acl"))
CALDAV_READ_FREE_BUSY: DavPrivilege = DavPrivilege(name=DavName(namespace=NS_CALDAV, name="read-free-busy"))
# Privileges of sending scheduling messages from the scheduling outbox: the aggregate and the ones it holds, sending
# invitations, sending replies and asking the busy time of calendar users by a POST (RFC 6638 sections 6.2 and 6.3)
CALDAV_SCHEDULE_SEND: DavPrivilege = DavPrivilege(name=DavName(namespace=NS_CALDAV, name="schedule-send"))
CALDAV_SCHEDULE_SEND_INVITE: DavPrivilege = DavPrivilege(name=DavName(namespace=NS_CALDAV, name="schedule-send-invite"))
CALDAV_SCHEDULE_SEND_REPLY: DavPrivilege = DavPrivilege(name=DavName(namespace=NS_CALDAV, name="schedule-send-reply"))
CALDAV_SCHEDULE_SEND_FREEBUSY: DavPrivilege = DavPrivilege(
    name=DavName(namespace=NS_CALDAV, name="schedule-send-freebusy")
)
# Privileges of delivering scheduling messages to the scheduling inbox: the aggregate and the ones it holds,
# invitations, replies and busy time requests (RFC 6638 sections 6.1 and 6.3)
CALDAV_SCHEDULE_DELIVER: DavPrivilege = DavPrivilege(name=DavName(namespace=NS_CALDAV, name="schedule-deliver"))
CALDAV_SCHEDULE_DELIVER_INVITE: DavPrivilege = DavPrivilege(
    name=DavName(namespace=NS_CALDAV, name="schedule-deliver-invite")
)
CALDAV_SCHEDULE_DELIVER_REPLY: DavPrivilege = DavPrivilege(
    name=DavName(namespace=NS_CALDAV, name="schedule-deliver-reply")
)
CALDAV_SCHEDULE_QUERY_FREEBUSY: DavPrivilege = DavPrivilege(
    name=DavName(namespace=NS_CALDAV, name="schedule-query-freebusy")
)

# Language attribute of the descriptions (XML 1.0 section 2.12).
XML_LANG: str = "{http://www.w3.org/XML/1998/namespace}lang"

# RFC 3744 section 5.3 requires the language of every privilege description (xml:lang). The descriptions are
# written in the code, in English, and not translated after Accept-Language: one language for all of them.
DAV_DESCRIPTION_LANGUAGE: str = "en"

# Resource types (RFC 4918 section 14.3, RFC 3744 section 4, RFC 4791 section 4.2).
DAV_COLLECTION: DavName = DavName(namespace=NS_DAV, name="collection")
DAV_PRINCIPAL: DavName = DavName(namespace=NS_DAV, name="principal")
CALDAV_CALENDAR: DavName = DavName(namespace=NS_CALDAV, name="calendar")
CALDAV_SCHEDULE_OUTBOX: DavName = DavName(namespace=NS_CALDAV, name="schedule-outbox")
CALDAV_SCHEDULE_INBOX: DavName = DavName(namespace=NS_CALDAV, name="schedule-inbox")

# Body of an error response and the conditions it names (RFC 4918 sections 14.5 and 16, RFC 3253 section 3.6,
# RFC 4791 sections 5.3.2.1 and 7.8).
DAV_ERROR: str = "{DAV:}error"
DAV_PROPFIND_FINITE_DEPTH: DavName = DavName(namespace=NS_DAV, name="propfind-finite-depth")
DAV_SUPPORTED_REPORT: DavName = DavName(namespace=NS_DAV, name="supported-report")
# Privileges lacking, each one with its resource (RFC 3744 section 7.1.1).
DAV_NEED_PRIVILEGES: DavName = DavName(namespace=NS_DAV, name="need-privileges")
DAV_RESOURCE: str = "{DAV:}resource"
CALDAV_SUPPORTED_FILTER: DavName = DavName(namespace=NS_CALDAV, name="supported-filter")
CALDAV_VALID_FILTER: DavName = DavName(namespace=NS_CALDAV, name="valid-filter")
CALDAV_SUPPORTED_CALENDAR_DATA: DavName = DavName(namespace=NS_CALDAV, name="supported-calendar-data")
CALDAV_VALID_CALENDAR_DATA: DavName = DavName(namespace=NS_CALDAV, name="valid-calendar-data")
CALDAV_VALID_CALENDAR_OBJECT_RESOURCE: DavName = DavName(namespace=NS_CALDAV, name="valid-calendar-object-resource")
CALDAV_NO_UID_CONFLICT: DavName = DavName(namespace=NS_CALDAV, name="no-uid-conflict")
CALDAV_ALLOWED_ATTENDEE_CHANGE: DavName = DavName(namespace=NS_CALDAV, name="allowed-attendee-scheduling-object-change")
# The organizer of a scheduling object is an address of the owner of its calendar (RFC 6638 sections 3.1 and 5.2.2,
# the condition being defined there for a POST to an outbox)
CALDAV_VALID_ORGANIZER: DavName = DavName(namespace=NS_CALDAV, name="valid-organizer")
# The busy time request posted to an outbox is a VFREEBUSY REQUEST (RFC 6638 section 5.2.1, RFC 5546 section 3.3.2)
CALDAV_VALID_SCHEDULING_MESSAGE: DavName = DavName(namespace=NS_CALDAV, name="valid-scheduling-message")
# A property of the calendars as well (RFC 4791 section 5.2.5)
CALDAV_MAX_RESOURCE_SIZE: DavName = DavName(namespace=NS_CALDAV, name="max-resource-size")
# Maximum number of attendees of a busy time request posted to the scheduling outbox, a property of the outbox and
# the condition of a request over it (RFC 4791 sections 5.2.9 and 5.3.2.1, RFC 6638 sections 2.1 and 11.1)
CALDAV_MAX_ATTENDEES_PER_INSTANCE: DavName = DavName(namespace=NS_CALDAV, name="max-attendees-per-instance")

# Managed attachments (RFC 8607): the properties of a calendar and of the home of the calendars (section 6), each
# limit being the condition of the POST that goes over it as well, and the other conditions of a POST adding,
# replacing or removing a file, or of a PUT citing a file (section 3.11)
CALDAV_MAX_ATTACHMENT_SIZE: DavName = DavName(namespace=NS_CALDAV, name="max-attachment-size")
CALDAV_MAX_ATTACHMENTS_PER_RESOURCE: DavName = DavName(namespace=NS_CALDAV, name="max-attachments-per-resource")
CALDAV_MANAGED_ATTACHMENTS_SERVER_URL: DavName = DavName(namespace=NS_CALDAV, name="managed-attachments-server-URL")
CALDAV_VALID_ACTION: DavName = DavName(namespace=NS_CALDAV, name="valid-action")
CALDAV_VALID_RID: DavName = DavName(namespace=NS_CALDAV, name="valid-rid")
CALDAV_VALID_MANAGED_ID: DavName = DavName(namespace=NS_CALDAV, name="valid-managed-id")
CALDAV_VALID_MANAGED_ID_PARAMETER: DavName = DavName(namespace=NS_CALDAV, name="valid-managed-id-parameter")

# Conditions of the creation of a collection: a type the server creates (RFC 5689 section 3.1), at a URL where a
# calendar or an address book can be created (RFC 4791 section 5.3.1, RFC 6352 section 6.3.2.1)
DAV_VALID_RESOURCETYPE: DavName = DavName(namespace=NS_DAV, name="valid-resourcetype")
CALDAV_CALENDAR_COLLECTION_LOCATION_OK: DavName = DavName(namespace=NS_CALDAV, name="calendar-collection-location-ok")
CARDDAV_ADDRESSBOOK_COLLECTION_LOCATION_OK: DavName = DavName(
    namespace=NS_CARDDAV, name="addressbook-collection-location-ok"
)

# Report of CalDAV and the iCalendar it answers for each resource, written as a property without being one: never
# answered by a PROPFIND (RFC 4791 sections 7.9 and 9.6).
CALDAV_CALENDAR_MULTIGET: DavName = DavName(namespace=NS_CALDAV, name="calendar-multiget")
CALDAV_CALENDAR_DATA: DavName = DavName(namespace=NS_CALDAV, name="calendar-data")
# Child of calendar-data asking the instances of the recurrences over a time range (RFC 4791 section 9.6.5)
CALDAV_EXPAND: str = "{urn:ietf:params:xml:ns:caldav}expand"

# Report of CalDAV on the objects a filter selects (RFC 4791 section 7.8).
CALDAV_CALENDAR_QUERY: DavName = DavName(namespace=NS_CALDAV, name="calendar-query")

# Report of CalDAV on the busy time of a calendar over a time range (RFC 4791 section 7.10).
CALDAV_FREE_BUSY_QUERY: DavName = DavName(namespace=NS_CALDAV, name="free-busy-query")

# Report on the properties of a resource and of the resources their hrefs name, and the property it asks, whose
# namespace is DAV: without attribute (RFC 3253 section 3.8).
DAV_EXPAND_PROPERTY: DavName = DavName(namespace=NS_DAV, name="expand-property")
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
CALDAV_COMPONENTS: tuple[DavComponent, ...] = (DavComponent.VEVENT, DavComponent.VTODO)

# Type of the content of a calendar object (RFC 4791 section 4.1), and the charsets it is received in, UTF-8 when the
# client names none (RFC 5545 sections 3.1.4 and 6).
CALDAV_CALENDAR_MEDIA_TYPE: str = "text/calendar"
ICAL_DEFAULT_CHARSET: str = "utf-8"
ICAL_CHARSETS: frozenset[str] = frozenset({ICAL_DEFAULT_CHARSET, "us-ascii"})

# Collection of the address objects of CardDAV, its description, the vCard it holds, as a media type and a version,
# and the size of an object at most (RFC 6352 sections 5.2 and 6.2): the type of a vCard is named by an
# address-data-type element, the conditions of a write of an object by the same names (section 6.3.2.1)
CARDDAV_ADDRESSBOOK: DavName = DavName(namespace=NS_CARDDAV, name="addressbook")
CARDDAV_ADDRESSBOOK_DESCRIPTION: DavName = DavName(namespace=NS_CARDDAV, name="addressbook-description")
CARDDAV_SUPPORTED_ADDRESS_DATA: DavName = DavName(namespace=NS_CARDDAV, name="supported-address-data")
CARDDAV_ADDRESS_DATA_TYPE: str = "{urn:ietf:params:xml:ns:carddav}address-data-type"
CARDDAV_MAX_RESOURCE_SIZE: DavName = DavName(namespace=NS_CARDDAV, name="max-resource-size")
CARDDAV_VALID_ADDRESS_DATA: DavName = DavName(namespace=NS_CARDDAV, name="valid-address-data")
CARDDAV_NO_UID_CONFLICT: DavName = DavName(namespace=NS_CARDDAV, name="no-uid-conflict")
# Condition of a report asking the address data in a type or a version the server does not write (RFC 6352 section
# 8.7)
CARDDAV_SUPPORTED_ADDRESS_DATA_CONVERSION: DavName = DavName(
    namespace=NS_CARDDAV, name="supported-address-data-conversion"
)
CARDDAV_VCARD_MEDIA_TYPE: str = "text/vcard"
CARDDAV_VCARD_VERSION_DEFAULT: str = "3.0"
# Types of the content of an address object received, text/x-vcard of the older clients, and its charsets, UTF-8
# when the client names none (RFC 6350 section 3.1)
CARDDAV_VCARD_MEDIA_TYPES: frozenset[str] = frozenset({CARDDAV_VCARD_MEDIA_TYPE, "text/x-vcard"})
VCARD_DEFAULT_CHARSET: str = "utf-8"
VCARD_CHARSETS: frozenset[str] = frozenset({VCARD_DEFAULT_CHARSET, "us-ascii"})

# Address books of the directories of the domain a principal names, which Contacts of iOS searches instead of listing
# them (draft-daboo-carddav-directory-gateway, served by SOGo 5)
CARDDAV_DIRECTORY_GATEWAY: DavName = DavName(namespace=NS_CARDDAV, name="directory-gateway")

# Collations of the text matches of the reports of CardDAV (RFC 6352 section 8.3), named in a supported-collation
# element, which also names the condition a report with another collation fails
CARDDAV_SUPPORTED_COLLATION_SET: DavName = DavName(namespace=NS_CARDDAV, name="supported-collation-set")
CARDDAV_SUPPORTED_COLLATION: DavName = DavName(namespace=NS_CARDDAV, name="supported-collation")

# Reports of CardDAV and the vCard they answer for each object, written as a property without being one: never
# answered by a PROPFIND (RFC 6352 sections 8.6, 8.7 and 10.4)
CARDDAV_ADDRESSBOOK_MULTIGET: DavName = DavName(namespace=NS_CARDDAV, name="addressbook-multiget")
CARDDAV_ADDRESSBOOK_QUERY: DavName = DavName(namespace=NS_CARDDAV, name="addressbook-query")
CARDDAV_ADDRESS_DATA: DavName = DavName(namespace=NS_CARDDAV, name="address-data")

# Filter of a report addressbook-query, on the properties of the address objects and their parameters, and the number
# of objects asked at most (RFC 6352 sections 10.5 and 10.6)
CARDDAV_FILTER: str = "{urn:ietf:params:xml:ns:carddav}filter"
CARDDAV_PROP_FILTER: str = "{urn:ietf:params:xml:ns:carddav}prop-filter"
CARDDAV_PARAM_FILTER: str = "{urn:ietf:params:xml:ns:carddav}param-filter"
CARDDAV_IS_NOT_DEFINED: str = "{urn:ietf:params:xml:ns:carddav}is-not-defined"
CARDDAV_TEXT_MATCH: str = "{urn:ietf:params:xml:ns:carddav}text-match"
CARDDAV_LIMIT: str = "{urn:ietf:params:xml:ns:carddav}limit"
CARDDAV_NRESULTS: str = "{urn:ietf:params:xml:ns:carddav}nresults"

# Reports served on a resource (RFC 3253 section 3.1.5), each one named in a supported-report element.
DAV_SUPPORTED_REPORT_SET: DavName = DavName(namespace=NS_DAV, name="supported-report-set")
DAV_REPORT: str = "{DAV:}report"

# Scheduling collections of a principal (RFC 6638 sections 2.1.1 and 2.2.1).
CALDAV_SCHEDULE_OUTBOX_URL: DavName = DavName(namespace=NS_CALDAV, name="schedule-outbox-URL")
CALDAV_SCHEDULE_INBOX_URL: DavName = DavName(namespace=NS_CALDAV, name="schedule-inbox-URL")

# Body of the answer to a busy time request: one response per calendar user asked (RFC 6638 section 10).
CALDAV_SCHEDULE_RESPONSE: str = "{urn:ietf:params:xml:ns:caldav}schedule-response"
CALDAV_RESPONSE: str = "{urn:ietf:params:xml:ns:caldav}response"
CALDAV_RECIPIENT: str = "{urn:ietf:params:xml:ns:caldav}recipient"
CALDAV_REQUEST_STATUS: str = "{urn:ietf:params:xml:ns:caldav}request-status"

# Scheduling status of a calendar user in the answer to a busy time request (RFC 5546 section 3.6).
SCHEDULE_STATUS_SUCCESS: str = "2.0;Success"
SCHEDULE_STATUS_INVALID_USER: str = "3.7;Invalid calendar user"
SCHEDULE_STATUS_UNAVAILABLE: str = "5.1;Service unavailable"
