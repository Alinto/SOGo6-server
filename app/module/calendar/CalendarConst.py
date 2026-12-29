from datetime import timedelta

from app.utils import redis_keys as rk  # every Redis key is declared there

# Name given to the personal calendar provisioned for a user at first login.
DEFAULT_CALENDAR_NAME: str = "Personal calendar"

# Extension of the name of the object of an event in its calendar when the client that created it gave none: it
# follows its UID, as for an iCalendar file (RFC 5545 section 8.1).
CALENDAR_OBJECT_EXTENSION: str = ".ics"

# Maximum number of days allowed for events fetch request.
MAX_EVENT_FETCH_DAYS: int = 45

# Maximum number of days allowed for tasks fetch request.
MAX_TASK_FETCH_DAYS: int = 365

# Maximum number of days allowed for a free/busy query.
MAX_FREEBUSY_DAYS: int = 30

# Maximum number of attendees of a free/busy request, duplicates included, each one being looked up and computed.
MAX_FREEBUSY_ATTENDEES: int = 100

# Default reminder offset in minutes, used when an alarm is created without an explicit
# offset and the parent calendar declares no default_alarm_duration_min of its own.
DEFAULT_REMINDER_MINUTES: int = 15

# Maximum duration in hours for a single event.
MAX_EVENT_DURATION_HOURS: int = 14 * 24
MAX_EVENT_ALL_DAY_DURATION_HOURS: int = 14 * 24

# Maximum length for event text fields (title, location, description).
MAX_EVENT_TITLE_LENGTH: int = 500
MAX_EVENT_LOCATION_LENGTH: int = 500
MAX_EVENT_DESCRIPTION_LENGTH: int = 10000
# Lengths of the uid and of the name of the object of an event, as their columns hold them (see tables.py)
MAX_EVENT_UID_LENGTH: int = 512
MAX_EVENT_OBJECT_NAME_LENGTH: int = 516

# Prefixes of the names of the properties an event or a task carries but the calendar module does not model: they are
# kept in its extra_properties, with their parameters, and written back. None or empty keeps every one of them.
EXTRA_PROPERTIES_PREFIXES: tuple[str, ...] | None = ("X-",)

# Maximum size in bytes of the iCalendar of one event or task written by a client, a calendar object of the DAV server
# (RFC 4791 section 5.3.2.1).
MAX_EVENT_ICS_BYTES: int = 1024 * 1024

# Maximum number of modified occurrences in such a calendar object: each one is a write of the calendar module.
MAX_EVENT_ICS_OCCURRENCES: int = 500

# Prefix of the key of the lock of an event, followed by its UID (see CacheLock): the answers of its attendees, written
# into its copies in every calendar, and the writes of a DAV client checking its entity tag hold it.
CALENDAR_EVENT_LOCK_PREFIX: str = "calendar_event_lock:"

# Maximum number of files stored for an event, its series included (DAV max-attachments-per-resource, RFC 8607).
MAX_EVENT_FILES: int = 20

# Maximum size in bytes for a downloaded ICS feed.
MAX_ICS_BYTES: int = 10 * 1024 * 1024

# Timeout in seconds for HTTP requests to external ICS/CalDAV servers.
FETCH_TIMEOUT_SECONDS: int = 10

# Maximum number of events accepted from an ICS feed during sync.
MAX_ICS_EVENTS: int = 5000

# Maximum number of HTTP redirects followed when fetching an ICS feed.
MAX_ICS_REDIRECTS: int = 3

# TTL in seconds for the Redis sync lock (safety net for stuck syncs).
SYNC_LOCK_TTL_SECONDS: int = 300

# Redis key prefix of the sync lock of a calendar: lock:sync:<calendar key>
SYNC_LOCK_KEY_PREFIX: str = rk.LOCK_SYNC

