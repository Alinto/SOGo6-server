
from app.utils import redis_keys as rk  # every Redis key is declared there

#SOGO_STATE
SOGO_UNDEFINED = -1 #Sogo has not run its init method yet
SOGO_NOT_OK    = 0 #Sogo can't run properly. Problems with database, redis or agent
SOGO_NOT_INIT  = 1 #Sogo can run but has no system or defaul_domain settings (first installation)
SOGO_OK        = 2 #Sogo can run properly

#App conf
ALLOW_AUTH_BASIC = "ALLOW_AUTH_BASIC"
ALLOW_AUTH_NO_CHECK = "ALLOW_AUTH_NO_CHECK"


#API kind
API_BASIC = "user" #Api for all users
API_ADMIN = "admin" #Api for admin

#LOGIN, USER SESSION, VOUCHER
USER_UID    = "uid"
USER_LOGIN  = "login" #What the user typed to log in (uid, mail...), used to check the password again. USER_UID is the identity (US_FIELD_UID)
USER_LDAP_DN = "ldap_dn" #LDAP with US_LDAP_BIND_FIELDS: DN found at login, saves the DN search when the password is checked again
USER_LOGIN_DOMAIN = "login_domain" #Domain picked on the login page (SOGO_S_LOGIN_DOMAINS), empty if the login carries it
LOGIN_EXTRA_DN = "dn" #Key of the DN in the extra info returned by ClientUserSource.check_login
USER_PWD    = "password"
USER_DOMAIN = "domain"
USER_EMAIL  = "email"
USER_SRC_ID = "source_id"
USER_UNIT   = "unit"
USER_CN     = "cn"
USER_AUTH_KIND = "auth_kind" #SOGO_D_AUTH_TYPE used to log in (plain, openid...)
USER_REFRESH_TOKEN = "refresh_token" #SSO only: refresh token of the identity provider, used to renew the access token (password)
USER_TOKEN_EXPIRES_AT = "token_expires_at" #SSO only: unix timestamp when the access token expires, 0 if unknown
USER_ID_TOKEN = "id_token" #SSO only: openid id_token, given back to the identity provider on logout (id_token_hint)
AUTH_KIND_PLAIN = "plain"
SESSION_KEY = "session_key"
SESSION_LAST_SEEN = "last_activity"
SESSION_SENSITIVE = "sensitive_data"

USER_CLASS_USER  = "user"      #Simple user
USER_CLASS_GROUP = "group"     #Group of one or sevral users
USER_CLASS_RES   = "ressource" #Ressource, location, room, things...
USER_CLASS_ANY   = "anyone"    #Anyone (and anything) that can be authenticated
USER_CLASS_ANON  = "anonymous"
ANYONE_TO_USER = "<default>" #SOGo convention: the pseudo to_user marking a share granted to "anyone" (any authenticated user).
LDAP_CALENDAR_RESOURCE_CLASS = "calendarresource" #LDAP objectClass (lowercased) marking a resource, when US_HAS_RESOURCE is set
# Sorted set used to index user sessions by last activity timestamp.
# Each member is a ``user_session:<uuid>`` key and its score is the
# Unix timestamp of the last activity.
ZSET_USER_SESSIONS_ACTIVITY = rk.ZSET_USER_SESSIONS_ACTIVITY
# Sorted set used to index user sessions by uid (lexicographic score).
# Each member is a ``user_session:<uuid>`` key and its score is derived
# from the uid string so that sessions can be sorted / filtered by uid.
ZSET_USER_SESSIONS_UID = rk.ZSET_USER_SESSIONS_UID
# Sorted set used to index user sessions by domain (lexicographic score).
# Each member is a ``user_session:<uuid>`` key and its score is derived
# from the domain string so that sessions can be sorted / filtered by domain.
ZSET_USER_SESSIONS_DOMAIN = rk.ZSET_USER_SESSIONS_DOMAIN
# SSO state: ``sso_state:<kind>:<callback url>:<state>`` keeps what the callback needs (redirect_uri, nonce...)
# between the redirection to the identity provider and its callback. Single use (GETDEL).
SSO_STATE_KEY_PREFIX = rk.SSO_STATE
SSO_STATE_TTL = 300 #Time given to the user to log in on the identity provider, in seconds
SSO_STATE_UI_REDIRECT = "ui_redirect" #Key of the UI url in the SSO state data
# SSO token check: ``sso_token_check:<kind>:<sha256 of the access token>`` is set once the access token is checked valid
# on the identity provider, it is not checked again until its TTL expires (SOGO_D_OPENID_TOKEN_CHECK_INTERVAL)
SSO_TOKEN_CHECK_KEY_PREFIX = rk.SSO_TOKEN_CHECK
# SSO refresh lock: ``lock:sso_refresh:<user session id>`` is held by the request refreshing the access token of this session,
# the concurrent requests of the same session wait for it instead of refreshing too
SSO_REFRESH_LOCK_KEY_PREFIX = rk.LOCK_SSO_REFRESH
SSO_REFRESH_LOCK_TTL = 30 #Max time to refresh, in seconds: discovery + token request, each with a timeout of 10s

