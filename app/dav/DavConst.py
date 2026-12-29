"""Constants of the DAV server.

Protocol invariants shared by the WSGI application and the handlers. Tunable knobs belong to the
settings, not here.
"""

import re

from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_CALENDAR_MEDIA_TYPE,
    CALDAV_CALENDAR_MULTIGET,
    CALDAV_CALENDAR_QUERY,
    CALDAV_COMPONENTS,
    CALDAV_FREE_BUSY_QUERY,
    CARDDAV_ADDRESSBOOK_MULTIGET,
    CARDDAV_ADDRESSBOOK_QUERY,
    CARDDAV_VCARD_MEDIA_TYPE,
    DAV_EXPAND_PROPERTY,
    ICAL_DEFAULT_CHARSET,
)
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.enums.DavCollation import DavCollation
from app.manager.dav.protocol.model.enums.DavComponent import DavComponent
from app.module.contact.ContactConst import CONTACT_OBJECT_EXTENSION
from app.module.contact.format.vcard.VcardConst import VCARD_VERSION_3, VCARD_VERSION_4

# Root of SOGo 5, served as well: the clients of an account set up on SOGo 5 keep their URLs. The paths of a
# response start with the root of its request, as clients compare them with the URLs they keep.
DAV_SOGO5_ROOT_PATH: str = "/SOGo/dav/"

# Bootstrapping URIs redirected to the DAV root (RFC 6764 section 5).
WELL_KNOWN_CALDAV_PATH: str = "/.well-known/caldav"
WELL_KNOWN_CARDDAV_PATH: str = "/.well-known/carddav"

# Names of the homes of the calendars and of the address books, under the principal of a user.
DAV_CALENDAR_HOME: str = "Calendar"
DAV_ADDRESSBOOK_HOME: str = "Contacts"

# Names of the scheduling outbox and inbox in the home of the calendars (RFC 6638 sections 2.1 and 2.2), resolved
# before the calendars: no calendar has these names (keys, "personal", "<owner>_<key>").
DAV_SCHEDULE_OUTBOX: str = "outbox"
DAV_SCHEDULE_INBOX: str = "inbox"

# Name of the busy time of an address under the DAV root, the Internet free/busy address of Outlook, as SOGo 5 named it
DAV_FREEBUSY_NAME: str = "freebusy.ifb"
# First segment of the paths served without credentials, under the DAV root: the busy time of an address
# (public/<address>/freebusy.ifb) that Outlook reads without signing in, as SOGo 5 served it (see DavPublicHandler)
DAV_PUBLIC_NAME: str = "public"

# Components a calendar holds (RFC 4791 section 5.2.3).
DAV_CALENDAR_COMPONENTS: tuple[DavComponent, ...] = CALDAV_COMPONENTS
# Components the scheduling outbox receives: the busy time requests, which the Apple clients send only to an outbox
# listing VFREEBUSY in the home, as SOGo 5 listed its outbox
DAV_OUTBOX_COMPONENTS: tuple[DavComponent, ...] = (DavComponent.VFREEBUSY,)

# Extension of the name of a calendar object in the paths, and type of its content.
DAV_CALENDAR_OBJECT_EXTENSION: str = ".ics"
DAV_CALENDAR_CONTENT_TYPE: str = f"{CALDAV_CALENDAR_MEDIA_TYPE}; charset={ICAL_DEFAULT_CHARSET}"

# Extension of the name of an address object in the paths, and type of its content, in UTF-8 (RFC 6350 section 3.1).
DAV_ADDRESS_OBJECT_EXTENSION: str = CONTACT_OBJECT_EXTENSION
DAV_VCARD_CONTENT_TYPE: str = f"{CARDDAV_VCARD_MEDIA_TYPE}; charset=utf-8"
# Versions of vCard an address book reads and answers (RFC 6352 section 6.2.2): 3.0 for a GET, which every client reads
# (Contacts of macOS reads no other one), and for a report not naming one (section 10.4)
DAV_VCARD_VERSIONS: tuple[str, ...] = (VCARD_VERSION_3, VCARD_VERSION_4)
# Collations of the text matches of the reports of CardDAV (RFC 6352 section 8.3)
DAV_COLLATIONS: tuple[DavCollation, ...] = (
    DavCollation.ASCII_CASEMAP,
    DavCollation.OCTET,
    DavCollation.UNICODE_CASEMAP,
)

# Methods served by the DAV server, each one by its own handler.
DAV_SERVED_METHODS: frozenset[str] = frozenset(
    {"ACL", "DELETE", "GET", "HEAD", "MKCALENDAR", "MKCOL", "OPTIONS", "POST", "PROPFIND", "PROPPATCH", "PUT", "REPORT"}
)

# Methods of HTTP, WebDAV and its extensions that a DAV client may send, all routed to the dispatcher. One served on
# no resource, as MOVE, is answered 405 with the methods of the resource of the path; a method missing here is not
# recognized, answered 501 (RFC 9110 section 15.6.2).
DAV_RECOGNIZED_METHODS: frozenset[str] = DAV_SERVED_METHODS | frozenset(
    {
        "COPY",
        "LOCK",
        "MOVE",
        "PATCH",
        "SEARCH",
        "UNLOCK",
    }
)

