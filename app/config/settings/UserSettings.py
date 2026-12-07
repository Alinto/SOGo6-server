# -*- coding: utf-8 -*-

"""
Defines all users parameters
"""
from copy import deepcopy
from typing import Type
from marshmallow import fields, validate
from app.config.settings.SogoSchema import SogoSchema
from app.utils.config.generateObjFromSchema import SettingsObj
from app.utils import constants as cs

import zoneinfo

from marshmallow import Schema, fields, validate, validates_schema, ValidationError

TIMEZONES = zoneinfo.available_timezones()

# Built-in calendar categories (SOGo 5 defaults). The name is a UI translation key (labels.<name>),
# uppercase with the CAL_ prefix so it cannot be mistaken for a user category or another translation key.
DEFAULT_CALENDAR_CATEGORIES: list[dict] = [
    {"name": name, "color": color, "is_default": True} for name, color in (
        ("CAL_CUSTOMER", "#f8d800"), ("CAL_CALLS", "#0396ff"), ("CAL_FAVORITES", "#ea5455"), ("CAL_MEETING", "#7367f0"),
        ("CAL_IDEAS", "#32ccbc"), ("CAL_MISCELLANEOUS", "#f6416c"), ("CAL_BIRTHDAY", "#28c76f"), ("CAL_ANNIVERSARY", "#9f44d3"),
        ("CAL_VACATION", "#623aa2"), ("CAL_TRAVEL", "#f55555"), ("CAL_PROJECTS", "#8c1bab"), ("CAL_SUPPLIERS", "#9708cc"),
        ("CAL_GIFTS", "#736efe"), ("CAL_CLIENTS", "#e96d71"), ("CAL_ISSUES", "#3677ff"), ("CAL_BUSINESS", "#fa016d"),
        ("CAL_HOLIDAYS", "#0e197d"), ("CAL_PERSONAL", "#de4313"), ("CAL_STATUS", "#002661"), ("CAL_COMPETITION", "#6018dc"),
        ("CAL_FOLLOW_UP", "#d939cd"), ("CAL_PUBLIC_HOLIDAY", "#e80505"),
    )
]

# Built-in contact categories (SOGo 5 contacts_category_labels; SOGo 5 had no colors: UI palette colors).
# Same key rule as the calendar ones, with the CONTACT_ prefix.
DEFAULT_CONTACT_CATEGORIES: list[dict] = [
    {"name": name, "color": color, "is_default": True} for name, color in (
        ("CONTACT_COLLEAGUE", "#3b82f6"), ("CONTACT_COMPETITOR", "#ef4444"), ("CONTACT_CUSTOMER", "#22c55e"),
        ("CONTACT_FRIEND", "#eab308"), ("CONTACT_FAMILY", "#8b5cf6"), ("CONTACT_BUSINESS_PARTNER", "#14b8a6"),
        ("CONTACT_PROVIDER", "#f97316"), ("CONTACT_PRESS", "#6366f1"), ("CONTACT_VIP", "#ec4899"),
    )
]

# Built-in mail labels (SOGo 5 defaults). Unlike the other categories, the name is the IMAP keyword set on
# the mails: the standard $label1-5 (also used by Thunderbird), so mails already labelled keep their label.
# The UI translates them (labels.$label1 -> "Important"). $forwarded / $mdnsent are IMAP flags, not labels.
DEFAULT_MAIL_CATEGORIES: list[dict] = [
    {"name": name, "color": color, "is_default": True, "label": ""} for name, color in (
        ("$label1", "#ff0000"), ("$label2", "#ff9900"), ("$label3", "#009900"), ("$label4", "#3333ff"),
        ("$label5", "#993399"),
    )
]