#Failed password logins (SOGO_D_LOGIN_CHECK_*): sorted set of the failure times of a login, and the block of a login
LOGIN_FAIL_KEY_PREFIX = rk.LOGIN_FAIL
LOGIN_BLOCK_KEY_PREFIX = rk.LOGIN_BLOCK
SSO_REFRESH_LOCK_WAIT = 5 #Max time a concurrent request waits for the refresh, in seconds. Then it uses the current token if not expired
SSO_REFRESH_MARGIN = 60 #The access token is refreshed when it expires in less than this, in seconds
SSO_METADATA_TTL = 3600 #The metadata of the identity provider (openid discovery, jwks) is kept in memory for this time, in seconds

JWT_ISS = "iss"
JWT_EXP = "exp"

# ACCOUNT AND IDENTITY
DEFAULT_IDENTITY_KEY_VALUE = "0"

# SOCKET ENCRYPTION
SOCKET_ENC_PLAIN = "None"
SOCKET_ENC_IMPLICIT_TLS = "SSL/TLS"
SOCKET_ENC_EXPLICIT_TLS = "StartTLS"
SOCK_ENC_LIST = (SOCKET_ENC_PLAIN, SOCKET_ENC_IMPLICIT_TLS, SOCKET_ENC_EXPLICIT_TLS)

CERT_TRUSTED = "trusted"
CERT_NONE = "none"
CERT_LEGACY = "legacy"
CERT_OPTIONS = (CERT_TRUSTED, CERT_LEGACY, CERT_NONE)

#MAIL_SERVER_FOLDER_TYPE
MAIL_FOLDER_INBOX    = "INBOX"    #Folder made to store incoming mail if no filters
MAIL_FOLDER_SENT     = "SENT"     #Folder made to store mail sent
MAIL_FOLDER_DRAFT    = "DRAFT"    #Folder made to store mail not already sent
MAIL_FOLDER_JUNK     = "JUNK"     #Folder made to store mail viewed as SPAM
MAIL_FOLDER_TRASH    = "TRASH"    #Folder made to store deleted mail before permanent deletion
MAIL_FOLDER_TEMPLATE = "TEMPLATE" #Folder made to store tamplate mail
MAIL_FOLDER_PLANNED  = "PLANNED"  #Folder made to store mail planned to be sent later
MAIL_FOLDER_NORMAL   = "NORMAL"   #Folder with no special used except to store mails
MAIL_FOLDER_TYPE_LIST = (MAIL_FOLDER_INBOX, MAIL_FOLDER_SENT, MAIL_FOLDER_DRAFT, MAIL_FOLDER_JUNK,
                         MAIL_FOLDER_TRASH, MAIL_FOLDER_TEMPLATE, MAIL_FOLDER_PLANNED, MAIL_FOLDER_NORMAL)

#MAIL FOLDER ACTIONS (POST /folders/<folder>/action)
MAIL_FOLDER_ACTION_RENAME = "rename"
MAIL_FOLDER_ACTION_TYPE   = "type"
MAIL_FOLDER_ACTION_LIST = (MAIL_FOLDER_ACTION_RENAME, MAIL_FOLDER_ACTION_TYPE)


#IMAP
                                #the strange key value is just to make sure it won't overwritte a real prefix name (see ClientImap.py)

#TTL
TTL_1D = 86400
TTL_1H =  3600
TTL_5M =   300

