# -*- coding: utf-8 -*-

"""
This file contains dictionnary matching the SOGo 5 parameters to SOGo 6 parameters adn vice-versa
"""

#Tip: 256 means 5 to 6. 625 means 6 to 5
#Tip: A value of None means the settings is either irrvelant or handle by something else
#Tip: The bible of SOGo 5 is here -> https://www.sogo.nu/files/docs/SOGoInstallationGuide.html

system_526 = {
    # Authentication by sogo settings, now domains settings to allow making method by domain.
    "SOGoAuthenticationType": "SOGO_D_AUTH_TYPE", # Now this is a domain parameter, see DomainSettings

        #Auth Cas settings
        "SOGoCASServiceURL":      "SOGO_D_CAS_URL",
        "SOGoCASLogoutEnabled":   "SOGO_D_CAS_LOGOUT_ENABLED",

        #Auth SAML2 settings
        "SOGoSAML2CertificateLocation":    "",    #TODO but first, undesrtand the saml2 protocol...
        "SOGoSAML2IdpCertificateLocation": "",
        "SOGoSAML2IdpMetadataLocation":    "",
        "SOGoSAML2IdpPublicKeyLocation":   "",
        "SOGoSAML2LoginAttribute":         "",
        "SOGoSAML2LogoutEnabled":          "",
        "SOGoSAML2LogoutURL":              "",
        "SOGoSAML2PrivateKeyLocation":     "",

        #Auth OpenId
        "OCSOpenIdURL":                 None, #This table is no more needed in SOGo6
        "SOGoOpenIdConfigUrl":          "SOGO_D_OPENID_CONFIG_URL", #contains the well-known configuration like https://myopenid.net/.well-known/openid-configuration
        "SOGoOpenIdClient":             "SOGO_D_OPENID_CLIENT_ID", #OAuth client id (D12: renamed from SOGO_D_OPENID_CLIENT_NAME)
        "SOGoOpenIdClientSecret":       "SOGO_D_OPENID_CLIENT_SECRET", #Secret of the openid client
        "SOGoOpenIdScope":              "SOGO_D_OPENID_SCOPE", #Scope of the openid client
        "SOGoOpenIdEmailParam":         "SOGO_D_OPENID_EMAIL", #Paramester from USerProfile that contains the mail of the user
        "SOGoOpenIdEnableRefreshToken": "SOGO_D_OPENID_REFRESH_ENABLE", #refresh mechanism
        "SOGoOpenIdTokenCheckInterval": "SOGO_D_OPENID_TOKEN_CHECK_INTERVAL", #Once the token is check valid, don't do it for this number of seconds
        "SOGoOpenIdLogoutEnabled":      "SOGO_D_OPENID_ENDSESSION_ENABLED", #Autodetected by sogo

    # Authentication made by a proxy and sogo trust it
    "SOGoTrustProxyAuthentication": "", #TODO see backArchi info in Authentication chapter
    "SOGoEncryptionKey":            "",

    # Cache system, change from memcached to redis
    "SOGoCacheCleanupInterval": None, # ENV, but do we set it for all params????
    "SOGoMemcachedHost":        None, # Redis is used now, see SOGO_P_REDIS_URL.


    # Calendar Settings
    "SOGoCalendarEnableJitsiLink": "SOGO_D_JITSI_LINK_ENABLED", #Move to domain, careful default value was False and is now True
                                                                #Also see SOGoCalendarJitsiBaseUrl in domain_526

    # DAV settings, now is domain
    "SOGoAddressBookDAVAccessEnabled": "SOGO_D_CARDAV_ENABLED",
    "SOGoCalendarDAVAccessEnabled":    "SOGO_D_CALDAV_ENABLED",

    # Language
    "SOGoSupportedLanguages": None, #TODO, To limit the languages available for users (SOGoLanguage). Useless and not inclusive.

    # Logging
    "WOLogFile": None, # The logfile path is fixed in SOGo 6

    #Login
    "SOGoMaximumFailedLoginCount":    "SOGO_D_LOGIN_CHECK_MAX_ATTEMPT", #Logic to block user an amount of time after too many fails attempt.
    "SOGoMaximumFailedLoginInterval": "SOGO_D_LOGIN_CHECK_TIME_SPAN",   #Enforced in SOGo 6 (sliding window in Redis), off when SOGO_D_LOGIN_CHECK_MAX_ATTEMPT = 0
    "SOGoFailedLoginBlockInterval":   "SOGO_D_LOGIN_CHECK_BLOCK_TIME",

    "SOGoForbidUnknownDomainsAuth": "SOGO_S_REJECT_UNKNOWN_DOMAIN", #If domains have been defined in sogo, forbid any logi nrequest without a correct domain
    "SOGoDomainAllowed":            "SOGO_S_KNOWN_DOMAIN", #If domains have not been defined, list them here to use SOGoForbidUnknownDomainsAuth

    #Multi-domain
    "SOGoEnableDomainBasedUID": None, #TODO Not needed anymore, force user to login with the full email.
    "SOGoLoginDomains": "SOGO_S_LOGIN_DOMAINS", #Domains the user can pick on the login page
    "SOGoDomainsVisibility": None, #TODO was used to tell which domain can wee which, is refactored in SOGo 6.

    #Mailing - Those parameters are also set byt the SMTP server, but it tells sogo how to act before actually requetsing the smtp server
    "SOGoMaximumMessageSubmissionCount":  "SOGO_D_MAIL_MAX_SUBMISSION", #Maximum mail an user san send during SOGO_D_MAIL_MAX_SUBMISSION_INTERVAL
    "SOGoMaximumRecipientCount":          "SOGO_D_MAIL_MAX_RECIPIENT", #Maximum recepient allowed by SOGo
    "SOGoMaximumSubmissionInterval":      "SOGO_D_MAIL_MAX_SUBMISSION_INTERVAL", #Interval for SOGO_D_MAIL_MAX_SUBMISSION
    "SOGoMessageSubmissionBlockInterval": "SOGO_D_MAIL_MAX_SUBMISSION_BLOCK_INTERVAL", #Number of seoncds when a user is forbid to send mail after SOGO_D_MAIL_MAX_SUBMISSION

    #Mailing - only sogo for this one
    "SOGoEnableMailCleaning": "SOGO_D_MAIL_PURGE_ALLOW", #Allow or not users to purge their folders (clean all before a date) BEware default value change

    #Alarms
    "SOGoEnableEMailAlarms": "SOGO_D_REMINDER_ALLOW_MAIL", #Allow the users of this domain to set mail reminder

    #CALDAV
    "SOGoDisableOrganizerEventCheck": "SOGO_U_DAV_FORCE_SYNC_FROM_CLIENT", #Same feature: skip the "event still in the organizer calendar" check on an attendee CalDAV PUT (else 412). System in SOGo 5, user in SOGo 6
                                                                           #(sequence id) overwrite it. #TODO check this behaviour

    #Binary
    "WOSendMail": "SOGO_S_SENDMAIL", #Path of the sendmail binary
    "SOGoZipPath": None, #It's python who does it itself.

    #Passwords
    "SOGoPasswordRecoveryEnabled": "SOGO_D_PWD_RECOVERY", #Allow user to set a method to recover passwords. Was a system  param, now domains
    "SOGoPasswordRecoveryDomains": "SOGO_D_PWD_RECOVERY", #D11: restricts SOGoPasswordRecoveryEnabled to the listed mail domains:
                                                          #listed domains true, others false; () -> off everywhere

    "SOGoJWTSecret": None, #Token used to encrypt/decrypt word used in secondary email passsword recovery. No need to migrate this secret

    # Process/Memory settings, now handle by gunicorn/docker/kubernetes
    "SxVMemLimit":    None, # Managed by kubernetes or container
    "WOPidFile":      None, # Non-revelant for SOGo 6, managed by gunicorn/flask
    "WOWorkersCount": None, # Non-revelant for SOGo 6, manages by Gunicorn setting 'workers'

    #Secret
    "SOGoSecretType": None, #In SOGo, secret to encrypt/decrypt sensitive data, this param was telling if the secret is in sogo.conf or an ENV.
                            #In SOGo6 secre will mandatory be ENV
    "SOGoSecretValue": None, #Was optionnal in SOGo5, Not migrated but will be used to decrypt old data values to rencrypt them again with new SOGo 6 secret

    # Webserver settings, now handle by flask/gunicorn
    "SOGoMaximumMessageSizeLimit": None, # see WOMaxUploadSize
    "WOListenQueueSize":           None, # Value shouldn't be migrated because new techno. Gunicorn setting 'backlog'
    "WOMaxUploadSize":             None, # See MAX_CONTENT_LENGTH, MAX_FORM_MEMORY_SIZE, MAX_FORM_PARTS
                                         # for flask https://flask.palletsprojects.com/en/stable/config/
                                         # and for gunicorn https://docs.gunicorn.org/en/stable/settings.html#security
    "WOPort":                      None, # Do not migrate. For flask options --port. For Gunicorn, see setting 'bind'
    "WOWatchDogRequestTimeout":    None, # Do not migrate. Set by gunicorn settings 'timeout'

    "SOGoMaximumRequestCount" :   "SOGO_D_API_MAX_REQUEST",           #Limit request from the same user (user indeed, not the ip) during SOGoMaximumRequestInterval seconds
    "SOGoMaximumRequestInterval": "SOGO_D_API_MAX_REQUEST_INTERVAL",  #Then block user for SOGO_D_API_MAX_REQUEST_BLOCK_INTERVAL seconds
    "SOGoRequestBlockInterval":   "SOGO_D_API_MAX_REQUEST_BLOCK_INTERVAL",

    "SOGoXSRFValidationEnabled": None, # XSRF protection should be enable by default but there's probkem with flask-wtf as we only are a api server
                                       #see https://stackoverflow.com/questions/76495115/flask-wtf-generate-token-manually-in-routes

    "SOGoURLEncryptionEnabled":    None, #feat added to hide the mail in the url of sgo webmail. We wo'nt do that in SOGo 6 so useless.
    "SOGoURLEncryptionPassphrase": None, #Was used for above feat, not needed anymore

    #Web configuration #TODO see with front
    "SOGoPageTitle": None, #TODO change the html head <title> -> move to Front config?
    "SOGoHelpURL": "", #Add a button that redirect to a help webpage
    "SOGoFaviconRelativeURL": None, #Defined the favicon path. Why bother...


}