class UserGeneralSettings(SogoSchema):
    """
    Schema for user general settings
    """

    subparent = "USER_GENERAL"



    #Language #TODO do we need to validate available language here? Or this is just frontend work?
    SOGO_U_LANGUAGE = fields.String(load_default="English", dump_default="English")
    #Timezone #TODO the timezones depends of the OS system and may be incomplete -> read https://docs.python.org/3/library/zoneinfo.html
    SOGO_U_TIMEZONE = fields.String(load_default="UTC", dump_default="UTC", validate=validate.OneOf(TIMEZONES))
    #Python format -> https://docs.python.org/3.6/library/datetime.html#strftime-strptime-behavior
    #React format -> https://tc39.es/ecma262/multipage/numbers-and-dates.html#sec-date-time-string-format 
    SOGO_U_TIME_FORMAT = fields.String(load_default="HH:mm", dump_default="HH:mm") #Value must be react-ready format
    SOGO_U_LONG_DATE = fields.String() #Format to show long date
    SOGO_U_SHORT_DATE = fields.String() #Format to show short date
    SOGO_U_FIRST_MODULE = fields.String(load_default="mail", dump_default="mail",
                                        validate=validate.OneOf(('mail', 'calendar', 'contact', 'last'))) #Tell what module to show after login
    SOGO_U_REFRESH_MAIL_VIEW = fields.Integer(load_default=0, dump_default=0, validate=validate.OneOf((0, 1, 2, 5, 10, 20, 30, 60))) #0 means the mail view must be refreshed manually, other value are the poolin interval in minutes
    SOGO_U_BROWSER_NOTIF = fields.Boolean(load_default=False, dump_default=False) #Enable notificaiton on browser
    SOGO_U_EXT_AVATAR_ENABLED  = fields.Boolean(load_default=False, dump_default=False) #Download external avatar (gravatar, libravatar) to display on mail list
    SOGO_U_PROFILE_PICTURE  = fields.String(load_default="default", dump_default="default",
                                        validate=validate.OneOf(('default', 'gravatar', 'libravatar', 'usersource'))) #Source of the profile picture: default sogo avatar, gravatar, libravatar, usersource (set by admin)


class UserSecuritySettings(SogoSchema):
    """
    Schema for user security settings
    """

    subparent = "USER_SECURITY"

    #MFA -> May need more parameters enc check (E.g. totp needs to validate a code before accepting it)
    SOGO_U_MFA_ENABLE = fields.Boolean(load_default=False, dump_default=False) #Enable MFA for the user
    SOGO_U_MFA_METHOD = fields.String() #Choice of the method, values must be from SOGO_D_LOGIN_MFA_METHOD
    SOGO_U_MFA_PARAM = fields.Dict() #Dict with extra parameters for the MFA method if needed
    #Password recovery (#TODO encrypt all of that in the database)
    SOGO_U_PWD_RECOVERY = fields.String() #Must be None/empty or a value of SOGO_D_PWD_RECOVERY_METHOD
    SOGO_U_PWD_QUESTION = fields.String() #Written by the user
    SOGO_U_PWD_QUESTION_ANSWER = fields.String() # Anwser given by the user
    SOGO_U_PWD_SECOND_MAIL = fields.String() #Secondary mail for users