# Booking lock of a resource: lock:resource:<resource email>, held from the check of its bookings until the
# event is copied in its calendar, so two requests cannot both take the last slot.
RESOURCE_LOCK_KEY_PREFIX: str = rk.LOCK_RESOURCE
# TTL in seconds of a booking lock (expires by itself if the request dies)
RESOURCE_LOCK_TTL_SECONDS: int = 30
# Seconds a booking waits for a resource being booked by another request before failing
RESOURCE_LOCK_WAIT_SECONDS: int = 5

# Maximum number of years over which an unbounded recurrence is expanded.
# Hard bound used by RruleEngine.get_max_date when neither UNTIL nor COUNT caps the series.
MAX_RRULE_EXPANSION_YEARS: int = 10

# When True, importing a .ics file replaces (or injects) the ORGANIZER of every VEVENT/VTODO
# with the importing user's email so the importer becomes the sole owner of the imported
# events. This rewrite leaves the ATTENDEE lines alone - whether they survive the import is
# governed by IMPORT_REMOVES_ATTENDEES below. When False, events are imported as-is - the
# importer ends up owning copies of events organised by someone else, which is generally only
# useful for migrations where the original organiser identity must be preserved.
IMPORT_REWRITES_OWNERSHIP: bool = True

# When True, importing a .ics file strips the ATTENDEE lines of every VEVENT/VTODO so the
# events land as plain personal entries: no guest list is displayed and no iMIP can ever
# target the historical guests on a later edit. When False, attendees are preserved and the
# historical guest list is kept - iMIP would then only fire if the user later edits the
# event explicitly.
IMPORT_REMOVES_ATTENDEES: bool = True

# Maximum size in bytes accepted for an uploaded ICS import payload.
MAX_IMPORT_ICS_BYTES: int = 10 * 1024 * 1024

# Length of the public subscription token. The token is a secret capability, not a mere
# identifier: 64 alphanumeric characters give ~381 bits of entropy, well beyond brute force.
# Uniqueness is guaranteed by the UNIQUE constraint on the share_token column.
SHARE_TOKEN_LENGTH: int = 64

# Suggested resync period advertised in a public subscription feed (REFRESH-INTERVAL /
# X-PUBLISHED-TTL). Twice a day is a sensible default for a personal calendar.
PUBLIC_SUBSCRIPTION_REFRESH: timedelta = timedelta(hours=12)

# Redis key holding the last time the periodic email-reminder sweep ran (its dedup watermark).
REMINDER_EMAIL_LAST_RUN_KEY: str = rk.REMINDER_EMAIL_LAST_RUN
# Window looked back on the very first run, when no watermark exists yet (matches the cron tick).
REMINDER_EMAIL_DEFAULT_WINDOW_MINUTES: int = 1
# TTL of the watermark key - far longer than the cron interval so it never lapses between ticks.
REMINDER_EMAIL_LAST_RUN_TTL_SECONDS: int = 24 * 3600
# Margin (>= one cron tick) that keeps a reminder eligible after its event ends, so a reminder due in
# the firing window is not dropped just because a short event already finished by the time we sweep.
REMINDER_EMAIL_LOOKAHEAD_MINUTES: int = 5

# Subject-line words prepended to outgoing iMIP emails (RFC 6047), one per iTIP method. The
# invitation itself travels in the text/calendar part; these words are only the human-facing
# hint in the Subject header.
#
# TODO: these strings MUST be translated, with the words of the text part below. They are the
# user-facing text of an iMIP email and are currently hard-coded English.
# There is no i18n backend yet: the SOGO_U_LANGUAGE user preference exists but is never read
# server-side. When a translation mechanism lands, resolve these per recipient locale instead
# of using the constants below.
IMIP_SUBJECT_PREFIX_REQUEST: str = "Invitation"
IMIP_SUBJECT_PREFIX_REPLY: str = "Re"
IMIP_SUBJECT_PREFIX_CANCEL: str = "Cancelled"
IMIP_SUBJECT_PREFIX_PROPOSAL: str = "New time proposed"
IMIP_SUBJECT_PREFIX_PROPOSAL_DECLINE: str = "New time declined"
# Words of the text and HTML parts a mail client shows besides the invitation (see ImipEmailTemplate)
IMIP_TEXT_REQUEST: str = "invites you to"
IMIP_TEXT_REPLY: str = "answered"
IMIP_TEXT_CANCEL: str = "cancelled"
IMIP_TEXT_PROPOSAL: str = "proposes a new time"
IMIP_TEXT_PROPOSAL_DECLINE: str = "declined the new time proposed for"
IMIP_TEXT_WHEN_LABEL: str = "When"
IMIP_TEXT_WHERE_LABEL: str = "Where"
IMIP_TEXT_ORGANIZER_LABEL: str = "Organizer"
IMIP_TEXT_ATTENDEES_LABEL: str = "Attendees"
IMIP_TEXT_ALL_DAY: str = "all day"
IMIP_TEXT_FILES_LABEL: str = "Files"
# Files beyond the size limit of the domain, or no longer stored
IMIP_TEXT_FILES_LEFT_OUT_LABEL: str = "Not attached"