# Methods served on a collection and on a calendar object, listed in the Allow header of OPTIONS and of a 405: a
# collection has no content to GET or PUT, and only a calendar or an address book is deleted. ACL is answered on every
# resource, always refused, PROPPATCH as well, which every resource serves (RFC 4918 section 9.2), refusing the
# properties it does not write, and REPORT with the reports of the resource. MKCALENDAR and MKCOL create a resource at
# a URL that has none: never listed, a resource answering them 405.
DAV_COLLECTION_METHODS: frozenset[str] = frozenset({"ACL", "OPTIONS", "PROPFIND", "PROPPATCH", "REPORT"})
# A calendar or an address book is also deleted, by its owner (RFC 4918 section 9.6).
DAV_DELETABLE_COLLECTION_METHODS: frozenset[str] = DAV_COLLECTION_METHODS | frozenset({"DELETE"})
# Name a client gives to the calendar or the address book it creates (MKCALENDAR, extended MKCOL), the last segment
# of its URL, kept as its key: letters, digits and "-", as the UUID of the Apple clients and of DAVx5, at most the
# length of a key. Never "_", which separates the owner of a collection shared with the user from its name.
DAV_COLLECTION_KEY: re.Pattern[str] = re.compile(r"[A-Za-z0-9-]{1,64}")
# The scheduling outbox also receives the busy time requests (RFC 6638 section 5).
DAV_OUTBOX_METHODS: frozenset[str] = DAV_COLLECTION_METHODS | frozenset({"POST"})
# A calendar object also receives the POST that adds, replaces or removes one of its files (RFC 8607 section 3.3).
DAV_OBJECT_METHODS: frozenset[str] = frozenset(
    {"ACL", "DELETE", "GET", "HEAD", "OPTIONS", "POST", "PROPFIND", "PROPPATCH", "PUT", "REPORT"}
)
# An address object receives no POST: it has no file of its own (its photos are in its vCard).
DAV_ADDRESS_OBJECT_METHODS: frozenset[str] = DAV_OBJECT_METHODS - frozenset({"POST"})
# A file of a calendar object is only read: its content changes by a POST on its object, never by a PUT or a DELETE
# on its own URL (RFC 8607 sections 3.8 and 3.9).
DAV_FILE_METHODS: frozenset[str] = frozenset({"GET", "HEAD", "OPTIONS"})
# Key of a file in the path of its object, a UUID as the storage writes it: another segment names no file.
DAV_FILE_KEY: re.Pattern[str] = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# Headers of a file downloaded, besides its type and its name, as the REST API serves it: saved rather than shown,
# never sniffed, run in a sandbox if a browser opens it anyway, kept out of every cache.
DAV_FILE_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "sandbox",
    "Cache-Control": "private, no-store",
}

# Reports served on every resource, on a calendar object, for itself, and on a calendar, listed in their
# supported-report-set (RFC 3253 section 3.1.5, RFC 4791 section 7). free-busy-query runs on a collection only (RFC
# 4791 section 7.10).
DAV_RESOURCE_REPORTS: tuple[DavName, ...] = (DAV_EXPAND_PROPERTY,)
DAV_OBJECT_REPORTS: tuple[DavName, ...] = (CALDAV_CALENDAR_MULTIGET, CALDAV_CALENDAR_QUERY) + DAV_RESOURCE_REPORTS
DAV_CALENDAR_REPORTS: tuple[DavName, ...] = (CALDAV_FREE_BUSY_QUERY,) + DAV_OBJECT_REPORTS
# Reports served on an address book and on an address object, for itself (RFC 6352 section 8).
DAV_ADDRESSBOOK_REPORTS: tuple[DavName, ...] = (
    CARDDAV_ADDRESSBOOK_MULTIGET,
    CARDDAV_ADDRESSBOOK_QUERY,
) + DAV_RESOURCE_REPORTS

# Types of the XML body of a request (RFC 4918 section 8.2).
DAV_XML_MEDIA_TYPES: frozenset[str] = frozenset({"application/xml", "text/xml"})

# Content-Type of the XML bodies: multistatus and error responses.
DAV_XML_CONTENT_TYPE: str = "application/xml; charset=utf-8"