class UserCalendarGeneralSettings(SogoSchema):
    """
    Schema for user calendar general settings
    """

    subparent = "USER_CALENDAR_GENERAL"

    SOGO_U_CALENDAR_CREATION_NOTIF = fields.Boolean(load_default=True, dump_default=True) #Send mail notification when user create a calendar or addrebook
    SOGO_U_CALENDAR_VIEW_FIRST_DAY = fields.Integer(load_default=0, dump_default=0, validate=validate.Range(min=0, max=6)) #0 means Sunday, first day of the week showns in calendar weeks and months views.
    SOGO_U_WORKDAY_START_TIME = fields.String(load_default="09:00", dump_default="09:00") # Allow to define work hours
    SOGO_U_WORKDAY_END_TIME = fields.String(load_default="18:00", dump_default="18:00")  #
    SOGO_U_BUSY_OFF_HOURS = fields.Boolean(load_default=False, dump_default=False) # Be shown as busy outside work hour
    SOGO_U_CALENDAR_DAYS_SHOWED = fields.List(fields.Integer(validate=validate.Range(min=0, max=6)),
                                              load_default=[0,1,2,3,4,5,6],
                                              dump_default=[0,1,2,3,4,5,6]) #Days to show in calendar view; 0 Sunday, 6 Saturday
    # Week numbering, as date-fns firstWeekContainsDate: the day of January always in week 1 (weeks start on SOGO_U_CALENDAR_VIEW_FIRST_DAY).
    # 1: week of January 1st, 4: first week with 4 days in the year (ISO 8601 when weeks start on Monday), 7: first full week.
    SOGO_U_CALENDAR_FIRST_WEEK_CONTAINS_DATE = fields.Integer(load_default=1, dump_default=1, validate=validate.OneOf((1, 4, 7)))
    SOGO_U_CALENDAR_DEFAULT = fields.String(load_default="SOGO_DEFAULT_CALENDAR", dump_default="SOGO_DEFAULT_CALENDAR") #Default Calendar chosen when creating a new event
    SOGO_U_EVENT_DEFAULT_CLASS = fields.String(load_default="PUBLIC", dump_default="PUBLIC", validate=validate.OneOf(('PUBLIC', 'CONFIDENTIAL', 'PRIVATE')))
    SOGO_U_TASK_DEFAULT_CLASS = fields.String(load_default="PUBLIC", dump_default="PUBLIC", validate=validate.OneOf(('PUBLIC', 'CONFIDENTIAL', 'PRIVATE')))
    SOGO_U_JOURNAL_DEFAULT_CLASS = fields.String(load_default="PUBLIC", dump_default="PUBLIC", validate=validate.OneOf(('PUBLIC', 'CONFIDENTIAL', 'PRIVATE')))
    # Default reminder of new items, in minutes before the start like the stored reminders (CalReminder.minutes_before).
    # None: no reminder.
    SOGO_U_EVENT_DEFAULT_REMINDER = fields.Integer(load_default=15, dump_default=15, allow_none=True, validate=validate.Range(min=0))
    SOGO_U_TASK_DEFAULT_REMINDER = fields.Integer(load_default=15, dump_default=15, allow_none=True, validate=validate.Range(min=0))
    SOGO_U_JOURNAL_DEFAULT_REMINDER = fields.Integer(load_default=15, dump_default=15, allow_none=True, validate=validate.Range(min=0))

    #Invitation
    SOGO_U_NO_INVITATION = fields.Boolean(load_default=False, dump_default=False) #Prevent user to be add as attendees by others users
    SOGO_U_NO_INVITATION_WHITELIST = fields.List(fields.String()) #List of user uid that can invite the user
    SOGO_U_DO_NOT_SEND_INVIT_FROM_DAV = fields.Boolean(load_default=False, dump_default=False) #Do not send invit mail notif when receiving a new event from caldav
                                                                                               #(Because the dav client already does it)
    
    #DAV
    SOGO_U_DAV_FORCE_SYNC_FROM_CLIENT  = fields.Boolean(load_default=False, dump_default=False) #Accept an attendee CalDAV update of an invitation even if the event no longer exists in the organizer calendar (SOGo 5 SOGoDisableOrganizerEventCheck). False: the update is refused (412). Not implemented yet

class CalendarCategorySchema(Schema):
    """
    Schema for a single contact category
    """
    name = fields.String(required=True)
    color = fields.String(required=True)
    is_default = fields.Boolean(required=True)

class UserCalendarCategorySettings(SogoSchema):
    """
    Schema for user caleandar category settings
    """

    subparent = "USER_CALENDAR_CATEGORY"

    # Built-in categories (is_default: their name is a translation key of the UI, labels.<name>) + the user's own.
    # Color: CSS hex "#rrggbb", lowercase (the UI color picker compares it with its palette).
    SOGO_U_CALENDAR_CATEGORIES = fields.List(fields.Nested(CalendarCategorySchema),
                                             load_default=lambda: deepcopy(DEFAULT_CALENDAR_CATEGORIES),
                                             dump_default=lambda: deepcopy(DEFAULT_CALENDAR_CATEGORIES))

class UserContactGeneralSettings(SogoSchema):
    """
    Schema for user contact general settings
    """

    subparent = "USER_CONTACT_GENERAL"

    SOGO_U_ADDRESSBOOK_CREATION_NOTIF = fields.Boolean(load_default=True, dump_default=True)

class ContactCategorySchema(Schema):
    """
    Schema for a single contact category
    """
    name = fields.String(required=True)
    color = fields.String(required=True)
    is_default = fields.Boolean(required=True)


class UserContactCategorySettings(SogoSchema):
    """
    Schema for user contact category settings
    """

    subparent = "USER_CONTACT_CATEGORY"

    # Built-in categories (is_default: name = UI translation key) + the user's own. Color: lowercase "#rrggbb".
    SOGO_U_CONTACT_CATEGORIES = fields.List(fields.Nested(ContactCategorySchema),
                                            load_default=lambda: deepcopy(DEFAULT_CONTACT_CATEGORIES),
                                            dump_default=lambda: deepcopy(DEFAULT_CONTACT_CATEGORIES))


class UserMailViewSettings(SogoSchema):
    """
    Schema for user mail view
    """

    subparent = "USER_MAIL_VIEW_SETTINGS"

    #Mail view
    SOGO_U_DRAFT_FOLDER_NAME = fields.String() #No default value as this is defined by domain settings
    SOGO_U_SENT_FOLDER_NAME  = fields.String() #idem
    SOGO_U_TRASH_FOLDER_NAME = fields.String() #idem
    SOGO_U_JUNK_FOLDER_NAME  = fields.String() #idem
    SOGO_U_TEMPLATE_FOLDER_NAME = fields.String(load_default="Templates", dump_default="Templates") #Name of the template folder

