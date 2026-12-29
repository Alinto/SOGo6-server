from http import HTTPStatus

class E:
    """
    Class to represent a SOGo 6 API error.

    A SOGo 6 API error has three attributes:
    - a string code 'S' + 6 numbers
    - a readable human message
    - a http code status if needed (no every error means to has a http response)
    """
    _all_codes: set = set()

    def __init__(self, c:str, m:str, h:int = HTTPStatus.INTERNAL_SERVER_ERROR):
        """
        Error representation of SOGo 6

        h, the http code status is used to differentiate the same type of RequestException
        that may needs to return a different code.

        :param c: code of the error (S000001)
        :type c: str
        :param m: human message of this error
        :type m: str
        :param h: If relevant, http code status that should be return for this error, defaults to 500
        :type h: int, optional
        :raises ValueError: if code already taken or not conform
        """
        if c in self._all_codes:
            raise ValueError(f"Error code {c} already set")
        if len(c) != 7 or c[0] != 'S':
            raise ValueError(f"Error code {c} not conform ('S' + 6 numbers)")
        self._all_codes.add(c)
        self.c = c
        self.m = m
        self.h = h

#Start error
ERROR_NO_ERROR                = E("S000000", "No Error", HTTPStatus.OK)
ERROR_SOGO_INIT               = E("S000001", "Sogo Has Not Been Configured Yet", HTTPStatus.PRECONDITION_FAILED)
ERROR_SOGO_WRONG_STATE        = E("S000002", "Sogo Is In An Unknwon State And Can't Start", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_CACHE_NOT_REACHABLE     = E("S000005", "Cache Server Is Unreachable", HTTPStatus.PRECONDITION_FAILED)
ERROR_CACHE_AUTH_FAILED       = E("S000006", "Cache Server Authentication Failed", HTTPStatus.PRECONDITION_FAILED)
ERROR_TABLE_SYSTEM_NOT_UNIQUE = E("S000007", "Sogo Table For System Settings Is Not Unique", HTTPStatus.PRECONDITION_FAILED)

#General Error
ERROR_CONFIG_ERROR = E("S000020", "A configuration Problem prevent SOGo to work properly", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_MODULE_DISABLED = E("S000021", "This Module Is Disabled For This Domain Or User. See SOGO_D_MODULE_ACCESS And US_MODULE_ACCESS", HTTPStatus.FORBIDDEN)

#FILE (generic inline file storage)
ERROR_FILE_TOO_LARGE        = E("S000040", "File Exceeds The Maximum Allowed Size", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
ERROR_FILE_TYPE_NOT_ALLOWED = E("S000041", "File Media Type Is Not Allowed", HTTPStatus.UNSUPPORTED_MEDIA_TYPE)

#CACHE
ERROR_CACHE_DATA_NOT_JSON  = E("S000100", "Cache Server Data Is Not A Json", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_CACHE_TTL_BELOW_0    = E("S000101", "Cache Server Data TTL Is Below 1", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_CACHE_RESPONSE_ERROR = E("S000102", "Cache Server Response Error", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_CACHE_SCAN_FAILED    = E("S000103", "Cache Server Scan Failed", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_CACHE_REVOKE_FAILED  = E("S000104", "Cache Server Session Revocation Failed", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_CACHE_REVOKE_KEY_FAILED = E("S000105", "Cache Server Session Revocation By Key Failed", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_REVOKE_BODY_INVALID  = E("S000106", "Revoke Request Must Contain Exactly One Of 'uid' Or 'redis_key'", HTTPStatus.BAD_REQUEST)
ERROR_CACHE_REVOKE_INACTIVE_FAILED = E("S000107", "Cache Server Inactive Session Revocation Failed", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_CACHE_LOCK_BUSY      = E("S000108", "Locked By Another Request, Retry Later", HTTPStatus.CONFLICT)
ERROR_CACHE_LOCK_KEY_INVALID = E("S000109", "Lock Keys Must Be Under The lock: Namespace", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_CACHE_LOCK_TIMEOUT   = E("S000110", "Object Being Written By Another Request, Try Again", HTTPStatus.SERVICE_UNAVAILABLE)


#LOGIN
ERROR_LOGIN_NO_DOMAIN          = E("S000200", "Login Is Domainless. See SOGO_S_DOMAINLESS_LOGIN", HTTPStatus.BAD_REQUEST)
ERROR_LOGIN_DOMAIN_UNKNOWN     = E("S000201", "Login With Unknown Domain. See SOGO_S_REJECT_UNKNOWN_DOMAIN and SOGO_S_KNOWN_DOMAIN", HTTPStatus.BAD_REQUEST)
ERROR_WRONG_AUTHORIZATION_TYPE = E("S000202", "Header Authorization Incorrect Format", HTTPStatus.UNAUTHORIZED)
ERROR_AUTHENTICATED_ROUTE      = E("S000203", "Anonymous User On Protected Endpoint", HTTPStatus.UNAUTHORIZED)
ERROR_API_NOT_JSON             = E("S000204", "Request POST/PATCH/PUT Body Is Not A Json", HTTPStatus.BAD_REQUEST)
ERROR_API_CONTENT_TYPE         = E("S000205", "Request POST/PATCH/PUT Content-Type Is Not 'application/json'", HTTPStatus.BAD_REQUEST)
ERROR_VALIDITY_TIME_BELOW_0    = E("S000206", "Voucher Validity Time Below 0", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_USER_CREDS_NOT_VALID     = E("S000207", "User credentials stores in session are not valid anymore", HTTPStatus.UNAUTHORIZED)
ERROR_LOGIN_FAILED             = E("S000208", "Login Failed: Invalid Credentials", HTTPStatus.UNAUTHORIZED)
ERROR_SSO_WRONG_AUTH_TYPE      = E("S000209", "Domain Authentication Type Does Not Match This SSO. See SOGO_D_AUTH_TYPE", HTTPStatus.BAD_REQUEST)
ERROR_SSO_PROVIDER_UNREACHABLE = E("S000210", "SSO Identity Provider Unreachable Or Answered An Invalid Response", HTTPStatus.BAD_GATEWAY)
ERROR_SSO_LOGIN_FAILED         = E("S000211", "SSO Login Failed", HTTPStatus.UNAUTHORIZED)
ERROR_SSO_USER_NOT_FOUND       = E("S000212", "SSO Login Failed: User Not Found In User Sources", HTTPStatus.UNAUTHORIZED)
ERROR_SSO_INVALID_STATE        = E("S000213", "SSO Login Failed: State Missing, Expired Or Already Used", HTTPStatus.UNAUTHORIZED)
ERROR_SSO_STATE_STORAGE_UNREACHABLE = E("S000214", "SSO Login Failed: Cache Server Storing The State Is Unreachable", HTTPStatus.SERVICE_UNAVAILABLE)
ERROR_SSO_REDIRECT_NOT_ALLOWED = E("S000215", "SSO Redirect Url Not Allowed. See SOGO_D_OPENID_ALLOW_REDIRECT", HTTPStatus.BAD_REQUEST)
ERROR_PLAIN_LOGIN_NOT_ALLOWED  = E("S000216", "Login With Password Not Allowed: The Domain Uses A SSO. See SOGO_D_AUTH_TYPE", HTTPStatus.FORBIDDEN)
ERROR_SSO_EMAIL_NOT_VERIFIED   = E("S000217", "SSO Login Failed: Email Not Verified By The Identity Provider. See SOGO_D_OPENID_REQUIRE_EMAIL_VERIFIED", HTTPStatus.UNAUTHORIZED)
ERROR_LOGIN_DOMAIN_NOT_LISTED  = E("S000232", "Login Domain Not In The List Of Login Domains. See SOGO_S_LOGIN_DOMAINS", HTTPStatus.BAD_REQUEST)
ERROR_LOGIN_BLOCKED            = E("S000233", "Login Blocked: Too Many Failed Logins, Try Again Later. See SOGO_D_LOGIN_CHECK_MAX_ATTEMPT", HTTPStatus.TOO_MANY_REQUESTS)
ERROR_LOGIN_ONBOARDING_RUNNING = E("S000234", "First Sign-In Still Running, Retry", HTTPStatus.SERVICE_UNAVAILABLE)

#MFA
ERROR_MFA_SESSION_INVALID       = E("S000218", "MFA Session Invalid Or Expired, Login Again", HTTPStatus.UNAUTHORIZED)
ERROR_MFA_CODE_INVALID          = E("S000219", "MFA Code Invalid", HTTPStatus.BAD_REQUEST)  #Not 401: a wrong code does not mean the session is invalid
ERROR_MFA_TOO_MANY_ATTEMPTS     = E("S000220", "Too Many MFA Attempts, Try Again Later", HTTPStatus.TOO_MANY_REQUESTS)
ERROR_MFA_ENFORCED              = E("S000221", "MFA Is Enforced For Your Domain And Cannot Be Disabled", HTTPStatus.FORBIDDEN)
ERROR_MFA_METHOD_NOT_ALLOWED    = E("S000222", "MFA Method Not Allowed For Your Domain", HTTPStatus.BAD_REQUEST)
ERROR_MFA_PROVIDER_REQUIRED     = E("S000223", "Several MFA Methods Are Allowed, 'provider' Must Be Given", HTTPStatus.BAD_REQUEST)
ERROR_MFA_NO_PENDING_ENROLLMENT = E("S000224", "No Pending MFA Enrollment Or Enrollment Expired", HTTPStatus.BAD_REQUEST)
ERROR_MFA_DISABLED              = E("S000225", "MFA Is Not Enabled For Your Domain", HTTPStatus.BAD_REQUEST)
ERROR_MFA_NOT_SET               = E("S000226", "No MFA Method Set For This User", HTTPStatus.NOT_FOUND)
ERROR_MFA_CODE_REQUIRED         = E("S000227", "The Code Of The Current MFA Method Is Required To Replace It", HTTPStatus.BAD_REQUEST)
ERROR_MFA_SECRET_UNREADABLE     = E("S000228", "MFA Secret Cannot Be Decrypted (SOGO_P_MFA_KEY changed?). An Admin Must Reset The User MFA", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_MFA_PASSWORD_REQUIRED     = E("S000229", "The Password Is Required To Set Up The First MFA Method", HTTPStatus.BAD_REQUEST)
ERROR_MFA_PASSWORD_INVALID      = E("S000230", "Password Invalid", HTTPStatus.BAD_REQUEST)  #Not 401: the session stays valid
#The MFA session reached SOGO_D_LOGIN_MFA_MAX_ATTEMPTS and was deleted. Not ERROR_MFA_TOO_MANY_ATTEMPTS, which is also
#returned by the per user/IP rate limits that keep the MFA session: the client must know it has to log in again.
ERROR_MFA_SESSION_KILLED        = E("S000231", "Too Many Wrong MFA Codes, Login Again", HTTPStatus.UNAUTHORIZED)

#API
ERROR_VALIDATION_ERROR      = E("S000300", "Request Data Incorrect Format", HTTPStatus.BAD_REQUEST)
ERROR_DOMAIN_NAME_TAKEN     = E("S000301", "Domain's Name Already Taken", HTTPStatus.BAD_REQUEST)
ERROR_DOMAIN_NAME_NOT_FOUND = E("S000302", "Domain's Name Not Found", HTTPStatus.NOT_FOUND)
#User source ids are generated by the settings PATCH and never change (they are stored on the "anyone" ACL rows)
ERROR_USER_SOURCE_ID_NEW      = E("S000390", "A New User Source Gets A Generated Id: Leave US_UID Out", HTTPStatus.BAD_REQUEST)
ERROR_USER_SOURCE_ID_DELETE   = E("S000391", "This User Source Cannot Be Deleted Here (Only Where It Was Created, One By One)", HTTPStatus.BAD_REQUEST)
ERROR_USER_SOURCE_ID_CHANGED  = E("S000392", "The Id (US_UID) Of A User Source Cannot Be Changed", HTTPStatus.BAD_REQUEST)

ERROR_MAIL_UID_NOT_FOUND    = E("S000303", "Mail's UID Not Found", HTTPStatus.NOT_FOUND)
ERROR_FOLDER_NAME_NOT_FOUND = E("S000304", "Folder's Name Not Found", HTTPStatus.NOT_FOUND)
ERROR_FOLDER_ALREADY_EXIST  = E("S000305", "Folder already exist", HTTPStatus.CONFLICT)
ERROR_FOLDER_CANNOT_RENAME  = E("S000306", "Folder cannot be renamed", HTTPStatus.BAD_REQUEST)
ERROR_FOLDER_NOT_UNIQUE     = E("S000307", "Folder is not unique", HTTPStatus.CONFLICT)
ERROR_FOLDER_DELIMITER      = E("S000308", "Cannot create a folder with delimiter in the name", HTTPStatus.BAD_REQUEST)
ERROR_FOLDER_SHARING_DISABLED = E("S000380", "Mail Folder Sharing Is Disabled For This Domain", HTTPStatus.FORBIDDEN)
ERROR_FOLDER_NOT_OWNER        = E("S000381", "This Folder Has Been Shared With You: Only Its Owner Can Rename It Or Change Its Type", HTTPStatus.FORBIDDEN)
ERROR_FOLDER_SPECIAL_CANNOT_RENAME = E("S000382", "A Special Folder (Inbox, Sent, Drafts, Trash, Junk, Templates...) Cannot Be Renamed", HTTPStatus.BAD_REQUEST)
ERROR_FOLDER_SPECIAL_CANNOT_CHANGE_TYPE = E("S000383", "The Type Of A Special Folder (Inbox, Sent, Drafts, Trash, Junk, Templates...) Cannot Be Changed", HTTPStatus.BAD_REQUEST)
ERROR_FOLDER_TYPE_NOT_ASSIGNABLE = E("S000384", "This Folder Type Cannot Be Assigned By The User", HTTPStatus.BAD_REQUEST)
ERROR_FOLDER_TYPE_EXT_ACCOUNT = E("S000385", "Folder Types Can Only Be Changed On The Main Account", HTTPStatus.BAD_REQUEST)
ERROR_FOLDER_CANNOT_EMPTY    = E("S000386", "Folder Cannot Be Emptied (only TRASH and JUNK folders can be emptied)", HTTPStatus.BAD_REQUEST)
ERROR_FOLDER_EXPORT_DISABLED = E("S000387", "Mail Folder Export Is Disabled For This Domain", HTTPStatus.FORBIDDEN)
ERROR_INVALID_ACTION         = E("S000309", "Invalid Action Specified", HTTPStatus.BAD_REQUEST)
ERROR_MISSING_ACTION_DATA    = E("S001306", "Missing Required Data For Action", HTTPStatus.BAD_REQUEST)

ERROR_IMAP_UNAUTHORIZED      = E("S000310", "IMAP Unauthorized - Invalid Credentials Or Insufficient Permissions", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_IMAP_CONNECTION_FAILED = E("S000311", "IMAP connection failed", HTTPStatus.SERVICE_UNAVAILABLE)
ERROR_MAILBOX_NOT_FOUND      = E("S000312", "Mailbox Not Found", HTTPStatus.NOT_FOUND)
ERROR_MAIL_DELETION          = E("S000313", "Mail Deletion Error", HTTPStatus.BAD_REQUEST)
ERROR_IMAP_LOGOUT            = E("S001300", "Try To Make An IMAP Command While Being In LOGOUT state", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_IMAP_UNAIVALABLE       = E("S001301", "IMAP Command Failed Momenteraly, Try Again Later", HTTPStatus.SERVICE_UNAVAILABLE)
ERROR_IMAP_FAILED            = E("S001302", "IMAP Command Failed, See Logs To Get More Details", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_IMAP_UNKNWON_AUTH_MECH = E("S001303", "IMAP Auth Mechanism Unknown", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_IMAP_NOT_ASCII         = E("S001304", "Name for imap command is not ascii", HTTPStatus.BAD_REQUEST)
ERROR_IMAP_READONLY          = E("S001305", "Writting Command to a readonly folder", HTTPStatus.INTERNAL_SERVER_ERROR)

ERROR_MAIL_DOWNLOAD_FAILED          = E("S000360", "Mail Download Failed", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_MAIL_ZIP_FAILED               = E("S000361", "Mail Zip Archive Creation Failed", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_MAIL_ATTACHMENT_NOT_FOUND     = E("S000367", "Mail Attachment Not Found", HTTPStatus.NOT_FOUND)
ERROR_MAIL_ATTACHMENT_DOWNLOAD_FAILED = E("S000368", "Mail Attachment Download Failed", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_MAIL_EDIT_FAILED       = E("S000366", "Failed To Open Mail For Editing", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_INVALID_ENCRYPTED_DATA = E("S000362", "Encrypted Password Is Not Valid Base64 Data", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_MAIL_SAVE_DRAFT_FAILED = E("S000365", "Mail Draft Save Failed", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_MAIL_SAVE_SENT_FAILED  = E("S000363", "Saving Sent Mail To Folder Failed", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_MAIL_DELETE_DRAFT_FAILED = E("S000364", "Deleting Draft Mail After Sending Failed", HTTPStatus.INTERNAL_SERVER_ERROR)

# tmp_draft
ERROR_TMP_DRAFT_NOT_FOUND       = E("S000370", "Tmp Draft Not Found", HTTPStatus.NOT_FOUND)
ERROR_TMP_DRAFT_LOCKED          = E("S000371", "Tmp Draft Is Locked By Another Operation", HTTPStatus.CONFLICT)
ERROR_TMP_DRAFT_OWNER_MISMATCH  = E("S000372", "Tmp Draft Does Not Belong To This User", HTTPStatus.FORBIDDEN)
ERROR_TMP_DRAFT_INSERT_FAILED   = E("S000373", "Failed To Insert Tmp Draft", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_TMP_DRAFT_UPDATE_FAILED   = E("S000374", "Failed To Update Tmp Draft", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_TMP_DRAFT_DELETE_FAILED   = E("S000375", "Failed To Delete Tmp Draft", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_TMP_DRAFT_UPLOAD_NO_FILE  = E("S000376", "No File Provided In The Upload Request", HTTPStatus.BAD_REQUEST)
ERROR_TMP_DRAFT_ATTACHMENT_FAILED = E("S000377", "Failed To Add Attachment To Draft", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_TMP_DRAFT_ATTACHMENT_NOT_FOUND = E("S000378", "Attachment Not Found In Draft", HTTPStatus.NOT_FOUND)
ERROR_TMP_DRAFT_DELETE_ATTACHMENT_FAILED = E("S000379", "Failed To Delete Attachment From Draft", HTTPStatus.INTERNAL_SERVER_ERROR)


#User Profile
ERROR_USER_PROFILE_DUPLICATE         = E("S000314", "Multiple User Profiles Found For Same UID", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_USER_PROFILE_CREATION_FAILED   = E("S000315", "User Profile Creation Failed", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_USER_PROFILE_INSERT_MISMATCH   = E("S000316", "User Profile Insert Row Count Mismatch", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_USER_PROFILE_NOT_FOUND         = E("S000317", "User Profile Not Found", HTTPStatus.NOT_FOUND)
ERROR_USER_PROFILE_UPDATE_FAILED     = E("S000318", "User Profile Update Failed", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_USER_PROFILE_NO_IDENTITY       = E("S000319", "Account must have at least wone identity", HTTPStatus.BAD_REQUEST)
ERROR_USER_PROFILE_MISMATCH_CLASS_DB = E("S000326", "User profile colums differentiate from UserProfile class attributes", HTTPStatus.INTERNAL_SERVER_ERROR)

#External Accounts
ERROR_EXTERNAL_ACCOUNT_NOT_FOUND    = E("S000320", "External Account Not Found", HTTPStatus.NOT_FOUND)
ERROR_EXTERNAL_ACCOUNT_HASH_CONFLICT= E("S000321", "External Account Hash Conflict", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_EXTERNAL_ACCOUNT_INVALID_DATA = E("S000322", "External Account Invalid Data", HTTPStatus.BAD_REQUEST)
ERROR_EXTERNAL_ACCOUNT_ALREADY_EXISTS = E("S000323", "External Account Already Exists", HTTPStatus.BAD_REQUEST)

#Main Account
ERROR_MAIN_ACCOUNT_NOT_FOUND = E("S000324", "Main Account Not Found", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_MAIN_ACCOUNT_CANNOT_BE_DELETED = E("S000325", "Main Account Cannot Be Deleted", HTTPStatus.FORBIDDEN)


#Domain Restrictions
ERROR_EXTERNAL_ACCOUNT_FORBIDDEN = E("S000330", "External account creation is forbidden for your domain", HTTPStatus.FORBIDDEN)
ERROR_IDENTITIES_FORBIDDEN = E("S000331", "Multiple identities are forbidden in your main account for your domain", HTTPStatus.FORBIDDEN)
ERROR_IDENTITIES_CUSTOM_FROM_FORBIDDEN = E("S000332", "Custom 'from' email in identities is forbidden for your domain", HTTPStatus.FORBIDDEN)
ERROR_IDENTITIES_CUSTOM_NAME_FORBIDDEN = E("S000333", "Custom name in identities is forbidden for your domain", HTTPStatus.FORBIDDEN)
ERROR_IDENTITIES_CUSTOM_REPLY_TO_FORBIDDEN = E("S000334", "Custom reply-to email in identities is forbidden for your domain", HTTPStatus.FORBIDDEN)
ERROR_SIGNATURE_SIZE_EXCEEDED = E("S000335", "Signature size exceeds the maximum allowed limit for your domain", HTTPStatus.FORBIDDEN)
ERROR_MAIL_MAX_RECIPIENT_EXCEEDED = E("S000342", "Number of recipients (to + cc + bcc) exceeds the maximum allowed for your domain", HTTPStatus.FORBIDDEN)

#SMTP
ERROR_SMTP_CONNECTION_FAILED      = E("S001400", "SMTP connection failed", HTTPStatus.SERVICE_UNAVAILABLE)
ERROR_SMTP_UNAUTHORIZED           = E("S001401", "", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_SMTP_FAILED                 = E("S001402", "", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_SMTP_UNKNWON_AUTH_MECH      = E("S001403", "", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_SMTP_CONNECT_ERROR          = E("S001404", "", HTTPStatus.SERVICE_UNAVAILABLE)
ERROR_SMTP_SERVER_DISCONNECTED    = E("S001405", "", HTTPStatus.SERVICE_UNAVAILABLE)
ERROR_SMTP_RECIPIENTS_REFUSED     = E("S001406", "", HTTPStatus.BAD_REQUEST)
ERROR_SMTP_SENDER_REFUSED         = E("S001407", "", HTTPStatus.BAD_REQUEST)
ERROR_SMTP_DATA_ERROR             = E("S001408", "", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_SMTP_RESPONSE_ERROR         = E("S001409", "", HTTPStatus.INTERNAL_SERVER_ERROR)

#Sieve
ERROR_CONFIG_WRONG_MAIL_FILTERING = E("S001500", "Mail filtering server type is unknown or not supported", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_SIEVE_CONNECTION_FAILED     = E("S001501", "Sieve connection failed", HTTPStatus.SERVICE_UNAVAILABLE)
ERROR_SIEVE_AUTH_FAILED           = E("S001502", "Sieve authentication failed: invalid credentials or unsupported mechanism", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_SIEVE_UNKNOWN_AUTH_MECH     = E("S001503", "Sieve authentication mechanism is unknown or not supported by server", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_SIEVE_COMMAND_FAILED        = E("S001504", "Sieve command failed", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_SIEVE_SCRIPT_NOT_FOUND      = E("S001505", "Sieve script not found", HTTPStatus.NOT_FOUND)
ERROR_SIEVE_SCRIPT_INVALID        = E("S001506", "Sieve script content is invalid", HTTPStatus.BAD_REQUEST)
ERROR_SIEVE_LOGOUT                = E("S001507", "Sieve command issued while not connected", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_SIEVE_PUSH_FAILED           = E("S001508", "Failed To Push Filters To Sieve", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_SIEVE_CAPABILITY_NOT_FOUND  = E("S001509", "Sieve capability not found in server response", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_MAIL_FILTERING_DISABLED     = E("S001510", "Mail Filtering Is Disabled For This Domain", HTTPStatus.FORBIDDEN)
ERROR_MAIL_FILTER_FEATURE_DISABLED = E("S001511", "This Mail Filter Feature Is Disabled For This Domain", HTTPStatus.FORBIDDEN)
ERROR_MAIL_FILTER_ADDRESS_NOT_ALLOWED = E("S001512", "Forward Or Notify Address Not Allowed For This Domain", HTTPStatus.FORBIDDEN)

#Search
ERROR_MAIL_SEARCH_FAILED = E("S000338", "IMAP search command failed", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_MAIL_SEARCH_INVALID_DATE = E("S000339", "Invalid date format in search parameters, expected ISO 8601", HTTPStatus.BAD_REQUEST)

#Quota
ERROR_IMAP_QUOTA_NOT_SUPPORTED = E("S000336", "IMAP server does not support QUOTA extension", HTTPStatus.NOT_IMPLEMENTED)
ERROR_IMAP_QUOTA_FAILED        = E("S000337", "IMAP GETQUOTAROOT command failed", HTTPStatus.INTERNAL_SERVER_ERROR)

#Preferences
ERROR_PREF_UNKNOWN_SUB = E("S000340", "Subparent of User Settings does not exist", HTTPStatus.BAD_REQUEST)
ERROR_FOLDER_KEY_NOT_FOUND = E("S000341", "Folder Key Not Found In Folders Preferences", HTTPStatus.NOT_FOUND)

#Delegations
ERROR_DELEGATION_NOT_FOUND = E("S000350", "Delegation Not Found", HTTPStatus.NOT_FOUND)
ERROR_DELEGATION_ALREADY_EXISTS = E("S000351", "Delegation Already Exists", HTTPStatus.BAD_REQUEST)
ERROR_DELEGATION_INVALID_EMAIL = E("S000352", "Invalid Email Address For Delegation", HTTPStatus.BAD_REQUEST)

#Database
ERROR_BUG_UNKNWON_TABLE        = E("S000400", "Database Unknown Table", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_BUG_UNKNWON_COLUMN       = E("S000401", "Database Unknown Column", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_BUG_UNKNOWN_ORDER        = E("S000402", "Database Unknown Order Name", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_QUERY_DELETION_ROWS      = E("S000403", "Database Deletion Query Is Unexpected", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_QUERY_DELETION_CONDITION = E("S000404", "Database Deletion Query Delete Everything", HTTPStatus.INTERNAL_SERVER_ERROR)

#Config
ERROR_CONFIG_WRONG_MAIL_SERVER = E("S000500", "Mail server type is unknown or not supported", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_CONFIG_WRONG_US_SERVER = E("S000501", "User Source server type is unknown or not supported", HTTPStatus.INTERNAL_SERVER_ERROR)

#Calendar
ERROR_CALENDAR_ICS_FETCH_FAILED = E("S000600", "Failed To Fetch ICS Calendar Feed", HTTPStatus.BAD_GATEWAY)
ERROR_CALENDAR_ICS_PARSE_FAILED = E("S000601", "Failed To Parse ICS Calendar Content", HTTPStatus.UNPROCESSABLE_ENTITY)
ERROR_CALENDAR_NOT_FOUND        = E("S000602", "Calendar Not Found", HTTPStatus.NOT_FOUND)
ERROR_CALENDAR_DUPLICATE        = E("S000603", "Calendar Already Exists", HTTPStatus.CONFLICT)
ERROR_CALENDAR_NOT_SUPPORTED    = E("S000604", "Operation Not Supported On This Calendar Source", HTTPStatus.METHOD_NOT_ALLOWED)
ERROR_CALENDAR_EVENT_NOT_FOUND  = E("S000605", "Calendar Event Not Found", HTTPStatus.NOT_FOUND)
ERROR_CALENDAR_DATE_RANGE_TOO_LARGE = E("S000606", "Event Fetch Range Exceeds Maximum Allowed Period", HTTPStatus.BAD_REQUEST)
ERROR_CALENDAR_EVENT_DUPLICATE      = E("S000607", "Calendar Event Already Exists", HTTPStatus.CONFLICT)
ERROR_CALENDAR_EVENT_INSERT_FAILED  = E("S000608", "Failed To Persist Calendar Event", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_CALENDAR_EVENT_UPDATE_FAILED  = E("S000609", "Failed To Update Calendar Event", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_CALENDAR_TASK_NOT_FOUND       = E("S000610", "Calendar Job Not Found", HTTPStatus.NOT_FOUND)
ERROR_CALENDAR_JSON_PARSE_FAILED      = E("S000611", "Failed To Parse Calendar JSON Content", HTTPStatus.UNPROCESSABLE_ENTITY)
ERROR_CALENDAR_EVENT_NOT_RECURRING    = E("S000612", "Event Is Not Recurring", HTTPStatus.BAD_REQUEST)
ERROR_CALENDAR_OCCURRENCE_NOT_FOUND   = E("S000613", "Occurrence Not Found", HTTPStatus.NOT_FOUND)
ERROR_CALENDAR_FREEBUSY_DATE_RANGE_TOO_LARGE = E("S000614", "Free/Busy Range Exceeds Maximum Allowed Period", HTTPStatus.BAD_REQUEST)
ERROR_CALENDAR_FREEBUSY_INVALID_REQUEST      = E("S000615", "Invalid Free/Busy iCalendar Request", HTTPStatus.BAD_REQUEST)
ERROR_CALENDAR_IMIP_INVALID_REQUEST          = E("S000616", "Invalid iMIP Message", HTTPStatus.BAD_REQUEST)
ERROR_CALENDAR_ATTENDANCE_UPDATE_FAILED      = E("S000617", "Failed To Update Attendance Status", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_CALENDAR_NOT_ORGANIZER                 = E("S000618", "Only The Organizer Can Modify This Event", HTTPStatus.FORBIDDEN)
ERROR_CALENDAR_EVENT_DURATION_TOO_LONG       = E("S000619", "Event Duration Exceeds Maximum Allowed", HTTPStatus.BAD_REQUEST)
ERROR_CALENDAR_ACCESS_DENIED                 = E("S000620", "Access Denied To This Calendar", HTTPStatus.FORBIDDEN)
ERROR_CALENDAR_IMPORT_NO_FILE                = E("S000621", "No File Provided In The Import Request", HTTPStatus.BAD_REQUEST)
ERROR_CALENDAR_IMPORT_TOO_LARGE              = E("S000622", "Import Payload Exceeds Maximum Allowed Size", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
ERROR_CALENDAR_PUBLIC_LINK_DISABLED          = E("S000623", "Public Calendar Link Is Disabled For This Domain", HTTPStatus.FORBIDDEN)
ERROR_CALENDAR_EXPORT_FORMAT_UNSUPPORTED     = E("S000624", "Requested Export Format Is Not Supported", HTTPStatus.NOT_ACCEPTABLE)
ERROR_CALENDAR_IMIP_SENDER_MISMATCH          = E("S000625", "iMIP Sender Is Not The Event Organizer", HTTPStatus.FORBIDDEN)
ERROR_CALENDAR_SHARING_DISABLED              = E("S000626", "Calendar Sharing Is Disabled For This Domain", HTTPStatus.FORBIDDEN)
ERROR_CALENDAR_END_BEFORE_START              = E("S000627", "End Time Must Be After Start Time", HTTPStatus.BAD_REQUEST)
ERROR_CALENDAR_IMIP_REPLY_SENDER_MISMATCH    = E("S000628", "iMIP Sender Is Not The Replying Attendee", HTTPStatus.FORBIDDEN)
ERROR_CALENDAR_EVENT_REVISION_OBSOLETE       = E("S000629", "Event Has Been Revised Since It Was Read", HTTPStatus.CONFLICT)
ERROR_CALENDAR_NOT_ATTENDEE                  = E("S000630", "Not An Attendee Of This Event", HTTPStatus.FORBIDDEN)
ERROR_CALENDAR_CANNOT_SUBSCRIBE_OWN          = E("S000631", "Cannot Subscribe To Your Own Calendar", HTTPStatus.BAD_REQUEST)
ERROR_CALENDAR_EVENT_TYPE_CHANGED            = E("S000644", "An Event Cannot Be Replaced By A Task Or The Reverse", HTTPStatus.FORBIDDEN)
ERROR_CALENDAR_ICS_EVENTS_INVALID            = E("S000633", "ICS Must Hold One Event With Its Occurrences Or One Task", HTTPStatus.UNPROCESSABLE_ENTITY)
ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED     = E("S000634", "These Occurrences Of An Event Cannot Be Written", HTTPStatus.FORBIDDEN)
ERROR_CALENDAR_FREEBUSY_TOO_MANY_ATTENDEES   = E("S000635", "Too Many Attendees In The Free/Busy Request", HTTPStatus.BAD_REQUEST)
ERROR_CALENDAR_EVENT_FILE_NOT_FOUND          = E("S000636", "Event File Not Found", HTTPStatus.NOT_FOUND)
ERROR_CALENDAR_EVENT_FILES_TOO_MANY          = E("S000637", "Too Many Files In The Event", HTTPStatus.FORBIDDEN)
ERROR_CALENDAR_EVENT_FILE_GONE               = E("S000638", "Event File No Longer Stored", HTTPStatus.GONE)
ERROR_CALENDAR_EVENT_FILE_UNKNOWN            = E("S000639", "Event File Cited Is Unknown", HTTPStatus.FORBIDDEN)
ERROR_CALENDAR_PROPOSAL_BY_ORGANIZER         = E("S000642", "The Organizer Cannot Propose A New Time", HTTPStatus.FORBIDDEN)
ERROR_CALENDAR_NO_PROPOSAL                   = E("S000643", "No New Time Proposed By This Attendee", HTTPStatus.NOT_FOUND)
ERROR_CALENDAR_EXPORT_DISABLED               = E("S000632", "Calendar Export Is Disabled For This Domain", HTTPStatus.FORBIDDEN)
ERROR_CALENDAR_RESOURCE_ACCESS_DENIED        = E("S000645", "Cannot Access Resource", HTTPStatus.FORBIDDEN)
ERROR_CALENDAR_RESOURCE_BUSY                 = E("S000646", "Resource Is Already Booked", HTTPStatus.CONFLICT)
ERROR_CALENDAR_RESOURCE_MAX_BOOKINGS         = E("S000647", "Maximum Number Of Simultaneous Bookings Reached For Resource", HTTPStatus.CONFLICT)
ERROR_CALENDAR_INVALID_DATE_RANGE            = E("S000648", "End Must Be After Start", HTTPStatus.BAD_REQUEST)
ERROR_CALENDAR_RESOURCE_NOT_FOUND            = E("S000649", "Resource Not Found", HTTPStatus.NOT_FOUND)
ERROR_CALENDAR_RESOURCE_LOCKED               = E("S000650", "Resource Is Being Booked By Another Request, Retry", HTTPStatus.CONFLICT)
ERROR_CALENDAR_SYNC_RUNNING                  = E("S000651", "A Sync Of This Calendar Is Already Running", HTTPStatus.CONFLICT)
ERROR_CALENDAR_DEFAULT_NOT_DELETABLE         = E("S000652", "The Default Calendar Cannot Be Deleted", HTTPStatus.FORBIDDEN)
ERROR_CALENDAR_DEFAULT_NOT_RENAMABLE         = E("S000653", "The Default Calendar Cannot Be Renamed", HTTPStatus.FORBIDDEN)

#the contacts
ERROR_CONTACT_JSON_PARSE_FAILED              = E("S000700", "Failed To Parse Contact JSON Content", HTTPStatus.UNPROCESSABLE_ENTITY)
ERROR_CONTACT_ADDRESSBOOK_NOT_FOUND          = E("S000701", "Address Book Not Found", HTTPStatus.NOT_FOUND)
ERROR_CONTACT_ADDRESSBOOK_DUPLICATE          = E("S000702", "Address Book Already Exists", HTTPStatus.CONFLICT)
ERROR_CONTACT_NOT_FOUND                      = E("S000703", "Contact Not Found", HTTPStatus.NOT_FOUND)
ERROR_CONTACT_DUPLICATE                      = E("S000704", "Contact Already Exists", HTTPStatus.CONFLICT)
ERROR_CONTACT_INSERT_FAILED                  = E("S000705", "Failed To Persist Contact", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_CONTACT_UPDATE_FAILED                  = E("S000706", "Failed To Update Contact", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_CONTACT_ADDRESSBOOK_NOT_SUPPORTED      = E("S000707", "Operation Not Supported On This Address Book Source", HTTPStatus.METHOD_NOT_ALLOWED)
ERROR_CONTACT_ADDRESSBOOK_READ_ONLY          = E("S000708", "Address Book Is Read-Only", HTTPStatus.FORBIDDEN)
ERROR_CONTACT_ACCESS_DENIED                  = E("S000709", "Access Denied To This Address Book", HTTPStatus.FORBIDDEN)
ERROR_CONTACT_LIST_NOT_FOUND                 = E("S000710", "Distribution List Not Found", HTTPStatus.NOT_FOUND)
ERROR_CONTACT_LIST_DUPLICATE                 = E("S000711", "Distribution List Already Exists", HTTPStatus.CONFLICT)
ERROR_CONTACT_LIST_INSERT_FAILED             = E("S000712", "Failed To Persist Distribution List", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_CONTACT_LIST_UPDATE_FAILED             = E("S000713", "Failed To Update Distribution List", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_CONTACT_LIST_MEMBER_INVALID            = E("S000714", "Distribution List Member Is Not A Contact Of This Address Book", HTTPStatus.UNPROCESSABLE_ENTITY)
ERROR_CONTACT_EXPORT_FORMAT_UNSUPPORTED      = E("S000715", "Requested Export Format Is Not Supported", HTTPStatus.NOT_ACCEPTABLE)
ERROR_CONTACT_IMPORT_NO_FILE                 = E("S000716", "No File Provided In The Import Request", HTTPStatus.BAD_REQUEST)
ERROR_CONTACT_IMPORT_TOO_LARGE               = E("S000717", "Import Payload Exceeds Maximum Allowed Size", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
ERROR_CONTACT_IMPORT_PARSE_FAILED            = E("S000718", "Failed To Parse The Import Document", HTTPStatus.UNPROCESSABLE_ENTITY)
ERROR_CONTACT_DISPLAY_NAME_REQUIRED          = E("S000719", "Contact Display Name Is Required", HTTPStatus.UNPROCESSABLE_ENTITY)
ERROR_CONTACT_SHARING_DISABLED               = E("S000720", "Address Book Sharing Is Disabled For This Domain", HTTPStatus.FORBIDDEN)
ERROR_CONTACT_CANNOT_SUBSCRIBE_OWN           = E("S000721", "Cannot Subscribe To Your Own Address Book", HTTPStatus.BAD_REQUEST)
ERROR_CONTACT_FIELD_TOO_LONG                 = E("S000723", "Contact Field Longer Than It Can Be Stored", HTTPStatus.UNPROCESSABLE_ENTITY)
ERROR_CONTACT_EXPORT_DISABLED                = E("S000722", "Address Book Export Is Disabled For This Domain", HTTPStatus.FORBIDDEN)
ERROR_CONTACT_DEFAULT_NOT_DELETABLE          = E("S000724", "The Default Address Book Cannot Be Deleted", HTTPStatus.FORBIDDEN)
ERROR_CONTACT_DEFAULT_NOT_RENAMABLE          = E("S000725", "The Default Address Book Cannot Be Renamed", HTTPStatus.FORBIDDEN)

#AGENT / TASK
ERROR_JOB_NOT_FOUND        = E("S000800", "Job Not Found", HTTPStatus.NOT_FOUND)
ERROR_JOB_FORBIDDEN        = E("S000801", "Job Does Not Belong To Current User", HTTPStatus.FORBIDDEN)
ERROR_JOB_NOT_READY        = E("S000802", "Job Has Not Completed Yet", HTTPStatus.CONFLICT)
ERROR_JOB_NO_RESULT        = E("S000803", "Job Has No Downloadable Result", HTTPStatus.GONE)
ERROR_JOB_CONCURRENT_LIMIT = E("S000804", "Concurrent Job Limit Reached", HTTPStatus.CONFLICT)

#User Source
ERROR_US_NOT_UNIQUE_USER = E("S000904", "User Source returns more than 1 entry for a unique user", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_US_USER_UNIT_MISSING = E("S000920", "US_UNIT_FIELD is set but user doesn't have unit value", HTTPStatus.FORBIDDEN)

#Ldap user source
ERROR_LDAP_CANNOT_CONNECT = E("S000900", "Cannot connect to the ldap server", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_LDAP_BIND_WRONG_CRED = E("S000901", "Wrong bind dn credentials for the ldap server", HTTPStatus.UNAUTHORIZED)
ERROR_LDAP_CANNOT_BIND = E("S000902", "Cannot bind to the ldap server", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_LDAP_CANNOT_SEARCH = E("S000903", "Cannot search into the ldap server", HTTPStatus.INTERNAL_SERVER_ERROR)

#DB user source
ERROR_US_DB_MISSING_TABLE = E("S000905", "DB User Source Table is Missing", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_US_DB_MISSING_PWD = E("S000906", "DB User Source is Missing Password Colomn", HTTPStatus.INTERNAL_SERVER_ERROR)

# ADMIN AUTH
ERROR_ADMIN_LOGIN_FAILED   = E("S001000", "Admin Login Failed: Invalid Credentials", HTTPStatus.UNAUTHORIZED)
ERROR_ADMIN_AUTH_NOT_CONFIG = E("S001001", "Admin Authentication Not Configured", HTTPStatus.PRECONDITION_FAILED)

#SHARE (generic resource sharing: calendars, addressbooks, mail folders - sogo6_acl)
ERROR_SHARE_NOT_FOUND             = E("S001100", "Share Not Found", HTTPStatus.NOT_FOUND)
ERROR_SHARE_TARGET_USER_NOT_FOUND = E("S001101", "Target User Not Found", HTTPStatus.NOT_FOUND)
ERROR_SHARE_CANNOT_SHARE_WITH_SELF = E("S001102", "Cannot Share A Resource With Its Own Owner", HTTPStatus.BAD_REQUEST)
ERROR_SHARE_PERMISSIONS_RIGHTS_MISMATCH = E("S001103", "Simplified 'permissions' And Advanced 'rights' Fields Are Inconsistent", HTTPStatus.BAD_REQUEST)
ERROR_SHARE_ANY_AUTH_DISABLED = E("S001104", "Sharing With Any Authenticated User Is Disabled For This Domain", HTTPStatus.FORBIDDEN)

#DAV
ERROR_DAV_INSECURE_CONNECTION     = E("S001200", "Basic Authentication Refused On A Connection Without TLS", HTTPStatus.FORBIDDEN)
ERROR_DAV_PASSWORD_LOGIN_DISABLED = E("S001201", "Password Login Is Disabled For This Domain", HTTPStatus.FORBIDDEN)
ERROR_DAV_LOGIN_BLOCKED           = E("S001202", "Login Blocked After Too Many Wrong Passwords", HTTPStatus.TOO_MANY_REQUESTS)
ERROR_DAV_XML_INVALID             = E("S001203", "Request Body Is Not Valid DAV XML", HTTPStatus.BAD_REQUEST)
ERROR_DAV_RESOURCE_NOT_FOUND      = E("S001204", "DAV Resource Not Found", HTTPStatus.NOT_FOUND)
ERROR_DAV_PROPFIND_INFINITE_DEPTH = E("S001205", "PROPFIND Depth Must Be 0 Or 1", HTTPStatus.FORBIDDEN)
ERROR_DAV_DEPTH_INVALID           = E("S001206", "Depth Header Must Be 0, 1 Or Infinity", HTTPStatus.BAD_REQUEST)
ERROR_DAV_REPORT_NOT_SUPPORTED    = E("S001207", "Report Not Supported", HTTPStatus.FORBIDDEN)
ERROR_DAV_FILTER_NOT_SUPPORTED    = E("S001208", "Filter Of A Report Not Supported", HTTPStatus.FORBIDDEN)
ERROR_DAV_FILTER_INVALID          = E("S001209", "Filter Of A Report Invalid", HTTPStatus.FORBIDDEN)
ERROR_DAV_PRECONDITION_FAILED     = E("S001211", "Condition Of The Request Not Met", HTTPStatus.PRECONDITION_FAILED)
ERROR_DAV_PARENT_NOT_FOUND        = E("S001212", "Parent Collection Of The DAV Resource Not Found", HTTPStatus.CONFLICT)
ERROR_DAV_CALENDAR_DATA_NOT_SUPPORTED = E("S001213", "Calendar Object Is Not Sent As iCalendar", HTTPStatus.FORBIDDEN)
ERROR_DAV_CALENDAR_DATA_INVALID       = E("S001214", "Calendar Object Is Not Valid iCalendar", HTTPStatus.FORBIDDEN)
ERROR_DAV_CALENDAR_OBJECT_TOO_LARGE   = E("S001217", "Calendar Object Larger Than The Maximum Size", HTTPStatus.FORBIDDEN)
ERROR_DAV_PROPERTY_NOT_WRITABLE   = E("S001218", "DAV Property Cannot Be Written", HTTPStatus.FORBIDDEN)
ERROR_DAV_PROPERTY_VALUE_INVALID  = E("S001219", "Value Of The DAV Property Not Valid", HTTPStatus.CONFLICT)
ERROR_DAV_CALDAV_DISABLED         = E("S001220", "CalDAV Is Disabled For This Domain", HTTPStatus.FORBIDDEN)
ERROR_DAV_ORGANIZER_NOT_OWNER     = E("S001221", "Organizer Is Not The Owner Of The Calendar", HTTPStatus.FORBIDDEN)
ERROR_DAV_ORGANIZER_NOT_OUTBOX_OWNER = E("S001222", "Organizer Is Not The Owner Of The Outbox", HTTPStatus.FORBIDDEN)
ERROR_DAV_ACTION_INVALID          = E("S001223", "Action Of The POST Missing Or Unknown", HTTPStatus.FORBIDDEN)
ERROR_DAV_RID_NOT_SUPPORTED       = E("S001224", "Files Of A Single Occurrence Not Supported", HTTPStatus.FORBIDDEN)
ERROR_DAV_MANAGED_ID_INVALID      = E("S001225", "Managed ID Missing, Unexpected Or Unknown", HTTPStatus.FORBIDDEN)
ERROR_DAV_COLLATION_NOT_SUPPORTED = E("S001226", "Collation Of A Text Match Not Supported", HTTPStatus.FORBIDDEN)
ERROR_DAV_ADDRESS_DATA_CONVERSION_NOT_SUPPORTED = E(
    "S001227", "Address Data Asked In A Type Or Version Not Supported", HTTPStatus.FORBIDDEN
)
ERROR_DAV_ADDRESS_DATA_NOT_SUPPORTED = E("S001228", "Address Object Is Not Sent As vCard", HTTPStatus.FORBIDDEN)
ERROR_DAV_ADDRESS_DATA_INVALID    = E("S001229", "Address Object Is Not One Valid vCard", HTTPStatus.FORBIDDEN)
ERROR_DAV_ADDRESS_OBJECT_TOO_LARGE = E("S001230", "Address Object Larger Than The Maximum Size", HTTPStatus.FORBIDDEN)
ERROR_DAV_REQUEST_TOO_LARGE       = E("S001231", "Request Names Too Many Resources Or Properties", HTTPStatus.FORBIDDEN)
ERROR_DAV_RESOURCETYPE_INVALID    = E("S001238", "Type Of The Collection To Create Not Supported", HTTPStatus.FORBIDDEN)
ERROR_DAV_CALENDAR_LOCATION_INVALID = E("S001239", "No Calendar Can Be Created At This URL", HTTPStatus.FORBIDDEN)
ERROR_DAV_ADDRESSBOOK_LOCATION_INVALID = E("S001240", "No Address Book Can Be Created At This URL", HTTPStatus.FORBIDDEN)
ERROR_DAV_BODY_NOT_XML            = E("S001241", "Body Of The Request Not Sent As XML", HTTPStatus.UNSUPPORTED_MEDIA_TYPE)

#MAIL CRYPTO (S/MIME and OpenPGP)
ERROR_CRYPTO_DISABLED              = E("S001600", "This Mail Encryption Protocol Is Disabled For This Domain", HTTPStatus.FORBIDDEN)
ERROR_CRYPTO_BAD_KEY_FILE          = E("S001601", "The Key Or Certificate File Can Not Be Read", HTTPStatus.BAD_REQUEST)
ERROR_CRYPTO_BAD_PASSWORD          = E("S001602", "Wrong Password For The Key Or Certificate File", HTTPStatus.BAD_REQUEST)
ERROR_CRYPTO_KEY_EMAIL_MISMATCH    = E("S001603", "The Key Or Certificate Does Not Match The Account Email Address", HTTPStatus.BAD_REQUEST)
ERROR_CRYPTO_KEY_EXPIRED           = E("S001604", "The Key Or Certificate Is Expired", HTTPStatus.BAD_REQUEST)
ERROR_CRYPTO_KEY_UNSUPPORTED       = E("S001605", "The Key Or Certificate Is Not Supported", HTTPStatus.BAD_REQUEST)
ERROR_CRYPTO_NO_OWN_KEY            = E("S001606", "No Usable Key For The Sender Address", HTTPStatus.BAD_REQUEST)
ERROR_CRYPTO_MISSING_RECIPIENT_KEYS = E("S001607", "Some Recipients Have No Usable Key", HTTPStatus.UNPROCESSABLE_ENTITY)
ERROR_CRYPTO_KEY_NOT_FOUND         = E("S001609", "Key Not Found", HTTPStatus.NOT_FOUND)
ERROR_CRYPTO_MESSAGE_TOO_LARGE     = E("S001610", "Message Too Large To Be Signed Or Encrypted", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
ERROR_CRYPTO_KEY_LIMIT             = E("S001611", "Maximum Number Of Keys Reached", HTTPStatus.BAD_REQUEST)
ERROR_CRYPTO_CONFIRM_REQUIRED      = E("S001612", "Deleting Your Own Key Makes The Mails Encrypted For It Unreadable: Confirmation Required", HTTPStatus.BAD_REQUEST)
ERROR_CRYPTO_KEY_ALREADY_EXISTS    = E("S001613", "This Key Already Exists", HTTPStatus.CONFLICT)
ERROR_CRYPTO_OPERATION_FAILED      = E("S001614", "Mail Signature Or Encryption Failed", HTTPStatus.INTERNAL_SERVER_ERROR)
ERROR_CRYPTO_PROTOCOL_CONFLICT     = E("S001615", "This Account Already Uses The Other Protocol: Delete Its Keys First", HTTPStatus.FORBIDDEN)
ERROR_CRYPTO_NO_SIGNER             = E("S001616", "This Mail Has No Signer Certificate Or Known Key", HTTPStatus.NOT_FOUND)

#Client configuration
ERROR_CLIENT_CONFIG_UNKNOWN_CLIENT = E("S001700", "Unknown Client To Configure", HTTPStatus.NOT_FOUND)
ERROR_CLIENT_CONFIG_NOTHING_TO_CONFIGURE = E("S001701", "Nothing To Configure For This Domain", HTTPStatus.NOT_FOUND)
ERROR_CLIENT_CONFIG_NOT_A_FILE = E("S001702", "The Configuration Of This Client Is Not A File", HTTPStatus.BAD_REQUEST)
ERROR_CLIENT_CONFIG_DOWNLOAD_NOT_FOUND = E("S001703", "Unknown Or Expired Download", HTTPStatus.NOT_FOUND)
ERROR_CLIENT_CONFIG_DISABLED = E("S001704", "Client Configuration Is Disabled For This Domain", HTTPStatus.FORBIDDEN)

#the bugs
ERROR_UNKOWN = E("S999999", "Undefined Error", HTTPStatus.INTERNAL_SERVER_ERROR)