domain_526 = {

    # Admin
    "SOGoSuperUsernames":         None, #TODO, there is rework of admin users and what they can do.
    "SOGoPasswordChangeEnabled": "SOGO_D_PWD_CHANGE_ENABLED", #Allow users to change the password (for ldap it means the ldap admin account is allow to do that too)
    "SOGoUIAdditionalJSFiles": None, #TODO SOGo 5 allow admin to add js file. Mainly to change the theme.jsbut I know others people have use of that...
    "SOGoUIxAdditionalPreferences": None, #Not used in SOGo 5

    # Mail settings
    "SOGoSubscriptionFolderFormat": None, #Allowed to format the name of the susbcribed mail folders. Not necessary because: too much customization.
    "SOGoMailJunkSettings": "SOGO_D_MAIL_JUNK_SETTINGS", #TODO see with alinto the best way to do this.
                                                        #SOGoMailJunkSettings = {
                                                        # 	vendor = "generic";
                                                        # 	junkEmailAddress = "spam@foo.com";
                                                        # 	notJunkEmailAddress = "ham@foo.com";
                                                        # 	limit = 10;
                                                        # };
    "SOGoMailKeepDraftsAfterSend": None, #TODO to keep?

    # Calendar Settings
    "SOGoAppointmentSendEMailNotifications": None, #Not migrated: SOGo 6 always sends invitation emails (section E). Explicit NO -> WARNING
                                                   #It should be a choice when the user modify the event.
                                                   #I see a case where sogo is only used for calendar sharing and does not have a smtp server...
    "SOGoCalendarDefaultRoles":          None, #Determines the 'default' acl of a user when opening the share view. Useless
    "SOGoCalendarJitsiBaseUrl":          "SOGO_D_JITSI_BASE_URL", #See SOGoCalendarEnableJitsiLink in system_526
    "SOGoCalendarJitsiRoomPrefix":       "SOGO_D_JITSI_BASE_URL", #A prefix ending in / is appended to SOGoCalendarJitsiBaseUrl, anything else: INFO, not migrated
    "SOGoHideSystemEMail":               None, #Hide the true value for calendar-user-address-set DAV param. No need and no info on that on internet. 
    "SOGoiPhoneForceAllDayTransparency": None, #Made in 2010 to force allDay event coming from iphone to be transparent for freebusy, irrelevant today.
    "SOGoNotifyOnPersonalModifications": None, #Useless as user can ovveride it in calendar property
    "SOGoNotifyOnExternalModifications": None, #Useless as user can ovveride it in calendar property
    "SOGoFreeBusyDefaultInterval": None, #TODO was telling the span of freebusy evaluated for events (default to (-7,+7 days)).
                                         #Depends on how the front can manage the calendar view but we can make one week + boutton to go to the next or previous week.
                                         #So a fixed lenghts of 7 days.
    "SOGoDAVCalendarStartTimeLimit": "SOGO_D_CALDAV_START_TIME", #Limit the numbers of days that caldav sync in the past. Default to 0, no limit.
                                                                 #Example: 180 means caldav only returns events that are less than 180 days old.

    # Contact setting
    "SOGoContactsDefaultRoles": None, #Determines the 'default' acl of a user when opening the share view. Useless

    # Folder settings
    "SOGoACLsSendEMailNotifications":    None, #TODO It should be mandatory to tell user when they now have rights on another folder.
    "SOGoDisableExport":                 "SOGO_D_FOLDER_DISABLE_EXPORT", #Disable sharing of folders (remove the uppercase for value)
    "SOGoDisableSharing":                "SOGO_D_FOLDER_DISABLE_SHARING", #Disable sharing of folders (remove the uppercase for value)
    "SOGoDisableSharingAnyAuthUser":     "SOGO_D_FOLDER_DISABLE_SHARING_ANY_AUTH", #Disable sharing for any authenticated user (remove the uppercase for value)
    "SOGoEnablePublicAccess":            "SOGO_D_CALDAV_PUBLIC_ACCESS_ENABLE", #Enable public access to DAV links. Also sets SOGO_D_CARDAV_PUBLIC_ACCESS_ENABLE (D9)

    "SOGoFoldersSendEMailNotifications": "SOGO_U_CALENDAR_CREATION_NOTIF", #Also sets SOGO_U_ADDRESSBOOK_CREATION_NOTIF; was domain, now user; absent: both false (SOGo 5 default NO) (D8)
    "SOGoSearchMinimumWordLength":       "SOGO_D_AUTOCOMPLETION_MIN_LEN", #Minimum length of chars before searching for autocompletion #TODO value in sogo 6 is +1 (2 in sogo 5 means 3 in sogo 6)

    #Imap Identities
    "SOGoCreateIdentitiesDisabled": "SOGO_D_IDENTITIES_ENABLED", #Allow user to create identities (from, reply-to, name, signature)
                                                                 #Behavior change in SOGo 6 as it is disabled by default #TODO
    "SOGoMailCustomFromEnabled": "SOGO_D_IDENTITIES_CUSTOM_FROM_ENABLED", #ALlow user to change their mail in their identities 


    # Mail Editor
    "SOGoForceRawHtmlSignature": None, #SHould be set to YES in our case (value by default in SOGo5) -> https://bugs.sogo.nu/view.php?id=5920
                                       #Needs work on CKeditor in SOGo6 to fully undesrtand it.

    # Mailing
    "SOGoMailDomain":          None, #Not even use in SOGo 5...  
    "SOGoMailDisableXForward": None, #SOGo 5 automatically added an header X-Forward with the nginx custom sogo
                                     #x-webobjects-remote-host ip, not necessary? #TODO ask exploit
    "SOGoForceExternalLoginWithEmail": None, #SOGo 6 default is already the mail. Absent/NO (SOGo 5 default: uid) -> sources without IMAPLoginFieldName get US_MAIL_SERVER/FILTERING/OUTGOING_LOGIN = their UID field (D17)
                                             #Clearly put in config what to use for imap/smtp uid? cn? mail?
                                             #Keep in mind this is also a smtp/imap config.
    "SOGoSoftQuotaRatio": "SOGO_D_SOFT_EMAIL_QUOTA", #Lie to your users by telling them there are less quota that avaiable.
                                                     #To avoid them to overflow the quota so you could act before.
                                                     #Value in ]0;1], percentage to the true quota
    "SOGoMailUseOutlookStyleReplies": None, #Not used by SOGo 5
    "SOGoMailListViewColumnsOrder": None, #Not used by SOGo 5
    "SOGoMailCertificateEnabled": None, #Allow or not to add s/mime certificat for itself. #TODO Why on earth we will forbid user to do that?


    # Password
    "SOGoPasswordRecoveryFrom": "SOGO_D_SMTP_MASTER_FROM", #Nothing to do with imap, mail used as from for sending email recovery's password.
                                                           #Diff with SOGoSMTPMasterUserUsername is this is not a user email.
                                                           #default is noreply@<domain> or the string "domain" if not defined
                                                           #btw this doesn't work if smtp forces auth because sogo won't

    #User source
    "SOGoUserSources": None, #this is direclty the block USER_SOURCE

    #Outoing Server
    "SOGoMailingMechanism": "SOGO_D_MAIL_OUTGOING_TYPE",          #type ot the mechanism to send mail: sendmail or smtp
    "SOGoSMTPServer": "SOGO_D_SMTP_SERVER",                   #hostname/url of the smtp server can be from smtp://domain:port to the domain only
                                                              #To simplify thing, we add others params as SOGO_D_SMTP_PORT and SOGO_D_SMTP_ENCRYPTION
    "SOGoSMTPAuthenticationType": "SOGO_D_SMTP_AUTH_MECH",    #auth mechanism of the smtp server null (no auth), plain or xoauth2
    "SOGoSMTPMasterUserEnabled":"SOGO_D_SMTP_MASTER_ENABLED", #For system message (notificaitons, invit...) use a master account instead of the user.
    "SOGoSMTPMasterUserUsername":"SOGO_D_SMTP_MASTER_LOGIN",   #Master mail
    "SOGoSMTPMasterUserPassword":"SOGO_D_SMTP_MASTER_PWD",    #Master password

    #Ingoing Server
    "NGImap4AuthMechanism": "SOGO_D_IMAP_AUTH_MECH", #auth mechanism for imap
    "SOGoIMAPCASServiceName" : None, #Not sure how useful it is. SOGo 5 guide says it has to do with pam_cas.
    "SOGoIMAPServer": "SOGO_D_IMAP_SERVER", #IMAP hostname will be simpligy with others param SOGO_D_IMAP_PORT and SOGO_D_IMAP_ENCRYPTION
    "SOGoSieveServer": "SOGO_D_SIEVE_SERVER", #Same but for sieve (#TODO can a sieve server be different than the imap one?)
    "SOGoSieveFolderEncoding": "SOGO_D_SIEVE_FOLDER_ENCODING", #apparently, imap and sieve use UTF7 to encode their folder name.
                                                               #This param allow admin to tells that the sieve server use utf8 instead
    "SOGoIMAPAclStyle": None, #There some change between rfc2086 and rfc4314 for acl https://datatracker.ietf.org/doc/html/rfc4314#appendix-A
                                               #TODO still relevant? The new rfc is from 2005 so dovecot/cyrus must be updated since.
    "SOGoIMAPAclConformsToIMAPExt": None, #Even not used by SOGo 5 anymore, read the capabilities and check for any starting with acl2
                                         #TODO not sure what this is, almost no sign of that -> https://www.rfc-editor.org/rfc/rfc4314.html#appendix-C
                                         #not listed too, https://www.iana.org/assignments/imap-capabilities/imap-capabilities.xhtml
                                         #the only thing that does https://github.com/Alinto/sogo/blob/b69ef6d7a58da32954fed6636aed18524137b017/SoObjects/Mailer/SOGoMailFolder.m#L1510
    
    "SOGoMailSpoolPath": None,            #Path where temp files are stored for draft messages beofre being sent to the imap server.
    "NGMimeBuildMimeTempDirectory": None, #Same but for mime message. SOGo6's mean to store temp message should be way different.
                                          #It seems to be use to avoid storing all the data in the running code as it can be heavy
                                          #So, stored in a file, and when needing to be sent, read the file. #TODO not bad, an email can be heavy.
    "NGImap4DisableIMAP4Pooling": None, #SO much useless work to save a connection request...
                                                                #Change default value in SOGO 6, NO meaning no pool instead of YES = disable pool
                                                                #TODO ask exploit about that. I was so confused when JMAP dev tell me imap needs
                                                                #lasting connection, happends that sogo cuts it after 5 min by default.
                                                                #After  minutes, sogo does a simple logout command to the imap server
    "NGImap4ConnectionGroupIdPrefix": "SOGO_D_IMAP_GROUP_PREFIX", #Prefix of group names in IMAP ACLs (Dovecot $, Cyrus group:)
    "NGImap4ConnectionTimeout": "SOGO_D_IMAP_TIMEOUT", #Seconds to wait for the IMAP server
    "NGSmtpConnectionTimeout":  "SOGO_D_SMTP_TIMEOUT", #Seconds to wait for the SMTP server

    #Webmail config
    "SOGoExternalAvatarsEnabled": "SOGO_D_ALLOW_EXT_AVATAR", #Allow user to load external avatar like gravatar
    "SOGoRefreshViewIntervals": None, #Auto refresh in sogo 6
 
    #Sieve
    "SOGoSieveScriptsEnabled": "SOGO_D_MAIL_FILTERING_ENABLED", #Allow user to set sieve filters
    "SOGoSieveScriptHeaderTemplateFile": "SOGO_D_SIEVE_HEADER", #Set a siever filter that will at the head of each user, was a path to a sieve file now is directly a ddb ready value
    "SOGoSieveScriptFooterTemplateFile": "SOGO_D_SIEVE_FOOTER", #Set a siever filter that will at the foot of each user, was a path to a sieve file now is directly a ddb ready value
    "SOGoVacationEnabled": "SOGO_D_VACATION_ENABLED", #Allow user to set a sieve autoreply. (default value change)
    "SOGoVacationPeriodEnabled": None, #Was used in case the sieve server hadn't the capability "date". They all have it by now.
    "SOGoVacationDefaultSubject": "SOGO_D_VACATION_TEMPLATE_SUBJECT", #Subject used when the user sets none. SOGo 6 proposes it to the user
                                                                     #while their own subject is empty (%{username} still replaced)
    "SOGoVacationHeaderTemplateFile": "SOGO_D_VACATION_TEMPLATE_TEXT", #C10: header + footer files merged into one template proposed to users,
    "SOGoVacationFooterTemplateFile": "SOGO_D_VACATION_TEMPLATE_TEXT", #no longer added at send time
    "SOGoVacationAllowZeroDays": "SOGO_D_VACATION_ALLOW_RESPONSE_ALWAYS", #Allow user to set 0 for vacation response delay, meaning the vacation will be send to every message without delay.
                                    #It was a community PR but the rfc does not agree -> https://datatracker.ietf.org/doc/html/rfc5230.html#section-4.1, dovecot seems to allow that
                                    #https://doc.dovecot.org/2.3/settings/pigeonhole-ext/vacation/#pigeonhole_setting-sieve_vacation_min_period
    "SOGoForwardEnabled": "SOGO_D_FORWARD_ENABLED", #ALlow user to set a forward rule (default value change)
    "SOGoForwardConstraints": "SOGO_D_FORWARD_SCOPE", #Which addresses a forward rule can target
                                                      #Written to SOGO_D_FORWARD_* and SOGO_D_NOTIFY_* (SOGo 5 applied it to both), review F:
                                                      #0 "No constraints" -> all
                                                      #1 "Only internal domains" -> domain (stricter: SOGo 5 only compared mail domains)
                                                      #2 "Only the listed external domains" -> domain + whitelist, WARNING (SOGo 6 also allows the domain users)
                                                      #3 "Internal domains + SOGoForwardConstraintsDomains" -> domain + whitelist
    "SOGoForwardConstraintsDomains": "SOGO_D_FORWARD_WHITELIST", #Domains of constraints 2 and 3; also SOGO_D_NOTIFY_WHITELIST
    "SOGoNotificationEnabled": "SOGO_D_NOTIFY_ENABLED", #Allow user to set notify sieve rule (default value change)
}