class UserMailViewSettingsObj(SettingsObj):
    """
    Object with UserMailViewSettings params as attributes
    """

    SOGO_U_DRAFT_FOLDER_NAME: str = ""
    SOGO_U_SENT_FOLDER_NAME: str  = ""
    SOGO_U_TRASH_FOLDER_NAME: str = ""
    SOGO_U_JUNK_FOLDER_NAME: str  = ""
    SOGO_U_TEMPLATE_FOLDER_NAME: str = "Templates"

    #Folder types the user can override, and the preference holding the folder name for each
    #(INBOX is fixed by domain settings, NORMAL/PLANNED have no folder name)
    FOLDER_TYPE_TO_PREF: dict[str, str] = {
        cs.MAIL_FOLDER_DRAFT: "SOGO_U_DRAFT_FOLDER_NAME",
        cs.MAIL_FOLDER_JUNK: "SOGO_U_JUNK_FOLDER_NAME",
        cs.MAIL_FOLDER_TRASH: "SOGO_U_TRASH_FOLDER_NAME",
        cs.MAIL_FOLDER_SENT: "SOGO_U_SENT_FOLDER_NAME",
        cs.MAIL_FOLDER_TEMPLATE: "SOGO_U_TEMPLATE_FOLDER_NAME",
    }

    def get_user_mail_folder_map(self) -> dict:
        """
        Return the map that link folder type to its name
        """
        ret: dict = {}
        for folder_type, pref_name in self.FOLDER_TYPE_TO_PREF.items():
            if folder_name := getattr(self, pref_name):
                ret[folder_type] = folder_name
        return ret



class UserMailGeneralSettings(SogoSchema):
    """
    Schema for user mail general settings
    """

    subparent = "USER_MAIL_GENERAL_SETTINGS"

    #General
    SOGO_U_ALLOW_MAILFOLDER_SUBSCRIBE = fields.Boolean(load_default=False, dump_default=False) #Show only the mail folders the user subscribed to (IMAP LSUB). Same as SOGo 5 SOGoMailShowSubscribedFoldersOnly
    SOGO_U_SHOW_ALL_UNSEEN_COUNT = fields.Boolean(load_default=False, dump_default=False) #Detch the unseen counts for all folders and not only the selected one.
    SOGO_U_SORT_BY_THREAD = fields.Boolean(load_default=False, dump_default=False) #TODO check headers for mail id
    SOGO_U_MAIL_FORWARDING_FORMAT = fields.String(load_default="inline", dump_default="inline", validate=validate.OneOf(('inline', 'attachment')))
                                                        #Tell if the forwarded email is in the body or in attach file
    SOGO_U_ATTACHMENT_POSITION = fields.String(load_default="below", dump_default="below", validate=validate.OneOf(('below', 'above')))
    SOGO_U_HIDE_INLINE_ATTACHMENT = fields.Boolean(load_default=False, dump_default=False) #Do no show inline images as attachment file in the mail viewer

    SOGO_U_REPLY_POSITION = fields.String(load_default="below", dump_default="below", validate=validate.OneOf(('below', 'above')))
                                                        #Tell if the quoted email is shown above or below the user answer
    SOGO_U_SIGNATURE_POSITION = fields.String(load_default="below", dump_default="below", validate=validate.OneOf(('below', 'above')))
                                                        #Tell if the signature is shown above or below the quoted email
    SOGO_U_USE_SIGNATURE = fields.List(fields.String(validate=validate.OneOf(('new', 'reply', 'forward'))),
                                       load_default=['new', 'reply', 'forward'],
                                       dump_default=['new', 'reply', 'forward'])
    SOGO_U_COMPOSE_MAIL_TYPE_DEFAULT = fields.String(load_default="html", dump_default="html", validate=validate.OneOf(('html', 'text'))) #TODO directly in the composer
    SOGO_U_COMPOSE_MAIL_WINDOW = fields.String(load_default="inline", dump_default="inline", validate=validate.OneOf(('inline', 'popup')))
                                    #Does the mail composer opens in a popup or on the webmail page.

    SOGO_U_MARK_READ_DELAY = fields.Integer(load_default=0, dump_default=0, validate=validate.Range(min=0)) #Delay in seconds before a mail is marked as read. 0 means no delay
    SOGO_U_MAIL_ALLOW_RECEIPT = fields.Boolean(load_default=True, dump_default=True) #Allow mail to ask for receipts

    SOGO_U_COLLECT_UNKNWON_ADDRESSES = fields.Boolean(load_default=False, dump_default=False) #Collect address send to unknwon mail. (So next time it will be in autocompletion)
    SOGO_U_COLLECT_UNKNWON_ADDRESSBOOK_NAME = fields.String(load_default="Collected", dump_default="Collected") #Name of the collected addressbook if SOGO_U_COLLECT_UNKNWON_ADDRESSES=True

    SOGO_U_MAIL_DELETE_BEHAVIOR = fields.String(
        load_default="MOVE_TO_TRASH_AND_EXPUNGE",
        dump_default="MOVE_TO_TRASH_AND_EXPUNGE",
        validate=validate.OneOf((
            "MOVE_TO_TRASH_AND_EXPUNGE",  # Option 1 (default): flag Deleted + expunge + copy to Trash
            "FLAG_DELETED_ONLY",          # Option 2: flag Deleted only (mail appears struck-through/greyed in UI)
            "EXPUNGE_ONLY",               # Option 3: flag Deleted + expunge, no copy to Trash
            "MOVE_TO_TRASH_ONLY",         # Option 4: flag Deleted + copy to Trash, no expunge
        ))
    )