#Onboarding of a user signing in for the first time: the other requests of the user wait for the one onboarding it
ONBOARDING_LOCK_PREFIX  = "onboarding_lock:"
ONBOARDING_LOCK_TTL     = 60  #Seconds, above the gunicorn worker timeout: frees the lock of a killed worker
ONBOARDING_WAIT_TIMEOUT = 10  #Seconds a request waits for the onboarding before giving up
ONBOARDING_WAIT_STEP    = 0.2 #Seconds between two checks of the lock

#MFA
MFA_KIND_CLAIM = "kind"          #Claim of the voucher telling it is an MFA voucher, not a user one
MFA_KIND       = "mfa"
MFA_STAGE_CLAIM = "stage"
MFA_STAGE_VERIFY = "verify"      #The user has a method and must give a code
MFA_STAGE_ENROLL = "enroll"      #MFA is enforced and the user has no method: must set one up
MFA_SESSION_PREFIX = rk.MFA_SESSION
MFA_ENROLL_PREFIX  = rk.MFA_ENROLL
MFA_TOTP_USED_PREFIX = rk.MFA_TOTP_USED
MFA_RL_USER_PREFIX = rk.MFA_RL_USER
MFA_RL_USER_DAY_PREFIX = rk.MFA_RL_USER_DAY
MFA_RL_DAY_WINDOW = 86400       #Window of the daily per user counter (the max is a domain setting)
MFA_RL_IP_PREFIX   = rk.MFA_RL_IP

# HTTP LIMITS
# Hard cap on the HTTP request body size, wired into Flask's MAX_CONTENT_LENGTH at startup.
# Rejects oversized uploads (e.g. calendar .ics imports) at the WSGI layer before any
# application code reads the body into memory. Per-route limits (e.g. MAX_IMPORT_ICS_BYTES)
# should always be smaller than this cap; raise this value when a module needs to accept
# bigger payloads.
MAX_HTTP_REQUEST_BYTES = 10 * 1024 * 1024 + 64 * 1024  # 10 MB + multipart framing overhead

# SOGo ACL Rights - Field names for rights dictionaries
USER_CAN_VIEW_FOLDER = "userCanViewFolder"
USER_CAN_READ_MAILS = "userCanReadMails"
USER_CAN_MARK_MAILS_READ = "userCanMarkMailsRead"
USER_CAN_INSERT_MAILS = "userCanInsertMails"
USER_CAN_POST_MAILS = "userCanPostMails"
USER_CAN_CREATE_SUBFOLDERS = "userCanCreateSubfolders"
USER_CAN_REMOVE_FOLDER = "userCanRemoveFolder"
USER_CAN_ERASE_MAILS = "userCanEraseMails"
USER_CAN_EXPUNGE_FOLDER = "userCanExpungeFolder"
USER_CAN_WRITE_EMAILS = "userCanWriteMails"
USER_CAN_ADMINISTRATOR = "userIsAdministrator"

# SOGO API MAIl KEYS
FOLDER_NAME = "name"
FOLDER_PATH = "path"
FOLDER_URL_PATH = "url_path"
FOLDER_DELIMITER = "delimiter"
FOLDER_FILTER_PATH = "filter_path"
FOLDER_TYPE = "type"
FOLDER_FLAGS = "flags"
FOLDER_CHILDREN = "children"
FOLDER_SELECTABLE = "selectable"
FOLDER_SUSBCRIBED = "subscribed"
FOLDER_UNSEEN = "unseen_count"
FOLDER_COUNT = "message_count"
FOLDER_RIGHTS = "rights"

# tmp_draft
TMP_DRAFT_KEY_SIZE = 32  # Length of the unique hash key for a tmp_draft entry

# Mail "fields" query param values (used by collection_paginate on mail list/search endpoints)
MAIL_FIELD_CONTENTS = "contents"  # Include/exclude the mail content (body, attachments, ...)

# Mail list "filter" query param values, mapped to the generic search_params key/value
# understood by ClientMailServer.build_search_criteria (applied as a mail-server search criterion)
MAIL_LIST_FILTER_TO_SEARCH_PARAM: dict[str, tuple[str, bool]] = {
    # filter         search_params key  value
    "read":        ("is_read",         True),
    "unread":      ("is_read",         False),
    "flagged":     ("is_flagged",      True),
    "unflagged":   ("is_flagged",      False),
    "attachments": ("has_attachment",  True),
}