#See UserSource in DomainSettings.py
#As it was often written "ldap fields or SQL columns", a shorcut was made "sqldap field"
user_source_256 = {
    "type": "US_TYPE", #'sql" or 'ldap'
    "id":   "US_UID", #name used by sogo to identifies this user source among the others, must be unique

    #Common
    "MailFieldNames": "US_MAIL", #Array of sqldap field that tell the user's mail. Default to ('mail'). Could be ('mail", 'alias')
    "SearchFieldNames": "US_SEARCH_FIELD", #Array of sqldap field that will be query when doing an autocompletion/search of user.
    "IMAPHostFieldName": "US_IMAP_HOST_FIELDNAME", #sqldap field with the IMAP server's hostname for the user
                                #Too much config available. A User Source is in a domain where an IMAP server ca be config +
                                #SOGo6 is agnostic about the mail server (Imap, Jmap?) + do an imap proxy for that.
                                ###ALAS, somes uses it...........
                                #OK WE KEEP THAT IN SOGO 6 !!!!!!!!
    "IMAPLoginFieldName": "US_MAIL_SERVER_LOGIN", #sqldap field where to fetch the imap login for a user (default to UIDFieldName for ldap or c_uid for sql)
    "SieveHostFieldName": "US_SIEVE_HOST_FIELDNAME", #sqldap field with the Sieve server (host or sieve:// URL) of the user, overrides SOGO_D_SIEVE_*

    "userPasswordAlgorithm": "US_PWD_ALGO", #Encryption algorithm for users' password, same names as SOGo 5 (case-insensitive)
    "keyPath":               "US_SIM_KEY_TYPE", #US_SIM_KEY_TYPE = "path" + US_SIM_KEY_VALUE = <path>. Symmetric key when the algo needs one (sym-aes-128-cbc)
    "canAuthenticate":       "US_CAN_AUTH", #This user source is used for authentication (ohterwise used for Address Book and autocompletion)
    "isAddressBook":         "US_IS_ADDRESSBOOK", #True if this user source is an address book and will be shown in shared address book.
    "displayName":           "US_DISPLAY_NAME", #human name of this US
    "listRequiresDot":       "US_AUTO_SEARCH", #If set to yes, listing this address book will be automatic. If no, the user willl need to type some chars
                                               #or a dot to see all. Careful the bool value is the opposite
    "globalAddressBookFirstEntriesCount": None, #Number of max users return when listRequiresDot is False. No need to migrate, is the server the decide
                                                #how much to return with pagination?
    "disableSubgroups": None, #It was add for a problem with SOGo5 that was looping when looking at a user with the same name as a group.
                              #No need to migrate it as the problem won't be migrated ;)
    "ModulesConstraints": "US_MODULE_ACCESS", #Limit access to Mail, Calendar, Contact to users depending on a field
                                              #Exemple: only user with c_test = mailer can access Mail. ActiveSync entry dropped
        
    "mapping": "US_MAPPING", #TODO map sqldap field to vcard field https://www.sogo.nu/files/docs/SOGoInstallationGuide.html#_ldap_attributes_mapping

    #Common resource
    "KindFieldName":      "US_FIELD_KIND", #sqldap field to see the kind of 'user', if the value is among "group", "location" or "thing"
                                      #this is a resource and not a user. For ldap, SOGo also detect a resource if it has objectClass: CalendarResource
                                      #TODO warning, there is an extra parameters to set for this one US_HAS_RESOURCE
    "MultipleBookingsFieldName": "US_RESOURCE_MULTIBOOKING", #sqldap field to set how much a resource can be silmutaneously booked.
                                                             #0 -> no limit
                                                             #-1 -> no limit but the resource will be busy the first time it is booked
                                                             #5 -> can be booked up to 5 times.



    #Ldap #TODO
    #CN = Common Name
    #OU = Organizational Unit
    #DC = Domain Component
    "hostname":   "US_LDAP_HOSTNAME", #ldap hostname, drop the ldap url support defined in https://datatracker.ietf.org/doc/html/rfc4516
    "port":       None, #already deprecated in SOGo 5, use in hostname instead
    "encryption": None,  #already deprecated in SOGo 5, use in hostname with ldaps instead of ldap
    "passwordPolicy": "US_LDAP_PWD_POLICY", #doesn't define the password policy but tell SOGO that the ldap server has the extension password policy
                                         #https://www.ietf.org/archive/id/draft-behera-ldap-password-policy-11.html
                                         #https://www.rfc-editor.org/rfc/rfc3062.html
    "updateSambaNTLMPasswords": "US_LDAP_PWD_UPDATE_SAMBA", #For samba extension (https://www.samba.org/) update the correct field for the password

    "CNFieldName": "US_FIELD_CN", #Value being the common name default to 'cn'
    "IDFieldName": "US_LDAP_ID", #Uded to make the baseDN request: meaning query where 'IDFieldName' = login + baseDN setting
                              #Login in SOGo5 can be a login completely different of the mail. default to cn
                              #TODO not sure about the diff between IDFieldName and UIDFieldName
    "UIDFieldName": "US_FIELD_UID", #Unique ID of a user.
    "baseDN":       "US_LDAP_BASE_DN", # The base DN use to fetch the users. We can add %d that will be replace by the current user mail domain.
    "filter":       "US_FILTER", #Additionnal filter for the ldap query. Careful, SOGo5 has a peculiar syntax for the value.
    "scope":        "US_LDAP_SCOPE", #Scope for the ldap query

    "bindDN":             "US_LDAP_BIND_DN", #The bind DN used to authnetify against the ldap server
    "bindPassword":       "US_LDAP_BIND_DN_PWD", #The password for the bindDN
    "bindAsCurrentUser":  "US_LDAP_BIND_AS_USER", #After the fist auth, use the user's DN for the bind DN
    "bindFields":         "US_LDAP_BIND_FIELD", #Additionnal field to use when doing a bind
    "lookupFields":       "US_LDAP_ATTR_FIELD", #Fields return for ldap query, default to '*'. IS used to return operationl field like 'memberOf'
    "GroupObjectClasses": "US_LDAP_GROUP_CLASS", #Value for 'objectclass' that tell this is a group of user

    "SOGoLDAPQueryTimeout": "US_LDAP_QUERY_TIMEOUT", #a paramater for ldap library's query method
    "SOGoLDAPGroupExpansionEnabled": None, #Parameter to expand ldap group. To None because why we want t odisable that?

    "modifiers": None, #DO NOT MIGRATE List of user allowed to modify user from the usersource in the webmail
                      #I think it's best that they have their own tools to modify the user source (+ it's broken on sogo 5)
    "objectClasses": None, #List of value for field 'objectClass' added when modifiers is set and the user modify the source.

    "abOU": None, #DO NOT MIGRATE User can have their addressbook in the ldap server instead of the database.

    #Was ldap but moved to be common to both sql and ldap
    "SOGoLDAPContactInfoAttribute": "US_EXTRA_CONTACT_INFO", #sqldap field with a string to show when doing autocompletion (it's cn <extra> mail)
    "SOGoLDAPQueryLimit": None, #Now limited by pagination

    #SQL
    "viewURL": None, #TODO split into US_DB_TYPE, _USER, _PASS, _HOST, _PORT, _NAME, _TABLE. database url for the user sources
    "userPasswordPolicy": "US_DB_PWD_POLICY", #PAssword polic yused by sogo when changing password or checkin the weakness at login.
    "prependPasswordScheme": "US_DB_PREPEND_PWD_SCHEME", #the password stored in teh database will have the scheme before the encrypte value like {scheme}encryptedPass

    "authenticationFilter": "US_FILTER", #TODO new syntax. Additionnal where clause when querying the users

    "LoginFieldNames": "US_FIELD_UID", #D-ID-4 (LOGIN_IDENTITY): c_uid if absent or listed, else the first column; identity rename + WARNING

    "DomainFieldName": "US_UNIT_FIELD", #sqldap field where to find the user unit.

}