class MailCategorySchema(Schema):
    """
    Schema for a single mail category
    """
    name = fields.String(required=True)
    color = fields.String(required=True)
    is_default = fields.Boolean(required=True)
    label = fields.String(load_default="", dump_default="") #Text shown instead of name (the IMAP keyword) for a custom category, e.g. migrated from SOGo 5; empty: name is shown


class UserMailCategorySettings(SogoSchema):
    """
    Schema for user mail category settings
    """

    subparent = "USER_MAIL_CATEGORY_SETTINGS"

    # The name is the IMAP keyword set on the mails. Built-ins (is_default) use the standard keywords $label1-5
    # (SOGo 5, Thunderbird), translated by the UI (labels.<name>). Color: lowercase "#rrggbb".
    SOGO_U_MAIL_CATEGORIES = fields.List(fields.Nested(MailCategorySchema),
                                         load_default=lambda: deepcopy(DEFAULT_MAIL_CATEGORIES),
                                         dump_default=lambda: deepcopy(DEFAULT_MAIL_CATEGORIES))



class UserExtraSettings(SogoSchema):
    """
    Schema for user extra parameters.

    If any client/UI needs to store extra parameters, they should do it here.
    There will be no control and they will not affect in any way the backend behavior
    """

    subparent = "USER_EXTRA_SETTINGS"
    #Extra parameters. No check on them, for UI that would need extra params not referenced here
    SOGO_U_EXTRA = fields.Dict()



def get_all_user_settings_schema() -> list[Type[SogoSchema]]:
    """
    Return a list with all Sogo Domain Schema classes

    :return: List with all domain schem classes
    :rtype: list[Type[SogoSchema]]
    """
    all_schemas = [UserGeneralSettings,
                   UserSecuritySettings,
                   UserCalendarGeneralSettings,
                   UserCalendarCategorySettings,
                   UserContactGeneralSettings,
                   UserContactCategorySettings,
                   UserMailGeneralSettings,
                   UserMailCategorySettings,
                   UserMailViewSettings,
                   UserExtraSettings]
    return all_schemas

user_settings_dict : dict[str, Type[SogoSchema]] = {
    UserGeneralSettings.subparent.lower(): UserGeneralSettings,
    UserSecuritySettings.subparent.lower(): UserSecuritySettings,
    UserCalendarGeneralSettings.subparent.lower(): UserCalendarGeneralSettings,
    UserCalendarCategorySettings.subparent.lower(): UserCalendarCategorySettings,
    UserContactGeneralSettings.subparent.lower(): UserContactCategorySettings,
    UserMailGeneralSettings.subparent.lower(): UserMailGeneralSettings,
    UserMailCategorySettings.subparent.lower(): UserMailCategorySettings,
    UserMailViewSettings.subparent.lower(): UserMailViewSettings,
    UserExtraSettings.subparent.lower(): UserExtraSettings
}

def get_user_setting_scheme_for_subparent(subparent: str) -> None|Type[SogoSchema]:
    """
    Return the schema corresponding to the subparent

    :param subparent: _description_
    :type subparent: str
    :return: _description_
    :rtype: None|Type[SogoSchema]
    """

    return user_settings_dict.get(subparent, None)