# Calendar (invitation) MIME parts of a mail. A part without filename is exposed as "<event uid>.ics",
# or under the fallback name below when its content holds no UID
MAIL_ICS_CONTENT_TYPES = ("text/calendar", "application/ics")
MAIL_INVITATION_FALLBACK_FILENAME = "invitation.ics"

# Mail deletion behavior mapping to (move_to_trash, permanently) flags
DELETE_MAIL_BEHAVIOR_MAP = {
    # behavior                   move_to_trash  permanently
    "MOVE_TO_TRASH_AND_EXPUNGE": (True,         True),
    "FLAG_DELETED_ONLY":         (False,        False),
    "EXPUNGE_ONLY":              (False,        True),
    "MOVE_TO_TRASH_ONLY":        (True,         False),
}

FILTER_SECTION_FILTERS: str = "filters"
FILTER_SECTION_VACATION: str = "vacation"
FILTER_SECTION_FORWARD: str = "forward"
FILTER_SECTION_NOTIFICATION: str = "notification"

# All sections that are pushed to the Sieve server as a merged script.
FILTER_SECTIONS: tuple[str, ...] = (
    FILTER_SECTION_FILTERS,
    FILTER_SECTION_VACATION,
    FILTER_SECTION_FORWARD,
    FILTER_SECTION_NOTIFICATION,
)

# Admin Sieve scripts (SOGO_D_SIEVE_HEADER / _FOOTER) put first / last in every user's merged script.
# Not user sections: not in FILTER_SECTIONS, never stored in the user profile.
FILTER_SECTION_ADMIN_HEADER: str = "admin_header"
FILTER_SECTION_ADMIN_FOOTER: str = "admin_footer"

FILTER_FIELD_SUBJECT  = "subject"
FILTER_FIELD_FROM     = "from"
FILTER_FIELD_TO       = "to"
FILTER_FIELD_CC       = "cc"
FILTER_FIELD_TO_OR_CC = "to or cc"
FILTER_FIELD_HEADER   = "header"
FILTER_FIELD_BODY     = "body"
FILTER_FIELD_SIZE     = "size"

FILTER_OP_IS           = "is"          #exactly is
FILTER_OP_IS_NOT       = "notis"       #exactly is not
FILTER_OP_CONTAINS     = "contains"    #contains
FILTER_OP_CONTAINS_NOT = "notcontains" #does not contain
FILTER_OP_MATCHES      = "matches"     #Like is but permissive (dog will march DoG, dogs, Dog...)
FILTER_OP_MATCHES_NOT  = "notmatches"  
FILTER_OP_REGEX        = "regex"       #regex
FILTER_OP_REGEX_NOT    = "notregex"
FILTER_OP_EXISTS       = "exists"      #for field FILTER_FIELD_HEADER, does exist
FILTER_OP_EXISTS_NOT   = "notexists"
FILTER_OP_OVER         = "over"        #for field FILTER_FIELD_SIZE (size of the mail)
FILTER_OP_UNDER        = "under"

FILTER_ACTION_FILEINTO = "fileinto"
FILTER_ACTION_REDIRECT = "redirect"
FILTER_ACTION_REJECT   = "reject"
FILTER_ACTION_DISCARD  = "discard"
FILTER_ACTION_KEEP     = "keep"
FILTER_ACTION_FLAG     = "addflag"
FILTER_ACTION_NOTIFY   = "notify"
FILTER_ACTION_STOP     = "stop"

#Addresses a user can forward / notify to (SOGO_D_FORWARD_SCOPE, SOGO_D_NOTIFY_SCOPE)
RECIPIENT_SCOPE_ALL          = "all"          #Anybody
RECIPIENT_SCOPE_DOMAIN       = "domain"       #Users the user can see (address book user sources, visibility rules)
RECIPIENT_SCOPE_USER_SOURCES = "user_sources" #Any user of the domain user sources, ignoring visibility
RECIPIENT_SCOPES = (RECIPIENT_SCOPE_ALL, RECIPIENT_SCOPE_DOMAIN, RECIPIENT_SCOPE_USER_SOURCES)

#LDAP
LDAP_SCOPE_BASE = "BASE"
LDAP_SCOPE_ONE  = "ONE"
LDAP_SCOPE_SUB  = "SUB"