users_default_526 = {

    #Common
    "SOGoLanguage": "SOGO_U_LANGUAGE", #USer language
    "SOGoTimeZone": "SOGO_U_TIMEZONE", #Timezone for the user
    "SOGoTimeFormat": None, #C12: not migrated, SOGo 6 offers a short fixed list (SOGO_U_TIME_FORMAT), unrelated to strftime; users pick again
    "SOGoLongDateFormat": None, #idem (SOGO_U_LONG_DATE)
    "SOGoShortDateFormat": None, #idem (SOGO_U_SHORT_DATE)
    "SOGoDayStartTime": "SOGO_U_WORKDAY_START_TIME", #Tell at which hour the workday start, use by other functionalities
    "SOGoDayEndTime": "SOGO_U_WORKDAY_END_TIME",     #Same but for the end
    "SOGoBusyOffHours": "SOGO_U_BUSY_OFF_HOURS", #Automaticaly be busy outside of working hour defined by SOGoDayStartTime and SOGoDayEndTime

    #Passwords
    #C22 / D15: per-user data, not migrated from sogo.conf (WARNING if present), handled by the user-data migration
    "SOGoPasswordRecoveryMode": None, #User-data migration: SecretQuestion -> secretQuestion, SecondaryEmail -> secondaryEmail (SOGO_U_PWD_RECOVERY)
    "SOGoPasswordRecoveryQuestion":       None, #User-data migration: SOGO_U_PWD_QUESTION
    "SOGoPasswordRecoveryQuestionAnswer": None, #User-data migration: SOGO_U_PWD_QUESTION_ANSWER
    "SOGoPasswordRecoverySecondaryEmail": None, #User-data migration: SOGO_U_PWD_SECOND_MAIL

    #Mail Folders' name, user can change which folder is what from the webmail
    #TODO it does not change any imap property, it only change the name folder when you're doing action from webui like trash or junk
    #Inbox is not affected
    "SOGoDraftsFolderName": "SOGO_D_MAIL_DRAFT", #Admin default in sogo.conf -> domain key (D16); SOGO_U_DRAFT_FOLDER_NAME is the user choice (user data)
    "SOGoSentFolderName":   "SOGO_D_MAIL_SENT", #idem (D16)
    "SOGoTrashFolderName":  "SOGO_D_MAIL_TRASH", #idem (D16)
    "SOGoJunkFolderName":   "SOGO_D_MAIL_JUNK", #idem (D16)
    "SOGoTemplatesFolderName": "SOGO_D_MAIL_TEMPLATE", #idem (D16)

    #Accounts and mail
    "SOGoMailShowSubscribedFoldersOnly": "SOGO_U_ALLOW_MAILFOLDER_SUBSCRIBE", #Same feature: show only the subscribed mail folders (UI "Show subscribed mailboxes only")
    "SOGoMailSynchronizeOnlyDefaultFolders": None, #Skip junk folder for EAS (#TODO useful?)
    "SOGoMailFetchAllUnseenCountFolders": "SOGO_U_SHOW_ALL_UNSEEN_COUNT", #Show all unseen counts, not only the selected folders
    "SOGoMailAuxiliaryUserAccountsEnabled": "SOGO_D_ALLOW_EXT_MAIL_ACCOUNT", #Allow user to add external account to their webmail
    "SOGoMailMessageForwarding": "SOGO_U_MAIL_FORWARDING_FORMAT", #Tell if the forwaded mail is in the body or in a attachment
    "SOGoMailDisplayFullEmail": None, #Instead of just showing the name of the sender, also display the full mail address
                                      #TODO Remove from SOGo 6 because it's on a tooltip instead.
    "SOGoMailDisplayRemoteInlineImages": None, #too dangerous. Display remote inline image (do not need to click on "show external image")
    "SOGoMailHideInlineAttachments": "SOGO_U_HIDE_INLINE_ATTACHMENT", #Do not show inline image as attachment in the webmail (useful with small pics for social networks)
    "SOGoMailCustomFullName": None, #Was not used in SOGo5 anymore, only in previous version.
    "SOGoMailCustomEmail": None, #Idem
    "SOGoMailReplyTo": None, #Idem
    "SOGoMailReplyPlacement": "SOGO_U_REPLY_POSITION", #When replying to a mail, where to put the original message: above or below the user answer?
    "SOGoMailSignaturePlacement": "SOGO_U_SIGNATURE_POSITION", #When replying, forwarding a mail where to put the signature. Below the quoted message or above it
    "SOGoMailUseSignatureOnNew":     "SOGO_U_USE_SIGNATURE", #The three booleans become one list: YES adds 'new'
    "SOGoMailUseSignatureOnReply":   "SOGO_U_USE_SIGNATURE", #idem, 'reply'
    "SOGoMailUseSignatureOnForward": "SOGO_U_USE_SIGNATURE", #idem, 'forward'
    "SOGoMailComposeMessageType": "SOGO_U_COMPOSE_MAIL_TYPE_DEFAULT", #TODO Should be a switch on the mail editor instead of a settings BUT is the default value
    "SOGoMailComposeWindow": "SOGO_U_COMPOSE_MAIL_WINDOW", #When writting a new mail, is in an inline html or a pop up?
    "SOGoMailComposeFontSize": None, #TODO osef, Default font size apply to an html mail sent (you don't see the size when writting, only the receiver will see it)
    "SOGoMailSortByThreads": "SOGO_U_SORT_BY_THREAD", #Sort or no by threads
    "SOGoMailDisplayAttachmentAbove": "SOGO_U_ATTACHMENT_POSITION", #TODO from bool to string above/below
    "SOGoMailAutoMarkAsReadDelay": "SOGO_U_MARK_READ_DELAY", #Time in second before a mail is marked as read (0 means immediately)
    "SOGoMailAutoSave": None, #sogo 6 auto save directly no need to set it
    "SOGoMailReceiptAllow": None, #D7: about answering receipt requests (SOGO_U_MAIL_ALLOW_RECEIPT is the other direction).
                                  #User preference: user-data migration, not sogo.conf
    "SOGoMailReceiptNonRecipientAction": None,
    "SOGoMailReceiptOutsideDomainAction": None,
    "SOGoMailReceiptAnyAction": None,
    "SOGoMailLabelsColors": "SOGO_U_MAIL_CATEGORIES", #categorie and color of mail #TODO format of color are not the same maybe


    # Accounts and identitites #TODO move to identities and accounts
    "AuxiliaryMailAccounts": None, 
    "SOGoMailIdentities": None,
    "SOGoMailCertificate": None,
    "SOGoMailCertificateAlwaysSign": None, #idem
    "SOGoMailCertificateAlwaysEncrypt": None, #idem
    "SOGoMailForceDefaultIdentity": None, #idem
    # When encrypting, you use their public key to write a message and they use their private key to read it.
    # The idea is that the message can't be possibly read by anyone other than them.
    # When signing, you use your private key to generate the signature of the message, and they use your public key to check if the signature is really yours
    # The idea is that the message can't have been possibly generated by anyone other than you.

    #Web page
    "SOGoLoginModule": "SOGO_U_FIRST_MODULE", #Tell what module (mail, calendar, contacts, last one used) to show first after connection
                                              #TODO name changed (full lowercase)
    "SOGoGravatarEnabled": "SOGO_U_EXT_AVATAR_ENABLED", #Allow to load gravatar pic if SOGO_D_ALLOW_EXT_AVATAR is enabled
    "SOGoAlternateAvatar": None, #TODO If gravatar nof found, use this pic instead among "none", "identicon", "monsterid", "wavatar", "retro"
    "SOGoRefreshViewCheck": "SOGO_U_REFRESH_MAIL_VIEW", #Tell if the mail view lust be refresh manually or for some interval.
    "SOGoDesktopNotifications": "SOGO_U_BROWSER_NOTIF", #Enable browser to make notification
    "SOGoAnimationMode": None, #Irrevelant for SOGo 6

    #MFA
    "SOGoTOTPEnabled": None, #User will have to make a new totp config

    #Calendar view
    "SOGoDefaultCalendar": None, #Not migrated: SOGo 5 mode (selected/personal/first) vs SOGo 6 calendar id; users pick it again
    "SOGoFirstDayOfWeek": "SOGO_U_CALENDAR_VIEW_FIRST_DAY", #First day of the week for calendar week and months views
    "SOGoFirstWeekOfYear": "SOGO_U_CALENDAR_FIRST_WEEK_CONTAINS_DATE", #How week numbers are counted: January1 -> 1, First4DayWeek -> 4, FirstFullWeek -> 7
    "SOGoCalendarWeekdays": "SOGO_U_CALENDAR_DAYS_SHOWED", #Days to show in calendar view
    "SOGoCalendarShouldDisplayWeekend": None, #Deprecated in SOGO 5 already
    "SOGoCalendarCategories": "SOGO_U_CALENDAR_CATEGORIES", #Name of the calendar categories, in an array 
    "SOGoCalendarCategoriesColors": "SOGO_U_CALENDAR_CATEGORIES", #Dict name -> color, merged with SOGoCalendarCategories into one list of
                                                                  #(name, color, is_default). is_default: built-in category, name is a translation key
    "SOGoCalendarEventsDefaultClassification": "SOGO_U_EVENT_DEFAULT_CLASS", #Which event class is set when creating new event (public, confidential, private)
    "SOGoCalendarTasksDefaultClassification":  "SOGO_U_TASK_DEFAULT_CLASS", #Which task class is set when creating new task (public, confidential, private)
    "SOGoCalendarDefaultReminder": "SOGO_U_EVENT_DEFAULT_REMINDER", #Default reminder used for new events she enabling it
    "PreventInvitations": "SOGO_U_NO_INVITATION", #Prevent user to be invited (by others internal user)
    "PreventInvitationsWhitelist": "SOGO_U_NO_INVITATION_WHITELIST", #Whitelist for prevention
    "InvitationNotificationsOnCalDavDisabled": "SOGO_U_DO_NOT_SEND_INVIT_FROM_DAV", #Prevent sogo to send a notificaiton after a cardav new event
                                                                                    #Useful if the caldav client is already sending one

    #Contacts
    "SOGoMailAddOutgoingAddresses": "SOGO_U_COLLECT_UNKNWON_ADDRESSES", #Boolean, set to yes ot add unknwon address (= not in any addressbook folders, including the global one)
                                                                       #Add it to the next address book
    "SOGoSelectedAddressBook": None, #D5: id of an existing address book (collected / personal), user preference: user-data migration
    "SOGoContactsCategories": "SOGO_U_CONTACT_CATEGORIES", #List of contacts category #TODO format change in SOGo 6


    #Sieve
    "SOGoSieveFilters": None, #C25: not migrated, WARNING with the filter names (SOGo 6 has no admin default filters; use Dovecot
                              #sieve_before/after or recreate per user). User filters come with the user-data migration
    "Vacation": None, #TODO move to new location
    "Forward": None, #idem
    "Notification": None, #idem
}