# Compliance classes announced in the DAV header of OPTIONS responses (RFC 4918 section 18). "calendar-access" (RFC 4791
# section 5.1) is required by the Apple clients to add an account. It promises every MUST of CalDAV, of which a gap is
# accepted: some occurrences are not written (of a new invitation, without their series but the ones of an invitation,
# or of a series moved with one named at its former slot, or neither sent nor excluded), the METHOD of an object is not
# refused, a VJOURNAL alone is refused as invalid data
# and not as a component the calendar does not support, and a UID conflict does not name the other object. The
# properties of WebDAV ACL but the privileges (acl, owner, acl-restrictions, inherited-acl-set,
# principal-collection-set) and their reports, the collations of text-match and limit-recurrence-set are not served
# either. The If header of WebDAV (RFC 4918 section 10.4) is not evaluated: a write is conditioned by If-Match and
# If-None-Match only.
# "addressbook" (RFC 6352 section 6.1) promises the MUST of CardDAV, but the prop elements of address-data, which ask
# some properties of an object: it is answered whole, and the Accept header of a GET (section 5.1.1): an address
# object is read in vCard 3.0, the version of every client, the other one asked by address-data. A PUT keeps the
# properties it writes (section 6.3.2.2), but a property the contacts module knows keeps its group, TYPE and PREF
# only, and for the clients of Apple the year a date leaves out (X-APPLE-OMIT-YEAR) and the messaging service of an
# IMPP (X-SERVICE-TYPE): its other parameters are lost, as the X- parameters of PHOTO. A property it does not know is
# kept whole, once when written twice with the same group and parameters. A directory listed or searched is cut at
# DIRECTORY_LISTING_LIMIT entries without the 507 of the request URI (section 8.6.2), which answers the limit a client
# asks only.
DAV_COMPLIANCE_CLASSES: tuple[str, ...] = ("1", "calendar-access", "addressbook")

# Compliance class announced by the calendar resources when the server sends the iMIP messages of the writes of the
# user (RFC 6638 section 2), unless the user lets its client send them: a client then leaves the scheduling to the
# server. The scheduling outbox answers only the busy time requests, the scheduling inbox stays empty; a scheduling
# object has a Schedule-Tag (see DavTag.schedule_tag), and its attendees no SCHEDULE-STATUS (RFC 6638 sections 2,
# 3.2.10 and 7.3). Its entity tag carries its schedule tag: an If-Match naming a former version of the same schedule
# is read as an If-Schedule-Tag-Match, for every client, where RFC 6638 section 3.2.10 refuses it (412), the answers
# applied since being kept (see DavTag.carries_schedule_tag).
DAV_AUTO_SCHEDULE_CLASS: str = "calendar-auto-schedule"

# Compliance classes of the managed attachments (RFC 8607 section 3.2), announced by the home of the calendars and the
# resources below it: the files of an event belong to its whole series, none to one of its occurrences.
DAV_MANAGED_ATTACHMENTS_CLASSES: tuple[str, ...] = (
    "calendar-managed-attachments",
    "calendar-managed-attachments-no-recurrence",
)

# Parameters of the query string of a POST on a calendar object, its actions on the files of the object, and the
# header naming the file an action wrote (RFC 8607 sections 3.3 and 5.1)
DAV_ACTION_PARAMETER: str = "action"
DAV_MANAGED_ID_PARAMETER: str = "managed-id"
DAV_RID_PARAMETER: str = "rid"
DAV_ATTACHMENT_ADD: str = "attachment-add"
DAV_ATTACHMENT_UPDATE: str = "attachment-update"
DAV_ATTACHMENT_REMOVE: str = "attachment-remove"
DAV_MANAGED_ID_HEADER: str = "Cal-Managed-ID"

# Largest file a client adds (RFC 8607 section 6.2): the request limit (MAX_HTTP_REQUEST_BYTES) without the margin it
# keeps for the framing of a multipart body.
DAV_MAX_ATTACHMENT_SIZE: int = 10 * 1024 * 1024

# Protection space announced in the Basic challenge (RFC 7617 section 2).
DAV_AUTH_REALM: str = "SOGo"

# WWW-Authenticate value of every 401, credentials expected in UTF-8 (RFC 7617 section 2.1).
DAV_AUTH_CHALLENGE: str = f'Basic realm="{DAV_AUTH_REALM}", charset="UTF-8"'

# Characters of LDAP filters and DNs (RFC 4515 section 3, RFC 4514 section 2.4), refused in a login: the
# login is inserted in both, and a wildcard would match another account. A leading "#" is refused as well, a
# DN value starting with it is read as hexadecimal BER. "+" is kept on purpose for mail subaddresses,
# although it separates the values of a DN. "/" is refused too: the login is a segment of the path of the
# principal of the user.
DAV_LOGIN_FORBIDDEN_CHARS: frozenset[str] = frozenset('*()\\,=;<>"/')

# Cache keys of the wrong passwords of a login and of a blocked login, the login is appended.
DAV_LOGIN_FAILURE_PREFIX: str = "dav_login_failure:"
DAV_LOGIN_BLOCKED_PREFIX: str = "dav_login_blocked:"
# Accounts whose password the user source accepted, by keyed fingerprint of the login and the password, kept for
# 5 minutes as the authentication cache of SOGo 5 (SOGoCacheCleanupInterval): a password changed or an account
# disabled is refused at most that long after.
DAV_LOGIN_CHECKED_PREFIX: str = "dav_login_checked:"
DAV_LOGIN_CHECKED_TTL: int = 300