# User-facing words of the email reminder message (subject prefix + body labels).
#
# TODO: these strings MUST be translated, exactly like the iMIP subject prefixes above. They are the
# only user-facing text in a reminder email and are currently hard-coded English. There is no i18n
# backend yet (SOGO_U_LANGUAGE is never read server-side); when a translation mechanism lands, resolve
# them per recipient locale instead of using the constants below. Handle them together with the iMIP
# prefixes.
REMINDER_EMAIL_SUBJECT_PREFIX: str = "Reminder"
REMINDER_EMAIL_WHEN_LABEL: str = "When"
REMINDER_EMAIL_WHERE_LABEL: str = "Where"
REMINDER_EMAIL_DEFAULT_TITLE: str = "Event"  # fallback when the event has no title

# When a non-organizer attendee modifies an event they received, the server compares the submitted
# event to the stored copy and rejects (ERROR_CALENDAR_NOT_ORGANIZER) any change to organizer-owned
# content. This is only correct when the submission carries just the changed fields: an update that
# re-states the whole event (echoing an occurrence's date, or dropping EXDATE) triggers a FALSE
# rejection. The intended usage is a minimal update (only the changed fields), so this flag stays True.
# Set to False to instead silently keep only the attendee's personal fields (reminders, conference
# data, TRANSP) and ignore any organizer-content drift - lenient toward whole-event submissions, but a genuine
# content change by an attendee is then dropped with no feedback. This flag is the server-side safety
# net for the tolerant behavior.
REJECT_ATTENDEE_CONTENT_CHANGE: bool = True

# An attendee whose SCHEDULE-AGENT is CLIENT or NONE gets its invitation from the client of the organizer (Outlook by
# CalDav Synchronizer sends it by mail): the server never sends it an iMIP message. False writes the copy of such an
# attendee in its calendar all the same, as SOGo 5 does, so that the event shows there without the mail. True writes
# it no copy, as RFC 6638 section 7.1 reads to the letter: the event only reaches it by that mail.
SCHEDULE_AGENT_DO_NOT_CREATE_EVENT: bool = False

#: Calendar fields a sharee sets for themself only (folders.CALENDAR.SUBS.{key}), never on the calendar row.
PERSONAL_CALENDAR_FIELDS: tuple[str, ...] = ("name", "color")

# Resources (rooms, things): booking check and default share of a resource's personal calendar.
# A recurring event is checked against the resource's bookings over this many days from its start
# (SOGo 5 checks one year too): a series without end cannot be checked forever.
RESOURCE_BOOKING_HORIZON_DAYS: int = 365
# Share level given to "anyone" (<default>) on a resource's personal calendar when it is created,
# unless the user source sets US_RESOURCE_DEFAULT_ACL. Seeing the calendar is what allows booking.
RESOURCE_DEFAULT_ACL_LEVEL: str = "view-date-time"

# Longest range of the administrator's read of a calendar (history of a resource...): one request
# never returns years of rows.
ADMIN_EVENTS_MAX_DAYS: int = 366