# EXample d'un settings
# {
#    "Mail":{
#       "ExpandedFolders":[
#          "/0",
#          "/0/folderINBOX",
#          "/1"
#       ],
#       "SortingState":[
#          "date",
#          "0"
#       ],
#       "DelegateTo":[
#       ]
#    },
#    "passwordRecoveryToken":"eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJ1c2VybmFtZSI6InFoaXZlcnRAc25hcHNob3QuYWxpbnRvLm9yZyIsImRvbWFpbiI6bnVsbCwidWlkIjoicWhpdmVydEBzbmFwc2hvdC5hbGludG8ub3JnIiwiZXhwIjoiMTcwNDg5Mjk0NSJ9.1gxXo59J-mAeO2L-OkYI91k-3iz4O2sNoV_ldXtpqGA",
#    "Contact":{
#       "SortingState":[
#          "c_cn",
#          "1"
#       ]
#    },
#    "Calendar":{
#       "SelectedList":"eventsListView",
#       "FoldersOrder":[
#          "qhivert2_A_snapshot_D_alinto_D_org_personal",
#          "personal"
#       ],
#       "FolderShowAlarms":{
#          "qhivert2@snapshot.alinto.org:Calendar/personal":0
#       },
#       "PreventInvitationsWhitelist":{
#       },
#       "SubscribedFolders":[
#          "qhivert2@snapshot.alinto.org:Calendar/personal"
#       ],
#       "TasksSortingState":[
#          "status",
#          "1"
#       ],
#       "TasksFilterState":"view_incomplete",
#       "EventsFilterState":"view_next7",
#       "InactiveFolders":[
#       ],
#       "FolderDisplayNames":{
#          "qhivert2@snapshot.alinto.org:Calendar/personal":"Personal Calendar (quentin22222 <qhivert2@snapshot.alinto.org>)"
#       },
#       "EventsSortingState":[
#          "start",
#          "1"
#       ],
#       "View":"weekview"
#    },
#    "General":{
#       "PrivateSalt":"432115c7abc00e165dd6b2ecfeabc06d329fdfed"
#    },
#    "ShowCompletedTasks":"0"
# }
