from __future__ import annotations
from typing import TYPE_CHECKING, Type, Any
import os
from urllib.parse import SplitResult, urlsplit

from marshmallow import fields, validate, validates, validates_schema, ValidationError, post_load

from app.config.settings.SogoSchema import SogoSchema
from app.utils import errors as err
from app.utils import constants as cs
from app.utils.config.generateObjFromSchema import SettingsObj
from app.utils.db.Condition import string_filter_to_conditions
from app.utils.exceptions import AggravatedException
from app.utils.logger.logger import logger
from app.utils.maths.crypto_common import PWD_ALGO_CHOICES, get_pwd_algo_weakness
from app.utils.sieve import check_sieve_syntax

if TYPE_CHECKING:
    from app.utils.db.Condition import Condition

def validate_public_https_origin(value: str) -> None:
    """Accept an empty value, or the origin of a server the clients reach over TLS: https://host[:port], the port from 1
    to 65535, without path. A client sends its password with Basic, which the DAV server refuses without TLS."""
    if not value:
        return
    parts: SplitResult = urlsplit(value)
    try:
        port: int | None = parts.port
    except ValueError as ex:
        raise ValidationError("Expected https://host[:port], the port from 1 to 65535") from ex
    if (
        parts.scheme != "https"
        or not parts.hostname
        or port == 0
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or parts.username is not None
    ):
        raise ValidationError("Expected https://host[:port], without path")


#: Default values of US_FIELD_KIND meaning "resource" (IETF calendar resource draft kinds, plus the Exchange/Zimbra "equipment").
DEFAULT_RESOURCE_KINDS: tuple[str, ...] = ("location", "thing", "resource", "equipment")


def check_ca_file(value: str, data_key: str) -> None:
    """
    Check that a *_CA_PATH setting, if set, is a readable file.

    :param value: the path given in the settings
    :type value: str
    :param data_key: name of the setting, used in the error message
    :type data_key: str
    :raises ValidationError: if the file does not exist or cannot be read
    """
    if not value:
        return

    path = os.path.abspath(value)
    if not os.path.isfile(path):
        raise ValidationError(f"{data_key} cert file not found: {path}")
    if not os.access(path, os.R_OK):
        raise ValidationError(f"{data_key} cert file not readable: {path}")


def normalize_ca_paths(data: dict, field_names: tuple[str, ...]) -> dict:
    """
    Convert the *_CA_PATH settings that are set to absolute paths.

    :param data: loaded settings
    :type data: dict
    :param field_names: names of the CA path settings to normalize
    :type field_names: tuple[str, ...]
    :return: the same dict, modified in place
    :rtype: dict
    """
    for field_name in field_names:
        if data.get(field_name):
            data[field_name] = os.path.abspath(data[field_name])
    return data


def get_all_domain_schemas() -> list[Type[SogoSchema]]:
    """
    Return a list with all Sogo Domain Schema classes

    :return: List with all domain schem classes
    :rtype: list[Type[SogoSchema]]
    """
    all_schemas = [AuthSettings, UserSourceSettings, UserModuleSettings, MailSettings, CalendarContactSettings]
    return all_schemas

class AuthSettings(SogoSchema):
    """
    Schema for an Authentication
    """

    subparent = "AUTH_SETTINGS"
    dependencies = {
        "SOGO_D_CAS_URL": ("SOGO_D_AUTH_TYPE", "cas"),
        "SOGO_D_CAS_LOGOUT_ENABLED": ("SOGO_D_AUTH_TYPE", "cas"),

        "SOGO_D_OPENID_CONFIG_URL": ("SOGO_D_AUTH_TYPE", "openid"),
        "SOGO_D_OPENID_CLIENT_ID": ("SOGO_D_AUTH_TYPE", "openid"),
        "SOGO_D_OPENID_CLIENT_SECRET": ("SOGO_D_AUTH_TYPE", "openid"),
        "SOGO_D_OPENID_SCOPE": ("SOGO_D_AUTH_TYPE", "openid"),
        "SOGO_D_OPENID_EMAIL": ("SOGO_D_AUTH_TYPE", "openid"),
        "SOGO_D_OPENID_TOKEN_CHECK_INTERVAL": ("SOGO_D_AUTH_TYPE", "openid"),
        "SOGO_D_OPENID_REFRESH_ENABLE": ("SOGO_D_AUTH_TYPE", "openid"),
        "SOGO_D_OPENID_ENDSESSION_ENABLED": ("SOGO_D_AUTH_TYPE", "openid"),
        "SOGO_D_OPENID_FETCH_USER_PROFILE": ("SOGO_D_AUTH_TYPE", "openid"),
        "SOGO_D_OPENID_ALLOW_REDIRECT": ("SOGO_D_AUTH_TYPE", "openid"),
        "SOGO_D_OPENID_REQUIRE_EMAIL_VERIFIED": ("SOGO_D_AUTH_TYPE", "openid"),

        "SOGO_D_SAML2_URL": ("SOGO_D_AUTH_TYPE", "saml2"),

        "SOGO_D_PWD_CHANGE_ENABLED": ("SOGO_D_AUTH_TYPE", "plain"),
        "SOGO_D_LOGIN_CHECK_MAX_ATTEMPT": ("SOGO_D_AUTH_TYPE", "plain"),
        "SOGO_D_LOGIN_CHECK_TIME_SPAN": ("SOGO_D_AUTH_TYPE", "plain"),
        "SOGO_D_LOGIN_CHECK_BLOCK_TIME": ("SOGO_D_AUTH_TYPE", "plain"),
        "SOGO_D_PWD_RECOVERY": ("SOGO_D_AUTH_TYPE", "plain"),
        "SOGO_D_PWD_RECOVERY_METHOD": ("SOGO_D_PWD_RECOVERY", True),
        "SOGO_D_PWD_RECOVERY_FORCE": ("SOGO_D_PWD_RECOVERY", True),
        "SOGO_D_LOGIN_MFA": ("SOGO_D_AUTH_TYPE", "plain"),
        "SOGO_D_LOGIN_MFA_METHOD": ("SOGO_D_LOGIN_MFA", True),
        "SOGO_D_LOGIN_MFA_FORCE": ("SOGO_D_LOGIN_MFA", True),
        "SOGO_D_LOGIN_MFA_TOTP_ISSUER": ("SOGO_D_LOGIN_MFA", True),
        "SOGO_D_LOGIN_MFA_TOTP_PREVIOUS_CODES": ("SOGO_D_LOGIN_MFA", True),
        "SOGO_D_LOGIN_MFA_TOTP_NEXT_CODES": ("SOGO_D_LOGIN_MFA", True),
        "SOGO_D_LOGIN_MFA_VERIFY_TTL": ("SOGO_D_LOGIN_MFA", True),
        "SOGO_D_LOGIN_MFA_ENROLL_TTL": ("SOGO_D_LOGIN_MFA", True),
        "SOGO_D_LOGIN_MFA_MAX_ATTEMPTS": ("SOGO_D_LOGIN_MFA", True),
        "SOGO_D_LOGIN_MFA_RL_USER_MAX": ("SOGO_D_LOGIN_MFA", True),
        "SOGO_D_LOGIN_MFA_RL_USER_WINDOW": ("SOGO_D_LOGIN_MFA", True),
        "SOGO_D_LOGIN_MFA_RL_USER_DAILY_MAX": ("SOGO_D_LOGIN_MFA", True),

    }
    is_secret = {"SOGO_D_OPENID_CLIENT_SECRET",}
    is_required = {"SOGO_D_OPENID_CLIENT_ID", "SOGO_D_OPENID_CLIENT_SECRET", "SOGO_D_OPENID_ALLOW_REDIRECT"}
    is_needed_by_ui = {"SOGO_D_PWD_CHANGE_ENABLED", "SOGO_D_PWD_RECOVERY",
                       "SOGO_D_PWD_RECOVERY_METHOD", "SOGO_D_LOGIN_MFA",
                        "SOGO_D_LOGIN_MFA_METHOD"}

    #Type of authentication protocol used for this domain. Beware that if the value is not plain, more parameters are needed
    SOGO_D_AUTH_TYPE = fields.String(load_default="plain", dump_default="plain",
                                     validate=validate.OneOf(('plain', 'openid', 'cas', 'saml2')))
    #If SOGO_D_AUTH_TYPE = 'cas'
    SOGO_D_CAS_URL            = fields.Url(schemes={'http','https'}, require_tld=False) #Url of the CAS server
    SOGO_D_CAS_LOGOUT_ENABLED = fields.Boolean() # Allowed or not users to logout from sogo (invalidate the ticket for all others application)

    #If SOGO_D_AUTH_TYPE = 'openid'
    SOGO_D_OPENID_CONFIG_URL           = fields.Url(schemes={'http','https'}, require_tld=False)
    SOGO_D_OPENID_CLIENT_ID            = fields.String() #OAuth client id registered at the OpenID provider (sent as client_id)
    SOGO_D_OPENID_CLIENT_SECRET        = fields.String() #Secret of the openid client
    SOGO_D_OPENID_SCOPE                = fields.String(load_default="openid profile email", dump_default="openid profile email") #Scope requested to the openis server
    SOGO_D_OPENID_EMAIL                = fields.String(load_default="email", dump_default="email") #parameter from user profile with the user's mail, to match with the user source
    SOGO_D_OPENID_TOKEN_CHECK_INTERVAL = fields.Integer(load_default=0, dump_default=0, validate=validate.Range(min=0)) #Interval where a valid token is not checked again. 0 means always checked.
    SOGO_D_OPENID_REFRESH_ENABLE       = fields.Boolean(load_default=True, dump_default=True) # Allowed or not sogo to refresh token if the openid server has the mechanism
    SOGO_D_OPENID_ENDSESSION_ENABLED   = fields.Boolean(load_default=False, dump_default=False) # Allowed or not sogo to logout from the openid server instead of just the webmail
    SOGO_D_OPENID_FETCH_USER_PROFILE   = fields.Boolean(load_default=True, dump_default=True) # sogo will fetch the user profile to get the user's email. If no, directly fetch from the token.
    #List of UI urls allowed as redirection after a SSO login. The redirection must have the same origin (scheme://host[:port])
    #and its path must start with the path of one of them: https://mail.example.com/en/auth/login/sso only allows this page,
    #https://mail.example.com/ allows the whole origin. The token is sent to this url, it must only serve the SOGo UI.
    SOGO_D_OPENID_ALLOW_REDIRECT       = fields.List(fields.Url(schemes={'http','https'}, require_tld=False))
    #The user is matched on the SOGO_D_OPENID_EMAIL claim: require the claim email_verified to be true.
    #Only disable it if the users cannot change this claim on the openid server (claim not editable, or not an email like upn).
    SOGO_D_OPENID_REQUIRE_EMAIL_VERIFIED = fields.Boolean(load_default=True, dump_default=True)

    #IF SOGO_D_AUTH_TYPE = 'saml2'
    SOGO_D_SAML2_URL  = fields.Url(schemes={'http','https'}, require_tld=False) #TODO saml2 configuration....

    #If SOGO_D_AUTH_TYPE = 'plain'
    SOGO_D_PWD_CHANGE_ENABLED = fields.Boolean(load_default=False, dump_default=False) #Allow users to change the password (for ldap it means the ldap admin account is allow to do that too)
    #SOGO_D_LOGIN_CHECK_MAX_ATTEMPT: max login attept a user can make during SOGO_D_LOGIN_CHECK_TIME_SPAN second. If limit is reach, it will be block for
    #SOGO_D_LOGIN_CHECK_BLOCK_TIME seconds. SOGO_D_LOGIN_CHECK_MAX_ATTEMPT = 0 disable any checking.
    SOGO_D_LOGIN_CHECK_MAX_ATTEMPT = fields.Integer(load_default=0, dump_default=0,validate=validate.Range(min=0)) #Number of failed attempt during SOGO_D_LOGIN_CHECK_TIME_SPAN before blocking
    SOGO_D_LOGIN_CHECK_TIME_SPAN   = fields.Integer(load_default=600, dump_default=600,validate=validate.Range(min=5)) #Time span when user can do SOGO_D_LOGIN_CHECK_MAX_ATTEMPT failed login attempt
    SOGO_D_LOGIN_CHECK_BLOCK_TIME  = fields.Integer(load_default=300, dump_default=300,validate=validate.Range(min=5)) #Time span where a user is forbidden to login after too many fail attempt.

    SOGO_D_PWD_RECOVERY = fields.Boolean(load_default=False, dump_default=False) #Enable or not users to set a method for password recovery
    SOGO_D_PWD_RECOVERY_METHOD = fields.List(fields.String(), validate=validate.ContainsOnly(('secretQuestion', 'secondaryEmail', 'apiCall')))
    SOGO_D_PWD_RECOVERY_FORCE = fields.Boolean(load_default=False, dump_default=False) #Force users to set a recovery method, overwrite SOGO_D_PWD_RECOVERY
    SOGO_D_PWD_RECOVERY_DELAY = fields.Integer(load_default=86400, dump_default=86400,validate=validate.Range(min=0)) #Delay in seconds before the user can ask again for a password recovery, 0 means there's no limit
    #MFA is active only if SOGO_D_LOGIN_MFA is True AND SOGO_D_LOGIN_MFA_METHOD is not empty.
    SOGO_D_LOGIN_MFA = fields.Boolean(load_default=True, dump_default=True) #Enable or not users to set a MFA method for the webmail login
    SOGO_D_LOGIN_MFA_METHOD = fields.List(fields.String(), validate=validate.ContainsOnly(('totp',))) #MFA methods users can choose from. 'external_otp' will be added later
    SOGO_D_LOGIN_MFA_FORCE = fields.Boolean(load_default=False, dump_default=False) #Force users to set a MFA method: a user without method must set one up at the next login
    SOGO_D_LOGIN_MFA_TOTP_ISSUER = fields.String(load_default="SOGo", dump_default="SOGo", validate=validate.Length(min=1, max=64)) #Issuer name shown in the authenticator app
    SOGO_D_LOGIN_MFA_TOTP_PREVIOUS_CODES = fields.Integer(load_default=1, dump_default=1, validate=validate.Range(min=0, max=2)) #Number of expired TOTP codes (previous 30 s steps) still accepted: 0 = current code only
    SOGO_D_LOGIN_MFA_TOTP_NEXT_CODES = fields.Integer(load_default=1, dump_default=1, validate=validate.Range(min=0, max=2)) #Number of future TOTP codes (next 30 s steps) accepted, for a device clock ahead of the server: 0 = none
    #MFA security policy. The bounds are mandatory: without them a too high value silently disables the protection.
    SOGO_D_LOGIN_MFA_VERIFY_TTL = fields.Integer(load_default=300, dump_default=300, validate=validate.Range(min=60, max=900)) #Seconds to type the code after the password
    SOGO_D_LOGIN_MFA_ENROLL_TTL = fields.Integer(load_default=600, dump_default=600, validate=validate.Range(min=300, max=1800)) #Seconds to set up a method (forced enrollment and pending setup)
    SOGO_D_LOGIN_MFA_MAX_ATTEMPTS = fields.Integer(load_default=5, dump_default=5, validate=validate.Range(min=1, max=10)) #Wrong codes per login before the user must type the password again
    SOGO_D_LOGIN_MFA_RL_USER_MAX = fields.Integer(load_default=10, dump_default=10, validate=validate.Range(min=3, max=50)) #Wrong codes per user during SOGO_D_LOGIN_MFA_RL_USER_WINDOW
    SOGO_D_LOGIN_MFA_RL_USER_WINDOW = fields.Integer(load_default=300, dump_default=300, validate=validate.Range(min=60, max=3600)) #Window of the per user limit, in seconds
    SOGO_D_LOGIN_MFA_RL_USER_DAILY_MAX = fields.Integer(load_default=30, dump_default=30, validate=validate.Range(min=10, max=200)) #Wrong codes per user in 24 h, then blocked until the counter expires or an admin resets the MFA

    @validates_schema
    def validate_mfa(self, data: dict, **kwargs: dict) -> None:
        """
        MFA can't be enforced without any allowed method.

        :raises ValidationError: if SOGO_D_LOGIN_MFA_FORCE is True with an empty SOGO_D_LOGIN_MFA_METHOD
        """
        if data.get("SOGO_D_LOGIN_MFA", True) and data.get("SOGO_D_LOGIN_MFA_FORCE", False) \
                and not data.get("SOGO_D_LOGIN_MFA_METHOD"):
            raise ValidationError({"SOGO_D_LOGIN_MFA_FORCE": ["MFA cannot be enforced when SOGO_D_LOGIN_MFA_METHOD is empty"]})

class AuthSettingsObj(SettingsObj):
    """
    Obj with the fields of schema AuthSettings as attributes with the proper type.
    """

    SOGO_D_AUTH_TYPE: str = "plain"
    SOGO_D_CAS_URL: str = ""
    SOGO_D_CAS_LOGOUT_ENABLED: bool = False
    SOGO_D_OPENID_CONFIG_URL: str = ""
    SOGO_D_OPENID_CLIENT_ID: str = ""
    SOGO_D_OPENID_CLIENT_SECRET: str = ""
    SOGO_D_OPENID_SCOPE: str = 'openid profile email'
    SOGO_D_OPENID_EMAIL: str = "email"
    SOGO_D_OPENID_TOKEN_CHECK_INTERVAL: int = 0
    SOGO_D_OPENID_REFRESH_ENABLE: bool = True
    SOGO_D_OPENID_ENDSESSION_ENABLED: bool = False
    SOGO_D_OPENID_FETCH_USER_PROFILE: bool = True
    SOGO_D_OPENID_ALLOW_REDIRECT: list[str] = []
    SOGO_D_OPENID_REQUIRE_EMAIL_VERIFIED: bool = True
    SOGO_D_SAML2_URL: str = ""
    SOGO_D_PWD_CHANGE_ENABLED: bool = False
    SOGO_D_LOGIN_CHECK_MAX_ATTEMPT: int = 0
    SOGO_D_LOGIN_CHECK_TIME_SPAN: int = 600
    SOGO_D_LOGIN_CHECK_BLOCK_TIME: int = 300
    SOGO_D_PWD_RECOVERY: bool = False
    SOGO_D_PWD_RECOVERY_METHOD: list[str] = []
    SOGO_D_PWD_RECOVERY_FORCE: bool = False
    SOGO_D_PWD_RECOVERY_DELAY: int = 86400
    SOGO_D_LOGIN_MFA: bool = True
    SOGO_D_LOGIN_MFA_METHOD: list[str] = []
    SOGO_D_LOGIN_MFA_FORCE: bool = False
    SOGO_D_LOGIN_MFA_TOTP_ISSUER: str = "SOGo"
    SOGO_D_LOGIN_MFA_TOTP_PREVIOUS_CODES: int = 1
    SOGO_D_LOGIN_MFA_TOTP_NEXT_CODES: int = 1
    SOGO_D_LOGIN_MFA_VERIFY_TTL: int = 300
    SOGO_D_LOGIN_MFA_ENROLL_TTL: int = 600
    SOGO_D_LOGIN_MFA_MAX_ATTEMPTS: int = 5
    SOGO_D_LOGIN_MFA_RL_USER_MAX: int = 10
    SOGO_D_LOGIN_MFA_RL_USER_WINDOW: int = 300
    SOGO_D_LOGIN_MFA_RL_USER_DAILY_MAX: int = 30


class UserSourceSettings(SogoSchema):
    """
    Schema for an agnostic User Source
    """

    subparent = "USER_SOURCE"
    is_duplicable = True
    is_uid = "US_UID"
    dependencies = {
        "US_LDAP_HOSTNAME": ("US_TYPE", "ldap"),
        "US_LDAP_PORT": ("US_TYPE", "ldap"),
        "US_LDAP_ENCRYPTION": ("US_TYPE", "ldap"),
        "US_LDAP_CHECK_CERT": ("US_TYPE", "ldap"),
        "US_LDAP_CA_PATH": ("US_TYPE", "ldap"),
        "US_LDAP_BIND_DN": ("US_TYPE", "ldap"),
        "US_LDAP_BIND_DN_PWD": ("US_TYPE", "ldap"),
        "US_LDAP_BASE_DN": ("US_TYPE", "ldap"),
        "US_LDAP_BASE_DN_USE_TLD": ("US_TYPE", "ldap"),
        "US_LDAP_ID": ("US_TYPE", "ldap"),
        "US_LDAP_SCOPE": ("US_TYPE", "ldap"),
        "US_LDAP_PWD_POLICY": ("US_TYPE", "ldap"),
        "US_LDAP_PWD_UPDATE_SAMBA": ("US_TYPE", "ldap"),
        "US_LDAP_QUERY_TIMEOUT": ("US_TYPE", "ldap"),
        "US_LDAP_BIND_AS_USER": ("US_TYPE", "ldap"),
        "US_LDAP_BIND_FIELD": ("US_TYPE", "ldap"),
        "US_LDAP_ATTR_FIELD": ("US_TYPE", "ldap"),
        "US_LDAP_GROUP_CLASS": ("US_TYPE", "ldap"),

        "US_DB_TYPE": ("US_TYPE", "db"),
        "US_DB_NAME": ("US_TYPE", "db"),
        "US_DB_TABLE": ("US_TYPE", "db"),
        "US_DB_USER": ("US_TYPE", "db"),
        "US_DB_PASS": ("US_TYPE", "db"),
        "US_DB_HOST": ("US_TYPE", "db"),
        "US_DB_PORT": ("US_TYPE", "db"),
        "US_DB_ENCRYPTION": ("US_TYPE", "db"),
        "US_DB_CHECK_CERT": ("US_DB_ENCRYPTION", True),
        "US_DB_CA_PATH": ("US_DB_ENCRYPTION", True),
        "US_DB_ENCODING": ("US_TYPE", "db"),
        "US_DB_FIELD_PWD": ("US_TYPE", "db"),
        "US_DB_PREPEND_PWD_SCHEME": ("US_TYPE", "db"),
        "US_DB_PWD_POLICY": ("US_CAN_AUTH", True),
        "US_DB_PWD_LEN_MIN": ("US_DB_PWD_POLICY", True),
        "US_DB_PWD_LEN_MAX": ("US_DB_PWD_POLICY", True),
        "US_DB_PWD_UPPERCASE_MIN": ("US_DB_PWD_POLICY", True),
        "US_DB_PWD_LOWERCASE_MIN": ("US_DB_PWD_POLICY", True),
        "US_DB_PWD_DIGITS_MIN": ("US_DB_PWD_POLICY", True),
        "US_DB_PWD_SPECIAL_MIN": ("US_DB_PWD_POLICY", True),
        "US_DB_PWD_SPECIAL_ALLOWED": ("US_DB_PWD_POLICY", True),


        "US_PWD_ALGO": ("US_CAN_AUTH", True),
        "US_SIM_KEY_TYPE": ("US_PWD_ALGO", 'sym-aes-128-cbc'),
        "US_SIM_KEY_VALUE": ("US_PWD_ALGO", 'sym-aes-128-cbc'),

        "US_MAIL": ("US_CAN_AUTH", True),
        "US_MAIL_SERVER_LOGIN": ("US_CAN_AUTH", True),
        "US_MAIL_FILTERING_LOGIN": ("US_CAN_AUTH", True),
        "US_MAIL_OUTGOING_LOGIN": ("US_CAN_AUTH", True),

        "US_SEARCH_FIELD": ("US_IS_ADDRESSBOOK", True),
        "US_DISPLAY_NAME": ("US_IS_ADDRESSBOOK", True),
        "US_AUTO_SEARCH": ("US_IS_ADDRESSBOOK", True),
        "US_EXTRA_CONTACT_INFO": ("US_IS_ADDRESSBOOK", True),
        "US_HIDDEN_USER": ("US_IS_ADDRESSBOOK", True),
        "US_HAS_RESOURCE": ("US_IS_ADDRESSBOOK", True),

        "US_RESOURCE_SEARCH": ("US_HAS_RESOURCE", True),
        "US_RESOURCE_MULTIBOOKING": ("US_HAS_RESOURCE", True),
        "US_RESOURCE_EXTRA_INFO": ("US_HAS_RESOURCE", True),
        "US_RESOURCE_KINDS": ("US_HAS_RESOURCE", True),
        "US_RESOURCE_DEFAULT_ACL": ("US_HAS_RESOURCE", True),
    }
    is_required = {"US_LDAP_HOSTNAME", "US_LDAP_BIND_DN", "US_LDAP_BIND_DN_PWD",
                   "US_LDAP_BASE_DN", "US_LDAP_ID",
                   "US_DB_TYPE", "US_DB_NAME", "US_DB_TABLE", "US_DB_USER", "US_DB_PASS", "US_DB_HOST"}

    is_secret = {"US_LDAP_BIND_DN_PWD",}
    is_needed_by_ui = {"US_DB_PWD_POLICY", "US_DB_PWD_LEN_MIN",
                    "US_DB_PWD_LEN_MAX", "US_DB_PWD_UPPERCASE_MIN",
                    "US_DB_PWD_LOWERCASE_MIN", "US_DB_PWD_DIGITS_MIN",
                    "US_DB_PWD_SPECIAL_MIN", "US_DB_PWD_SPECIAL_ALLOWED",
                    "US_AUTO_SEARCH"}

    # Every algo check_password knows, plus "<algo>.hex" variants. Case-insensitive (see case_insensitive).
    # Prefer SAFE_PWD_ALGOS: the others are only for legacy databases (a warning is logged).
    PWD_ALGO = PWD_ALGO_CHOICES
    case_insensitive = {"US_PWD_ALGO"}



    US_UID  = fields.String(required=True) #must be unique and cannot be change afterwards
    US_NAME  = fields.String(required=True) #Name of the user source
    US_DESCRIPTION = fields.String() #Description of tise user source
    
    #COMMON PARAM
    US_FIELD_UID = fields.String(dump_default='uid', load_default='uid') #field with the user's login typically 'uid' or 'c_uid' but can be 'email'
    US_FIELD_CN = fields.String(dump_default='cn', load_default='cn') #Field that return the Complete Name of the user, typically 'cn' for ldap or 'c_cn' bor db
    US_MAIL                 = fields.List(fields.String(), required=True, dump_default=['mail']) #Names of the sqldap field with the user's mail/alias
    US_MAIL_SERVER_LOGIN    = fields.String() #sqldap field where to fetch the imap login for a user (default to UIDFieldName for ldap or c_uid for sql)
    US_MAIL_FILTERING_LOGIN = fields.String() #sqldap field where to fetch the sieve login for a user (default to UIDFieldName for ldap or c_uid for sql)
    US_MAIL_OUTGOING_LOGIN  = fields.String() #sqldap field where to fecth the smtp login for a user (default to UIDFieldName for ldap or c_uid for sql)
    US_FILTER = fields.String() #Additional filter for user source query (ex: `"active" == 1`)
    US_IMAP_HOST_FIELDNAME = fields.String() #sqldap field where the imap hostname is stored for a user (LEGACY - DEPRECATED)
    US_SIEVE_HOST_FIELDNAME = fields.String() #sqldap field where the sieve server (host or sieve:// URL) is stored for a user (LEGACY, SOGo 5 SieveHostFieldName)

    US_TYPE = fields.String(required=True, validate=validate.OneOf(('ldap', 'db'))) #Type of the user source

    #LDAP params
    US_LDAP_HOSTNAME = fields.String() #Hostname or ip of the ldap server. Several (replicas, failover in this order): separated by spaces or commas
    US_LDAP_PORT = fields.Integer(load_default=389, dump_default=389, validate=validate.Range(min=1, max=65535))
    US_LDAP_ENCRYPTION = fields.String(load_default="None", dump_default="None", validate=validate.OneOf(cs.SOCK_ENC_LIST))
    US_LDAP_CHECK_CERT = fields.String(load_default=cs.CERT_TRUSTED, dump_default=cs.CERT_TRUSTED, validate=validate.OneOf(cs.CERT_OPTIONS)) #trusted -> check, legacy -> do not set option (libldap/ldap.conf default), none -> no check
    US_LDAP_CA_PATH    = fields.String() #path to the ca cert in case of trusted (replaces the system CAs)
    US_LDAP_BIND_DN      = fields.String() #The bind DN used to authentify against the ldap server
    US_LDAP_BIND_DN_PWD  = fields.String() #The password for the bindDN
    US_LDAP_BASE_DN    = fields.String() #Example: 'dc=example,dc=com'
    US_LDAP_BASE_DN_USE_TLD = fields.Boolean(dump_default=True, load_default=True) #When using the wildcard %d in the base DN, tell if the TLD (Top Level Domain)
                                                    #E.g. US_LDAP_BASE_DN="ou=%d,dc=example,dc=org", for user sogo@sogo.nu
                                                    #US_LDAP_BASE_DN_USE_TLD=True -> BASE_DN="ou=sogo.nu,dc=example,dc=org"
                                                    #US_LDAP_BASE_DN_USE_TLD=False -> BASE_DN="ou=sogo,dc=example,dc=org"
    US_LDAP_ID         = fields.String(dump_default='uid', load_default='uid') #Field the start the DN
    US_LDAP_SCOPE      = fields.String(dump_default=cs.LDAP_SCOPE_SUB, load_default=cs.LDAP_SCOPE_SUB,
                                       validate=validate.OneOf((cs.LDAP_SCOPE_BASE, cs.LDAP_SCOPE_ONE, cs.LDAP_SCOPE_SUB)))
    US_LDAP_PWD_POLICY = fields.Boolean(dump_default=False, load_default=False) # set to true if ldap has passwpord policy https://datatracker.ietf.org/doc/html/rfc3062
    US_LDAP_PWD_UPDATE_SAMBA  = fields.Boolean(dump_default=False, load_default=False) # Also update samba password when changing password
    US_LDAP_QUERY_TIMEOUT = fields.Integer(dump_default=0, load_default=0, validate=validate.Range(min=0)) #Used as parameter by ldap query method. 0 means no limit
    US_LDAP_BIND_AS_USER = fields.Boolean(load_default=False, dump_default=False) #Use user's DN to make bind before search query instead of US_LDAP_BIND_DN
    US_LDAP_BIND_FIELD   = fields.List(fields.String())  #Info to fetch the correct DN of a user
    US_LDAP_ATTR_FIELD = fields.List(fields.String(), load_default=['*'], dump_default=['*']) #Attributes fetch during ldap search queries
    US_LDAP_GROUP_CLASS  = fields.List(fields.String(), load_default=['group', 'groupOfNames', 'groupOfUniqueNames', 'posixGroup'],
                                                     dump_default=['group', 'groupOfNames', 'groupOfUniqueNames', 'posixGroup'])
    #DB PARAM
    US_DB_TYPE = fields.String(validate=validate.OneOf(("mysql", "postgresql")))
    US_DB_NAME = fields.String() #Name of the database
    US_DB_TABLE = fields.String() #Name of the table
    US_DB_USER = fields.String()
    US_DB_PASS = fields.String()
    US_DB_HOST = fields.String()
    US_DB_PORT = fields.Integer()
    US_DB_ENCRYPTION = fields.Boolean(load_default=False, dump_default=False) #Require TLS. False: TLS used only if the server offers it, never verified
    US_DB_CHECK_CERT = fields.String(load_default=cs.CERT_TRUSTED, dump_default=cs.CERT_TRUSTED, validate=validate.OneOf(cs.CERT_OPTIONS)) #trusted -> check cert and hostname, legacy/none -> no check
    US_DB_CA_PATH    = fields.String() #path to the ca cert in case of trusted (postgresql: replaces the system CAs, mysql: added to them)
    US_DB_ENCODING = fields.String(dump_default='utf8', load_default='utf8')
    US_DB_FIELD_PWD            = fields.String(dump_default='c_password', load_default='c_password') # Name of the column with the user password
    US_DB_PREPEND_PWD_SCHEME = fields.Boolean(load_default=False, dump_default=False) #IS the password stored in the db with the shceme like this '{scheme)encryptedValue'
    US_DB_PWD_POLICY       = fields.Boolean(load_default=False, dump_default=False) #Policies on password
    US_DB_PWD_LEN_MIN = fields.Integer(load_default=4, dump_default=4,validate=validate.Range(min=1)) #Minimum lenght of password
    US_DB_PWD_LEN_MAX = fields.Integer(load_default=0, dump_default=0,validate=validate.Range(min=0)) #Maximum lenght of password, 0 means no limit
    US_DB_PWD_UPPERCASE_MIN = fields.Integer(load_default=-1, dump_default=-1,validate=validate.Range(min=-1)) #Minimum number of uppercase letters, 0 means not allowed, -1 means not needed but allowed
    US_DB_PWD_LOWERCASE_MIN = fields.Integer(load_default=-1, dump_default=-1,validate=validate.Range(min=-1)) #Minimum number of lowercase letters, 0 means not allowed, -1 means not needed but allowed
    US_DB_PWD_DIGITS_MIN     = fields.Integer(load_default=-1, dump_default=-1,validate=validate.Range(min=-1)) #Minimum number of digits, 0 means not allowed, -1 means not needed but allowed
    US_DB_PWD_SPECIAL_MIN   = fields.Integer(load_default=-1, dump_default=-1,validate=validate.Range(min=-1)) #Minimum number of special char, 0 means not allowed, -1 means not needed but allowed
    US_DB_PWD_SPECIAL_ALLOWED = fields.String(load_default=r'%$&*(){}[]!?\/@#.,:;+=<>-_', dump_default=r'%$&*(){}[]!?\/@#.,:;+=<>-_') #String that contains allowed special character

    #MApping contact info
    US_MAPPING = fields.Dict() #TODO map sqldap field to Vcard field

    
    #Auth
    US_CAN_AUTH   = fields.Boolean(required=True) #The users in this US can authenticate
    US_PWD_ALGO   = fields.String(validate=validate.OneOf(PWD_ALGO)) #Algo used to encrypt the user password for login (sql) and when changing password (sql and ldap without password policy or AD)
    US_SIM_KEY_TYPE  = fields.String(validate=validate.OneOf(('path', 'env', 'plain')))
    US_SIM_KEY_VALUE = fields.String()


    US_FIELD_KIND = fields.String() #sqldap field holding the kind of the entry (see US_RESOURCE_KINDS)
    US_MODULE_ACCESS = fields.Dict(fields.String(validate=validate.OneOf(('Calendar', 'Mail', 'Contact'))),
                                   fields.Dict(fields.String(), fields.String()))
                                   # Who may use a module (allow logic, as SOGo 5 ModulesConstraints). E.g. {"Calendar": {"ou": "employees"}}:
                                   # only users whose sqldap field ou is "employees" have Calendar. A module needs all its constraints to match;
                                   # one value of a multi-valued field is enough; case insensitive, * and ? wildcards. Modules not listed are allowed.

    #Seach/autocompletion
    US_IS_ADDRESSBOOK = fields.Boolean(required=True) #This US is shown for autocompletion and shared address book
    US_DISPLAY_NAME   = fields.String() #Human readable name of this US. If not set. Fallback to US_NAME if not set
    US_SEARCH_FIELD = fields.List(fields.String()) #Array of sqldap field used for autocompletion/search of user
    US_AUTO_SEARCH    = fields.Boolean(load_default=False, dump_default=False) #Auto return all users of the US whitout typing any char in the search bar.
    US_EXTRA_CONTACT_INFO = fields.String() #TODO add moreflexibility and let the admin tell how it should be shown? sqladp field to show when doing autocompletion (will be "cn <extra> mail")
    US_HIDDEN_USER = fields.List(fields.String()) #List of user's uid to never show to others when searching or autocompletion ex: noreply@sogo.nu
    US_DOMAIN_PARTITION = fields.Integer(load_default=0, dump_default=0) #0 -> everyone can see everyone
                                                                         #1 -> user can only see user with the same mail's domain
                                                                         #-1 -> nobody can see anyone except the domains on US_DOMAIN_VISIBLE
    US_DOMAIN_VISIBLE = fields.List(fields.String()) #If US_DOMAIN_PARTITION == 1, add mail domains that will still be see by all users
                                                     #If US_DOMAIN_PARTITION == -1, add mail domains that will still be see by all users
                                                     #If US_DOMAIN_PARTITION == 0, no effect
    US_DOMAIN_NOT_VISIBLE = fields.List(fields.String()) #If US_DOMAIN_PARTITION == 1, no effects
                                                         #If US_DOMAIN_PARTITION == -1, no effect
                                                         #If US_DOMAIN_PARTITION == 0, domains that will be hidden for everyone
    US_UNIT_FIELD = fields.String() # Name of sqldap field. User with the same value will see themselves

    #Resource
    US_HAS_RESOURCE = fields.Boolean(load_default=False, dump_default=False) #Does this user source has resources. False: nothing about resources is checked
    #Values of US_FIELD_KIND meaning "resource" (case insensitive). LDAP entries with objectClass calendarResource are resources too.
    US_RESOURCE_KINDS = fields.List(fields.String(), load_default=lambda: list(DEFAULT_RESOURCE_KINDS),
                                    dump_default=lambda: list(DEFAULT_RESOURCE_KINDS))
    #Share level given to every user on the personal calendar of a resource, when this calendar is created (first booking).
    #Seeing the calendar (any level but none) is what allows booking the resource. Changing it does not touch existing calendars.
    US_RESOURCE_DEFAULT_ACL = fields.String(load_default="view-date-time", dump_default="view-date-time",
                                            validate=validate.OneOf(("none", "view-date-time", "view-all")))
    US_RESOURCE_SEARCH = fields.List(fields.String()) #Array of sqldap field used for autocompletion/search of resource
    US_RESOURCE_MULTIBOOKING = fields.String() #sqldap field where to check how much time a resource can be booked simultaneously
    US_RESOURCE_EXTRA_INFO = fields.String() #TODO add moreflexibility and let the admin tell how it should be shwon? sqladp field to show when doing autocompletion (will be "cn <extra> mail")

    CA_PATH_FIELDS = ("US_LDAP_CA_PATH", "US_DB_CA_PATH")

    @validates(*CA_PATH_FIELDS)
    def validate_ca_path(self, value: str, data_key: str) -> None:
        """
        If ca path is provided, check this is a readable file.
        """
        check_ca_file(value, data_key)

    @validates_schema
    def validate_resource_addressbook(self, data: dict, **kwargs: Any) -> None:
        """
        Resources are found with the address book search and its visibility rules: a user source
        can't have resources if it is not an address book.

        :raises ValidationError: if US_HAS_RESOURCE is True and US_IS_ADDRESSBOOK is False
        """
        if data.get("US_HAS_RESOURCE", False) and not data.get("US_IS_ADDRESSBOOK", False):
            raise ValidationError({"US_HAS_RESOURCE": ["US_HAS_RESOURCE needs US_IS_ADDRESSBOOK"]})

    @post_load
    def normalize_path(self, data: dict, **kwargs: Any) -> dict:
        """
        Convert path value to absolute path
        """
        return normalize_ca_paths(data, self.CA_PATH_FIELDS)

    @post_load
    def warn_unsafe_pwd_algo(self, data: dict, **kwargs: Any) -> dict:
        """
        Log a warning when the password algorithm is only acceptable for a legacy database.
        """
        if weakness := get_pwd_algo_weakness(data.get("US_PWD_ALGO", "")):
            logger.warning("User source %s: US_PWD_ALGO %s is not safe (%s). Keep it only for an existing "
                           "database; for new passwords prefer argon2id, blf-crypt or sha512-crypt.",
                           data.get("US_UID", "?"), data["US_PWD_ALGO"], weakness)
        return data

class UserSourceSettingsObj(SettingsObj):
    """
    Obj with the fields of schema UserSourceSettings as attributes with the proper type.
    """

    US_UID: str = ""
    US_NAME: str = ""
    US_DESCRIPTION: str = ""
    US_TYPE: str = ""

    US_LDAP_HOSTNAME: str = ""
    US_LDAP_PORT: int = 389
    US_LDAP_ENCRYPTION: str = "None"
    US_LDAP_CHECK_CERT: str = cs.CERT_TRUSTED
    US_LDAP_CA_PATH: str = ""
    US_LDAP_BIND_DN: str = ""
    US_LDAP_BIND_DN_PWD: str = ""
    US_LDAP_BASE_DN: str = ""
    US_LDAP_BASE_DN_USE_TLD: bool = True
    US_LDAP_ID: str = "uid"
    US_LDAP_SCOPE: str = cs.LDAP_SCOPE_SUB
    US_LDAP_PWD_POLICY: bool = False
    US_LDAP_PWD_UPDATE_SAMBA: bool = False
    US_LDAP_QUERY_TIMEOUT: int = 0
    US_LDAP_BIND_AS_USER: bool = False
    US_LDAP_BIND_FIELD: list[str] = []
    US_LDAP_ATTR_FIELD: list[str] = ['*']
    US_LDAP_GROUP_CLASS: list[str] = ['group', 'groupOfNames', 'groupOfUniqueNames', 'posixGroup']

    US_FIELD_UID: str = 'uid'
    US_FIELD_CN: str = 'cn'
    US_MAPPING: dict = {}
    US_CAN_AUTH: bool = False
    US_PWD_ALGO: str = ""
    US_SIM_KEY_TYPE: str = ""
    US_SIM_KEY_VALUE: str = ""

    US_DB_TYPE: str = "postgresql"
    US_DB_NAME: str = ""
    US_DB_TABLE: str = ""
    US_DB_USER: str = ""
    US_DB_PASS: str = ""
    US_DB_HOST: str = ""
    US_DB_PORT: int = 5432
    US_DB_ENCRYPTION: bool = False
    US_DB_CHECK_CERT: str = cs.CERT_TRUSTED
    US_DB_CA_PATH: str = ""
    US_DB_ENCODING: str = 'utf8'
    US_DB_FIELD_PWD: str = 'c_password'
    US_DB_PREPEND_PWD_SCHEME: bool = False
    US_DB_PWD_POLICY: bool = False
    US_DB_PWD_LEN_MIN: int = 4
    US_DB_PWD_LEN_MAX: int = 0
    US_DB_PWD_UPPERCASE_MIN: int = -1
    US_DB_PWD_LOWERCASE_MIN: int = -1
    US_DB_PWD_DIGITS_MIN: int = -1
    US_DB_PWD_SPECIAL_MIN: int = -1
    US_DB_PWD_SPECIAL_ALLOWED: str = r"%$&*(){}[]!?\/@#.,:;+=<>-_"

    US_MAIL: list[str] = ['mail']
    US_MAIL_SERVER_LOGIN: str = ""
    US_MAIL_FILTERING_LOGIN: str = ""
    US_MAIL_OUTGOING_LOGIN: str = ""
    US_IMAP_HOST_FIELDNAME: str = ""
    US_SIEVE_HOST_FIELDNAME: str = ""
    US_MODULE_ACCESS: dict[str, dict] = {}
    US_FILTER: str = ""
    US_FIELD_KIND: str = ""

    US_IS_ADDRESSBOOK: bool = False
    US_SEARCH_FIELD: list[str] = []
    US_DISPLAY_NAME: str = ""
    US_AUTO_SEARCH: bool = False
    US_EXTRA_CONTACT_INFO: str = ""
    US_HIDDEN_USER: list[str] = []
    US_DOMAIN_PARTITION: int = 0
    US_DOMAIN_VISIBLE: list[str] = []
    US_DOMAIN_NOT_VISIBLE: list[str] = []
    US_UNIT_FIELD: str = ""

    US_HAS_RESOURCE: bool = False
    US_RESOURCE_SEARCH: list[str] = []
    US_RESOURCE_MULTIBOOKING: str = ""
    US_RESOURCE_EXTRA_INFO: str = ""
    US_RESOURCE_KINDS: list[str] = list(DEFAULT_RESOURCE_KINDS)
    US_RESOURCE_DEFAULT_ACL: str = "view-date-time"

    def get_user_source_settings(self, type_us:str) -> dict:
        """
        Returns the parameters needed for the user source's client class init

        :param type_us: Type of the user source, must matcv US_TYPE possible value.
        :type type_us: str
        :return: The dictonnary ready to be passes as kwargs to the class init
        :rtype: dict
        """

        us_filter: Condition|None = None
        if self.US_FILTER:
            us_filter = string_filter_to_conditions(self.US_FILTER)

        if type_us == "ldap":
            #Must match ClientLdap __init__ param
            return {
                    "ldap_host": self.US_LDAP_HOSTNAME,
                    "ldap_port": self.US_LDAP_PORT,
                    "ldap_enc": self.US_LDAP_ENCRYPTION,
                    "ldap_bind_dn": self.US_LDAP_BIND_DN,
                    "ldap_bind_pwd": self.US_LDAP_BIND_DN_PWD,
                    "ldap_base_dn": self.US_LDAP_BASE_DN,
                    "ldap_scope": self.US_LDAP_SCOPE,
                    "ldap_uid": self.US_FIELD_UID,
                    "ldap_id": self.US_LDAP_ID,
                    "ldap_cn": self.US_FIELD_CN,
                    "ldap_mails": self.US_MAIL,
                    "ldap_bind_fields": self.US_LDAP_BIND_FIELD,
                    "ldap_bind_as_user": self.US_LDAP_BIND_AS_USER,
                    "ldap_pwd_policy": self.US_LDAP_PWD_POLICY,
                    "ldap_filter": us_filter,
                    "ldap_check_cert": self.US_LDAP_CHECK_CERT,
                    "ldap_ca_path": self.US_LDAP_CA_PATH,
                    # self.US_LDAP_PWD_UPDATE_SAMBA,
                    # self.US_LDAP_QUERY_TIMEOUT,
                    # self.US_LDAP_ATTR_FIELD,
                    # self.US_LDAP_GROUP_CLASS
                }
        elif type_us == "db":
            return {
                "db_type": self.US_DB_TYPE,
                "db_param": {
                    "db_name": self.US_DB_NAME,
                    "db_user": self.US_DB_USER,
                    "db_pwd":  self.US_DB_PASS,
                    "db_host": self.US_DB_HOST,
                    "db_port": self.US_DB_PORT,
                    "db_ssl":  self.US_DB_ENCRYPTION,
                    "db_check_cert": self.US_DB_CHECK_CERT,
                    "db_ca_path": self.US_DB_CA_PATH,
                    "db_enc":  self.US_DB_ENCODING
                },
                "db_table": self.US_DB_TABLE,
                "db_uid": self.US_FIELD_UID,
                "db_mails": self.US_MAIL,
                "db_cn": self.US_FIELD_CN,
                "db_pwd": self.US_DB_FIELD_PWD,
                "db_ou": self.US_UNIT_FIELD,
                "db_pwd_algo":  self.US_PWD_ALGO,
                "db_sim_key_type": self.US_SIM_KEY_TYPE,
                "db_sim_key_value": self.US_SIM_KEY_VALUE,
                "db_filter": us_filter,
                "db_search": self.US_SEARCH_FIELD,
                # Fields read in the records: the cached table columns are checked against them
                "db_extra_fields": [field for field in (self.US_FIELD_KIND, self.US_RESOURCE_MULTIBOOKING,
                                                        self.US_RESOURCE_EXTRA_INFO) if field]
            }
        else:
            raise AggravatedException(err.ERROR_CONFIG_WRONG_US_SERVER.m, err.ERROR_CONFIG_WRONG_US_SERVER)


class UserModuleSettings(SogoSchema):
    """
    Schema for an User module and action
    """

    subparent = "USER_MODULE_SETTINGS"
    dependencies = {
        "SOGO_D_IDENTITIES_CUSTOM_FROM_ENABLED": ("SOGO_D_IDENTITIES_ENABLED", True),
        "SOGO_D_IDENTITIES_CUSTOM_NAME_ENABLED": ("SOGO_D_IDENTITIES_ENABLED", True),
        "SOGO_D_IDENTITIES_CUSTOM_REPLY_TO_ENABLED": ("SOGO_D_IDENTITIES_ENABLED", True),

        "SOGO_D_MAIL_JUNK_MAIL_SPAM": ("SOGO_D_MAIL_JUNK_SETTINGS", "mail"),
        "SOGO_D_MAIL_JUNK_MAIL_HAM": ("SOGO_D_MAIL_JUNK_SETTINGS", "mail")
    }
    is_secret = set()
    is_needed_by_ui = {"SOGO_D_MODULE_ACCESS", "SOGO_D_FOLDER_DISABLE_EXPORT",
                       "SOGO_D_FOLDER_DISABLE_SHARING", "SOGO_D_FOLDER_DISABLE_SHARING_ANY_AUTH",
                       "SOGO_D_AUTOCOMPLETION_MIN_LEN", "SOGO_D_IDENTITIES_ENABLED",
                       "SOGO_D_IDENTITIES_CUSTOM_FROM_ENABLED", "SOGO_D_IDENTITIES_CUSTOM_NAME_ENABLED",
                       "SOGO_D_IDENTITIES_CUSTOM_REPLY_TO_ENABLED", "SOGO_D_ALLOW_EXT_MAIL_ACCOUNT", "SOGO_D_ALLOW_EXT_AVATAR",
                       "SOGO_D_CLIENT_CONFIG_ENABLED"}

    SOGO_D_MODULE_ACCESS = fields.List(fields.String(), validate=validate.ContainsOnly(('mail', 'calendar', 'contact')),
                                    load_default=['mail', 'calendar', 'contact'],
                                    dump_default=['mail', 'calendar', 'contact'])
    SOGO_D_EAS_ACCESS = fields.Boolean(load_default=False, dump_default=False) #Allow user to access their data with EAS
    SOGO_D_CLIENT_CONFIG_ENABLED = fields.Boolean(load_default=True, dump_default=True) #Configure the clients of the users (profiles, DAVx5 link, autoconfig, Autodiscover)

    #Folder settings
    SOGO_D_FOLDER_DISABLE_EXPORT           = fields.List(fields.String(), load_default=['mail', 'calendar', 'contact'],
                                                         dump_default=['mail', 'calendar', 'contact'],
                                                         validate=validate.ContainsOnly(('mail', 'calendar', 'contact'))) #Disable or not folder export
    SOGO_D_FOLDER_DISABLE_SHARING          = fields.List(fields.String(), load_default=['mail', 'calendar', 'contact'],
                                                         dump_default=['mail', 'calendar', 'contact'],
                                                         validate=validate.ContainsOnly(('mail', 'calendar', 'contact'))) #Disable or not folder sharing
    SOGO_D_FOLDER_DISABLE_SHARING_ANY_AUTH = fields.List(fields.String(), load_default=['mail', 'calendar', 'contact'],
                                                         dump_default=['mail', 'calendar', 'contact'],
                                                         validate=validate.ContainsOnly(('mail', 'calendar', 'contact'))) #Disable or not folder sharing to any authenticated user from the domain
    
    SOGO_D_AUTOCOMPLETION_MIN_LEN          = fields.Integer(load_default=3, dump_default=3, validate=validate.Range(min=2)) #Number of chars needed to trigger the autocompletion search. At 3 it will trigger for the third char.
                                                                                                                            #TODO make sure that the front wait for a bit before doing the search, like waiting for the user to have ending its typing
    SOGO_D_AUTOCOMPLETION_LIMIT            = fields.Integer(load_default=25, dump_default=25, validate=validate.Range(min=1, max=100)) #Max number of suggestions returned by each autocompletion source: personal contacts, lists, global address books (all user sources together)
    #SOGO_D_API_MAX_REQUEST: max api request a user can make during SOGO_D_API_MAX_REQUEST_INTERVAL second. If limit is reach, it will be block for
    #SOGO_D_API_MAX_REQUEST_BLOCK_INTERVAL seconds. SOGO_D_API_MAX_REQUEST = 0 disable any checking.
    #Beware that a user can make many request naturally, only used to block bot/ddos with value of ~100
    SOGO_D_API_MAX_REQUEST                = fields.Integer(load_default=0, dump_default=0, validate=validate.Range(min=0))
    SOGO_D_API_MAX_REQUEST_INTERVAL       = fields.Integer(load_default=30, dump_default=30, validate=validate.Range(min=10))
    SOGO_D_API_MAX_REQUEST_BLOCK_INTERVAL = fields.Integer(load_default=300, dump_default=300, validate=validate.Range(min=5))


    #Identities
    SOGO_D_IDENTITIES_ENABLED = fields.Boolean(load_default=False, dump_default=False) #Allow users to create identities for their main imap account
    SOGO_D_IDENTITIES_CUSTOM_FROM_ENABLED = fields.Boolean(load_default=False, dump_default=False) #Allow users to have custom "from" email in their identities
    SOGO_D_IDENTITIES_CUSTOM_NAME_ENABLED = fields.Boolean(load_default=False, dump_default=False) #Allow users to have custom name  in their identities
    SOGO_D_IDENTITIES_CUSTOM_REPLY_TO_ENABLED = fields.Boolean(load_default=False, dump_default=False) #Allow users to have custom reply-to email in their identities
    SOGO_D_ALLOW_EXT_MAIL_ACCOUNT = fields.Boolean(load_default=False, dump_default=False) #Allow users to add external mail accounts
    SOGO_D_SIGNATURE_SIZE_LIMIT = fields.Integer(load_default=200, dump_default=200, validate=validate.Range(min=0)) #Max size of a signature in KB (kilobytes). 0 means no limit. Default: 200 KB

    #Webmail
    SOGO_D_ALLOW_EXT_AVATAR = fields.Boolean(load_default=True, dump_default=True) #Allow users to load external avatar

    SOGO_D_MAIL_JUNK_SETTINGS = fields.String(validate=validate.OneOf(('None', 'mail'))) #Define a behavior when users set a mail as junk or not junk
    SOGO_D_MAIL_JUNK_MAIL_SPAM = fields.Email() #When set as junk, the og mail is sent to this address
    SOGO_D_MAIL_JUNK_MAIL_HAM = fields.Email() #When set as not junk, the og mail is sent to this address

class UserModuleSettingsObj(SettingsObj):
    """
    Obj with the fields of schema UserModuleSettings as attributes with the proper type.
    """

    SOGO_D_MODULE_ACCESS: list[str] = ['mail', 'calendar', 'contact']
    SOGO_D_EAS_ACCESS: bool = False
    SOGO_D_CLIENT_CONFIG_ENABLED: bool = True
    SOGO_D_FOLDER_DISABLE_EXPORT: list[str] = ['mail', 'calendar', 'contact']
    SOGO_D_FOLDER_DISABLE_SHARING: list[str] = ['mail', 'calendar', 'contact']
    SOGO_D_FOLDER_DISABLE_SHARING_ANY_AUTH: list[str] = ['mail', 'calendar', 'contact']
    SOGO_D_AUTOCOMPLETION_MIN_LEN: int = 3
    SOGO_D_AUTOCOMPLETION_LIMIT: int = 25
    SOGO_D_API_MAX_REQUEST: int = 0
    SOGO_D_API_MAX_REQUEST_INTERVAL: int = 30
    SOGO_D_API_MAX_REQUEST_BLOCK_INTERVAL: int = 300
    SOGO_D_IDENTITIES_ENABLED: bool = False
    SOGO_D_IDENTITIES_CUSTOM_FROM_ENABLED: bool = False
    SOGO_D_IDENTITIES_CUSTOM_NAME_ENABLED: bool = False
    SOGO_D_IDENTITIES_CUSTOM_REPLY_TO_ENABLED: bool = False
    SOGO_D_ALLOW_EXT_MAIL_ACCOUNT: bool = False
    SOGO_D_SIGNATURE_SIZE_LIMIT: int = 200
    SOGO_D_ALLOW_EXT_AVATAR: bool = True
    SOGO_D_MAIL_JUNK_SETTINGS: str = ""
    SOGO_D_MAIL_JUNK_MAIL_SPAM: str = ""
    SOGO_D_MAIL_JUNK_MAIL_HAM: str = ""


class MailSettings(SogoSchema):
    """
    Schema for mail settings
    """

    subparent = "MAIL_SETTINGS"
    dependencies = {
        "SOGO_D_IMAP_SERVER": ("SOGO_D_MAIL_SERVER_TYPE", "imap"),
        "SOGO_D_IMAP_SERVER_PUBLIC": ("SOGO_D_MAIL_SERVER_TYPE", "imap"),
        "SOGO_D_IMAP_PORT_PUBLIC": ("SOGO_D_MAIL_SERVER_TYPE", "imap"),
        "SOGO_D_IMAP_ENCRYPTION_PUBLIC": ("SOGO_D_MAIL_SERVER_TYPE", "imap"),
        "SOGO_D_IMAP_PORT": ("SOGO_D_MAIL_SERVER_TYPE", "imap"),
        "SOGO_D_IMAP_ENCRYPTION": ("SOGO_D_MAIL_SERVER_TYPE", "imap"),
        "SOGO_D_IMAP_AUTH_MECH": ("SOGO_D_MAIL_SERVER_TYPE", "imap"),
        "SOGO_D_IMAP_CHECK_CERT": ("SOGO_D_MAIL_SERVER_TYPE", "imap"),
        "SOGO_D_IMAP_CA_PATH": ("SOGO_D_MAIL_SERVER_TYPE", "imap"),
        "SOGO_D_IMAP_GROUP_PREFIX": ("SOGO_D_MAIL_SERVER_TYPE", "imap"),
        "SOGO_D_IMAP_TIMEOUT": ("SOGO_D_MAIL_SERVER_TYPE", "imap"),

        "SOGO_D_MAIL_FILTERING_TYPE": ("SOGO_D_MAIL_FILTERING_ENABLED", True),
        "SOGO_D_SIEVE_SERVER": ("SOGO_D_MAIL_FILTERING_TYPE", "sieve"),
        "SOGO_D_SIEVE_PORT": ("SOGO_D_MAIL_FILTERING_TYPE", "sieve"),
        "SOGO_D_SIEVE_ENCRYPTION": ("SOGO_D_MAIL_FILTERING_TYPE", "sieve"),
        "SOGO_D_SIEVE_AUTH_MECH": ("SOGO_D_MAIL_FILTERING_TYPE", "sieve"),
        "SOGO_D_SIEVE_CHECK_CERT": ("SOGO_D_MAIL_FILTERING_TYPE", "sieve"),
        "SOGO_D_SIEVE_CA_PATH": ("SOGO_D_MAIL_FILTERING_TYPE", "sieve"),
        "SOGO_D_SIEVE_FOLDER_ENCODING": ("SOGO_D_MAIL_FILTERING_TYPE", "sieve"),
        "SOGO_D_SIEVE_HEADER": ("SOGO_D_MAIL_FILTERING_TYPE", "sieve"),
        "SOGO_D_SIEVE_FOOTER": ("SOGO_D_MAIL_FILTERING_TYPE", "sieve"),
        "SOGO_D_SIEVE_FIRST_FILTER": ("SOGO_D_MAIL_FILTERING_TYPE", "sieve"),
        "SOGO_D_VACATION_ENABLED": ("SOGO_D_MAIL_FILTERING_TYPE", "sieve"),
        "SOGO_D_VACATION_ALLOW_RESPONSE_ALWAYS": ("SOGO_D_MAIL_FILTERING_TYPE", "sieve"),
        "SOGO_D_VACATION_TEMPLATE_SUBJECT": ("SOGO_D_VACATION_ENABLED", True),
        "SOGO_D_VACATION_TEMPLATE_TEXT": ("SOGO_D_VACATION_ENABLED", True),
        "SOGO_D_FORWARD_ENABLED": ("SOGO_D_MAIL_FILTERING_TYPE", "sieve"),
        "SOGO_D_FORWARD_SCOPE": ("SOGO_D_FORWARD_ENABLED", True),
        "SOGO_D_FORWARD_WHITELIST": ("SOGO_D_FORWARD_ENABLED", True),
        "SOGO_D_FORWARD_BLACKLIST": ("SOGO_D_FORWARD_ENABLED", True),
        "SOGO_D_NOTIFY_ENABLED": ("SOGO_D_MAIL_FILTERING_TYPE", "sieve"),
        "SOGO_D_NOTIFY_SCOPE": ("SOGO_D_NOTIFY_ENABLED", True),
        "SOGO_D_NOTIFY_WHITELIST": ("SOGO_D_NOTIFY_ENABLED", True),
        "SOGO_D_NOTIFY_BLACKLIST": ("SOGO_D_NOTIFY_ENABLED", True),

        "SOGO_D_SMTP_SERVER": ("SOGO_D_MAIL_OUTGOING_TYPE", "smtp"),
        "SOGO_D_SMTP_SERVER_PUBLIC": ("SOGO_D_MAIL_OUTGOING_TYPE", "smtp"),
        "SOGO_D_SMTP_PORT_PUBLIC": ("SOGO_D_MAIL_OUTGOING_TYPE", "smtp"),
        "SOGO_D_SMTP_ENCRYPTION_PUBLIC": ("SOGO_D_MAIL_OUTGOING_TYPE", "smtp"),
        "SOGO_D_SMTP_PORT": ("SOGO_D_MAIL_OUTGOING_TYPE", "smtp"),
        "SOGO_D_SMTP_ENCRYPTION": ("SOGO_D_MAIL_OUTGOING_TYPE", "smtp"),
        "SOGO_D_SMTP_AUTH_MECH": ("SOGO_D_MAIL_OUTGOING_TYPE", "smtp"),
        "SOGO_D_SMTP_CHECK_CERT": ("SOGO_D_MAIL_OUTGOING_TYPE", "smtp"),
        "SOGO_D_SMTP_CA_PATH": ("SOGO_D_MAIL_OUTGOING_TYPE", "smtp"),
        "SOGO_D_SMTP_TIMEOUT": ("SOGO_D_MAIL_OUTGOING_TYPE", "smtp"),
        "SOGO_D_SMTP_MASTER_ENABLED": ("SOGO_D_MAIL_OUTGOING_TYPE", "smtp"),
        "SOGO_D_SMTP_MASTER_LOGIN": ("SOGO_D_SMTP_MASTER_ENABLED", True),
        "SOGO_D_SMTP_MASTER_PWD": ("SOGO_D_SMTP_MASTER_ENABLED", True),

    }
    is_secret = {"SOGO_D_SMTP_MASTER_PWD",}
    case_insensitive = {"SOGO_D_IMAP_AUTH_MECH", "SOGO_D_SIEVE_AUTH_MECH", "SOGO_D_SMTP_AUTH_MECH"}
    is_needed_by_ui = {"SOGO_D_MAIL_PURGE_ALLOW", "SOGO_D_MAIL_PURGE_MIN_DATE",
                       "SOGO_D_MAIL_FILTERING_ENABLED", "SOGO_D_VACATION_ENABLED",
                       "SOGO_D_VACATION_ALLOW_RESPONSE_ALWAYS", "SOGO_D_FORWARD_ENABLED",
                       "SOGO_D_NOTIFY_ENABLED", "SOGO_D_MAIL_MAX_RECIPIENT", "SOGO_D_MAIL_DRAFT_AUTOSAVE",
                       "SOGO_D_MAIL_SMIME_ENABLED", "SOGO_D_MAIL_PGP_ENABLED"}

    SOGO_D_MAIL_SERVER_TYPE = fields.String(load_default="imap", dump_default="imap", validate=validate.OneOf(('imap',))) #Could be jmap in the future...
    SOGO_D_IMAP_SERVER = fields.String() #Hostname or ip of the imap server
    SOGO_D_IMAP_PORT = fields.Integer(load_default=143, dump_default=143, validate=validate.Range(min=1, max=65535))
    SOGO_D_IMAP_ENCRYPTION = fields.String(load_default="None", dump_default="None", validate=validate.OneOf(cs.SOCK_ENC_LIST))
    # IMAP server as the clients reach it, given in their configuration: none without a host
    SOGO_D_IMAP_SERVER_PUBLIC = fields.String(load_default="", dump_default="")
    SOGO_D_IMAP_PORT_PUBLIC = fields.Integer(load_default=993, dump_default=993, validate=validate.Range(min=1, max=65535))
    SOGO_D_IMAP_ENCRYPTION_PUBLIC = fields.String(load_default="SSL/TLS", dump_default="SSL/TLS", validate=validate.OneOf(cs.SOCK_ENC_LIST))
    SOGO_D_IMAP_AUTH_MECH =  fields.String(load_default="login", dump_default="login", validate=validate.OneOf(('login', 'plain', 'xoauth2')))
    SOGO_D_IMAP_CHECK_CERT = fields.String(load_default=cs.CERT_TRUSTED, dump_default=cs.CERT_TRUSTED, validate=validate.OneOf(cs.CERT_OPTIONS)) #trusted -> check cert and hostname, legacy/none -> no check
    SOGO_D_IMAP_CA_PATH = fields.String() #path to the ca cert in case of trusted (replaces the system CAs)
    SOGO_D_IMAP_GROUP_PREFIX = fields.String(load_default="$", dump_default="$", validate=validate.Length(min=1)) #Prefix of group names in IMAP ACLs (RFC 4314): Dovecot "$", Cyrus "group:"
    SOGO_D_IMAP_TIMEOUT = fields.Integer(load_default=10, dump_default=10, validate=validate.Range(min=1, max=300)) #Seconds to wait for the imap server (connection and each answer)
    SOGO_D_MAIL_INBOX = fields.String(load_default="INBOX", dump_default="INBOX") #Name of the inbox folder, cannot be change by user
    SOGO_D_MAIL_SENT = fields.String(load_default="Sent", dump_default="Sent") #Name of the Sent folder
    SOGO_D_MAIL_DRAFT = fields.String(load_default="Drafts", dump_default="Drafts") #Name of the Draft folder
    SOGO_D_MAIL_TRASH = fields.String(load_default="Trash", dump_default="Trash") #Name of the Trash folder
    SOGO_D_MAIL_JUNK = fields.String(load_default="Junk", dump_default="Junk") #Name of the Junk folder
    SOGO_D_MAIL_TEMPLATE = fields.String(load_default="Templates", dump_default="Templates") #Name of the Templates folder
    SOGO_D_SOFT_EMAIL_QUOTA = fields.Integer(load_default=10000, dump_default=10000, validate=validate.Range(min=1, max=10000)) #Percentage multiplier of the true quota as an integer between 1 (0.01%) and 10000 (100%)
    SOGO_D_MAIL_PURGE_ALLOW     = fields.Boolean(load_default=True, dump_default=True) #Allow user to purger their folder (delete all before a date)
    SOGO_D_MAIL_PURGE_MIN_DATE  = fields.Integer(load_default=0, dump_default=0) #Minimum age in days that a user can purge their mail (0 means they can purge everything)
    SOGO_D_MAIL_DRAFT_AUTOSAVE = fields.Integer(load_default=5, dump_default=5, validate=validate.Range(min=5)) #Time in seconds between 2 autosave of a draft.

    SOGO_D_MAIL_FILTERING_ENABLED = fields.Boolean(load_default=True, dump_default=True) #Allow users to set autoreply sieve rule
    SOGO_D_MAIL_FILTERING_TYPE = fields.String(load_default="sieve", dump_default="sieve", validate=validate.OneOf(('sieve',))) #For sendmail, look at SOGO_S_SENDMAIL
    SOGO_D_SIEVE_SERVER = fields.String() #Hostname or ip of the sieve server
    SOGO_D_SIEVE_PORT = fields.Integer(load_default=4190 , dump_default=4190 , validate=validate.Range(min=1, max=65535))
    SOGO_D_SIEVE_ENCRYPTION = fields.String(load_default="None", dump_default="None", validate=validate.OneOf(cs.SOCK_ENC_LIST))
    SOGO_D_SIEVE_AUTH_MECH =  fields.String(load_default="None", dump_default="None", validate=validate.OneOf(('None', 'plain', 'xoauth2'))) #None: let the server choose the mechanism
    SOGO_D_SIEVE_CHECK_CERT = fields.String(load_default=cs.CERT_TRUSTED, dump_default=cs.CERT_TRUSTED, validate=validate.OneOf(cs.CERT_OPTIONS)) #trusted -> check cert and hostname, legacy/none -> no check
    SOGO_D_SIEVE_CA_PATH = fields.String() #path to the ca cert in case of trusted (replaces the system CAs)
    SOGO_D_SIEVE_FOLDER_ENCODING = fields.String(load_default="utf-7", dump_default="utf-7", validate=validate.OneOf(('utf-7', 'utf-8')))
    # Raw Sieve scripts put before / after the rules of every user (spam rules, global includes...).
    # Their "require" lines are merged into the user script. Only checked structurally on save (check_sieve_syntax),
    # the Sieve server checks commands and extensions on upload. A "stop" in the header skips the user rules.
    SOGO_D_SIEVE_HEADER = fields.String() #Sieve script put before the rules of every user
    SOGO_D_SIEVE_FOOTER = fields.String() #Sieve script put after the rules of every user
    SOGO_D_SIEVE_FIRST_FILTER = fields.String() #Sieve script that will set for new users
    SOGO_D_VACATION_ENABLED = fields.Boolean(load_default=True, dump_default=True) #Allow users to set autoreply sieve rule
    SOGO_D_VACATION_ALLOW_RESPONSE_ALWAYS = fields.Boolean(load_default=False, dump_default=False) #Allow users to set a zero day for vacation message (meaning it always auroreply)
    # Pre-filled in the vacation form while the user has no subject / text of their own: a starting point the user
    # edits freely, never added to the sent message. %{username} is replaced by the user's full name.
    SOGO_D_VACATION_TEMPLATE_SUBJECT = fields.String() #Subject proposed to users for their auto-reply
    SOGO_D_VACATION_TEMPLATE_TEXT = fields.String() #Text proposed to users for their auto-reply
    SOGO_D_FORWARD_ENABLED = fields.Boolean(load_default=True, dump_default=True) #Allow users to set forward sieve rule
    SOGO_D_FORWARD_SCOPE = fields.String(load_default=cs.RECIPIENT_SCOPE_ALL, dump_default=cs.RECIPIENT_SCOPE_ALL, validate=validate.OneOf(cs.RECIPIENT_SCOPES)) #Addresses users can forward to: "all"; "domain" = users they can see (address book user sources, unit / domain partition rules); "user_sources" = any user of the domain user sources, ignoring visibility. Also checked on filter redirect actions
    SOGO_D_FORWARD_WHITELIST = fields.List(fields.String()) #Mail domains (or full addresses) always allowed for forward, whatever SOGO_D_FORWARD_SCOPE
    SOGO_D_FORWARD_BLACKLIST = fields.List(fields.String()) #Mail domains (or full addresses) always refused for forward, wins over the whitelist
    SOGO_D_NOTIFY_ENABLED = fields.Boolean(load_default=True, dump_default=True) #Allow users to set notify sieve rule
    SOGO_D_NOTIFY_SCOPE = fields.String(load_default=cs.RECIPIENT_SCOPE_ALL, dump_default=cs.RECIPIENT_SCOPE_ALL, validate=validate.OneOf(cs.RECIPIENT_SCOPES)) #Same as SOGO_D_FORWARD_SCOPE for notify (also filter notify actions)
    SOGO_D_NOTIFY_WHITELIST = fields.List(fields.String()) #Same as SOGO_D_FORWARD_WHITELIST for notify
    SOGO_D_NOTIFY_BLACKLIST = fields.List(fields.String()) #Same as SOGO_D_FORWARD_BLACKLIST for notify


    SOGO_D_MAIL_OUTGOING_TYPE = fields.String(load_default="smtp", dump_default="smtp", validate=validate.OneOf(('smtp', 'sendmail'))) #For sendmail, look at SOGO_S_SENDMAIL
    SOGO_D_SMTP_SERVER = fields.String() #Hostname or ip of the smtp server
    SOGO_D_SMTP_PORT = fields.Integer(load_default=587, dump_default=587, validate=validate.Range(min=1, max=65535))
    SOGO_D_SMTP_ENCRYPTION = fields.String(load_default="None", dump_default="None", validate=validate.OneOf(cs.SOCK_ENC_LIST))
    # Submission server as the clients reach it, given in their configuration: none without a host (RFC 8314: implicit TLS)
    SOGO_D_SMTP_SERVER_PUBLIC = fields.String(load_default="", dump_default="")
    SOGO_D_SMTP_PORT_PUBLIC = fields.Integer(load_default=465, dump_default=465, validate=validate.Range(min=1, max=65535))
    SOGO_D_SMTP_ENCRYPTION_PUBLIC = fields.String(load_default="SSL/TLS", dump_default="SSL/TLS", validate=validate.OneOf(cs.SOCK_ENC_LIST))

    SOGO_D_SMTP_AUTH_MECH =  fields.String(load_default="None", dump_default="None", validate=validate.OneOf(('None', 'plain', 'xoauth2', 'oauthbearer')))
    SOGO_D_SMTP_CHECK_CERT = fields.String(load_default=cs.CERT_TRUSTED, dump_default=cs.CERT_TRUSTED, validate=validate.OneOf(cs.CERT_OPTIONS)) #trusted -> check cert and hostname, legacy/none -> no check
    SOGO_D_SMTP_CA_PATH = fields.String() #path to the ca cert in case of trusted (replaces the system CAs)
    SOGO_D_SMTP_TIMEOUT = fields.Integer(load_default=20, dump_default=20, validate=validate.Range(min=1, max=300)) #Seconds to wait for the smtp server (connection and each answer, including after the message is sent)

    SOGO_D_SMTP_MASTER_ENABLED = fields.Boolean(load_default=False, dump_default=False) #Use a master account for system message (notif, event) instead of using the user account
    SOGO_D_SMTP_MASTER_FROM = fields.Email() #Custom from used for system message (password recovery for now)
    SOGO_D_SMTP_MASTER_LOGIN = fields.String()
    SOGO_D_SMTP_MASTER_PWD = fields.String()
    #Mailing -> Settings should be defined by the smtp server. But theyr are here to avoid making a smtp requets and reflect its rules.
    #SOGO_D_MAIL_MAX_SUBMISSION: max mail a user can send during SOGO_D_MAIL_MAX_SUBMISSION_INTERVAL second. If limit is reach, it will be block for
    #SOGO_D_MAIL_MAX_SUBMISSION_BLOCK_INTERVAL seconds. SOGO_D_MAIL_MAX_SUBMISSION = 0 disable any checking.
    #USE ZADD and ZMEMORYRANGE in redis
    SOGO_D_MAIL_MAX_SUBMISSION                = fields.Integer(load_default=0, dump_default=0, validate=validate.Range(min=0))
    SOGO_D_MAIL_MAX_SUBMISSION_INTERVAL       = fields.Integer(load_default=30, dump_default=30, validate=validate.Range(min=10))
    SOGO_D_MAIL_MAX_SUBMISSION_BLOCK_INTERVAL = fields.Integer(load_default=300, dump_default=300, validate=validate.Range(min=5))
    #TODO: for this kind of case, add a param to define exempt uid? For exemple a ressource room that could send a lot of mail...
    SOGO_D_MAIL_MAX_RECIPIENT = fields.Integer(load_default=0, dump_default=0, validate=validate.Range(min=0)) #0 means no limit
    SOGO_D_MAIL_CHECK_FROM = fields.Boolean(load_default=False, dump_default=False) #Make sogo check that the from is one of the user's mail (default, aliases, identities...)

    #Mail signature and encryption. Disabled: no key import and no signed/encrypted sending, but the
    #reading (verification, decryption) of received mails stays possible.
    SOGO_D_MAIL_SMIME_ENABLED = fields.Boolean(load_default=False, dump_default=False) #Allow S/MIME (X.509 certificates)
    SOGO_D_MAIL_PGP_ENABLED = fields.Boolean(load_default=False, dump_default=False) #Allow OpenPGP (PGP/MIME)
    SOGO_D_MAIL_SMIME_TRUST_ANCHORS = fields.List(fields.String()) #PEM certificates of the trusted CAs, added to the system bundle
    SOGO_D_MAIL_SMIME_USE_SYSTEM_CA = fields.Boolean(load_default=True, dump_default=True) #Trust the CAs of the system bundle
    SOGO_D_MAIL_CRYPTO_MAX_MESSAGE_SIZE = fields.Integer(load_default=26214400, dump_default=26214400, validate=validate.Range(min=1024)) #Bytes. Bigger mails are neither signed/encrypted nor decrypted

    CA_PATH_FIELDS = ("SOGO_D_IMAP_CA_PATH", "SOGO_D_SIEVE_CA_PATH", "SOGO_D_SMTP_CA_PATH")

    @validates(*CA_PATH_FIELDS)
    def validate_ca_path(self, value: str, data_key: str) -> None:
        """
        If ca path is provided, check this is a readable file.
        """
        check_ca_file(value, data_key)

    @validates("SOGO_D_SIEVE_HEADER", "SOGO_D_SIEVE_FOOTER")
    def validate_sieve_script(self, value: str, data_key: str) -> None:
        """
        Structural check of the admin Sieve scripts: a broken one would break the script of every user.
        """
        if value and (problem := check_sieve_syntax(value)):
            raise ValidationError(f"{data_key} is not a valid Sieve script: {problem}")

    @validates_schema
    def validate_white_black_lists(self, data: dict, **kwargs: Any) -> None:
        """
        A forward / notify entry cannot be both allowed and refused (the blacklist would silently win).
        Case and surrounding spaces are ignored, as in the address check.
        """
        errors = {}
        for kind in ("FORWARD", "NOTIFY"):
            whitelist = {entry.strip().lower() for entry in data.get(f"SOGO_D_{kind}_WHITELIST") or []}
            both = sorted(whitelist & {entry.strip().lower() for entry in data.get(f"SOGO_D_{kind}_BLACKLIST") or []})
            if both:
                errors[f"SOGO_D_{kind}_BLACKLIST"] = [f"Also in SOGO_D_{kind}_WHITELIST: {', '.join(both)}"]
        if errors:
            raise ValidationError(errors)

    @post_load
    def normalize_path(self, data: dict, **kwargs: Any) -> dict:
        """
        Convert path value to absolute path
        """
        return normalize_ca_paths(data, self.CA_PATH_FIELDS)


class MailSettingsObj(SettingsObj):
    """
    Obj with the fields of schema MailSettings as attributes with the proper type.
    """

    SOGO_D_MAIL_SERVER_TYPE: str = "imap"
    SOGO_D_IMAP_SERVER: str = ""
    SOGO_D_IMAP_PORT: int = 143
    SOGO_D_IMAP_ENCRYPTION: str = "None"
    SOGO_D_IMAP_SERVER_PUBLIC: str = ""
    SOGO_D_IMAP_PORT_PUBLIC: int = 993
    SOGO_D_IMAP_ENCRYPTION_PUBLIC: str = "SSL/TLS"
    SOGO_D_IMAP_AUTH_MECH: str = "login"
    SOGO_D_IMAP_CHECK_CERT: str = cs.CERT_TRUSTED
    SOGO_D_IMAP_CA_PATH: str = ""
    SOGO_D_IMAP_GROUP_PREFIX: str = "$"
    SOGO_D_IMAP_TIMEOUT: int = 10
    SOGO_D_SOFT_EMAIL_QUOTA: int = 10000
    SOGO_D_MAIL_INBOX: str = "INBOX"
    SOGO_D_MAIL_SENT: str = "Sent"
    SOGO_D_MAIL_DRAFT: str = "Drafts"
    SOGO_D_MAIL_TRASH: str = "Trash"
    SOGO_D_MAIL_JUNK: str = "Junk"
    SOGO_D_MAIL_TEMPLATE: str = "Templates"
    SOGO_D_MAIL_PURGE_ALLOW: bool = True
    SOGO_D_MAIL_PURGE_MIN_DATE: int = 0
    SOGO_D_MAIL_DRAFT_AUTOSAVE: int = 5
    SOGO_D_MAIL_FILTERING_ENABLED: bool = True
    SOGO_D_MAIL_FILTERING_TYPE: str = "sieve"
    SOGO_D_SIEVE_SERVER: str = ""
    SOGO_D_SIEVE_PORT: int = 4190
    SOGO_D_SIEVE_ENCRYPTION: str = "None"
    SOGO_D_SIEVE_AUTH_MECH: str = "None"
    SOGO_D_SIEVE_CHECK_CERT: str = cs.CERT_TRUSTED
    SOGO_D_SIEVE_CA_PATH: str = ""
    SOGO_D_SIEVE_FOLDER_ENCODING: str = "utf-7"
    SOGO_D_SIEVE_HEADER: str = ""
    SOGO_D_SIEVE_FOOTER: str = ""
    SOGO_D_SIEVE_FIRST_FILTER: str = ""
    SOGO_D_VACATION_ENABLED: bool = True
    SOGO_D_VACATION_ALLOW_RESPONSE_ALWAYS: bool = False
    SOGO_D_VACATION_TEMPLATE_SUBJECT: str = ""
    SOGO_D_VACATION_TEMPLATE_TEXT: str = ""
    SOGO_D_FORWARD_ENABLED: bool = True
    SOGO_D_FORWARD_SCOPE: str = cs.RECIPIENT_SCOPE_ALL
    SOGO_D_FORWARD_WHITELIST: list[str] = []
    SOGO_D_FORWARD_BLACKLIST: list[str] = []
    SOGO_D_NOTIFY_ENABLED: bool = True
    SOGO_D_NOTIFY_SCOPE: str = cs.RECIPIENT_SCOPE_ALL
    SOGO_D_NOTIFY_WHITELIST: list[str] = []
    SOGO_D_NOTIFY_BLACKLIST: list[str] = []
    SOGO_D_MAIL_OUTGOING_TYPE: str = "smtp"
    SOGO_D_SMTP_SERVER: str = ""
    SOGO_D_SMTP_PORT: int = 587
    SOGO_D_SMTP_ENCRYPTION: str = "None"
    SOGO_D_SMTP_SERVER_PUBLIC: str = ""
    SOGO_D_SMTP_PORT_PUBLIC: int = 465
    SOGO_D_SMTP_ENCRYPTION_PUBLIC: str = "SSL/TLS"
    SOGO_D_SMTP_AUTH_MECH: str = "None"
    SOGO_D_SMTP_CHECK_CERT: str = cs.CERT_TRUSTED
    SOGO_D_SMTP_CA_PATH: str = ""
    SOGO_D_SMTP_TIMEOUT: int = 20
    SOGO_D_SMTP_MASTER_ENABLED: bool = False
    SOGO_D_SMTP_MASTER_LOGIN: str = ""
    SOGO_D_SMTP_MASTER_PWD: str = ""
    SOGO_D_MAIL_MAX_SUBMISSION: int = 0
    SOGO_D_MAIL_MAX_SUBMISSION_INTERVAL: int = 30
    SOGO_D_MAIL_MAX_SUBMISSION_BLOCK_INTERVAL: int = 300
    SOGO_D_MAIL_MAX_RECIPIENT: int = 0
    SOGO_D_SMTP_MASTER_FROM: str = ""
    SOGO_D_MAIL_CHECK_FROM: bool = False
    SOGO_D_MAIL_SMIME_ENABLED: bool = False
    SOGO_D_MAIL_PGP_ENABLED: bool = False
    SOGO_D_MAIL_SMIME_TRUST_ANCHORS: list[str] = []
    SOGO_D_MAIL_SMIME_USE_SYSTEM_CA: bool = True
    SOGO_D_MAIL_CRYPTO_MAX_MESSAGE_SIZE: int = 26214400

    def get_mail_server_settings_for_type(self, type_server: str) -> dict:
        """
        return the proper dict config for this type of mail server

        :param type: _description_
        :type type: str
        :raises AggravatedException: _description_
        :return: _description_
        :rtype: dict
        """
        if type_server == "imap":
            return {
                "server": self.SOGO_D_IMAP_SERVER,
                "port": self.SOGO_D_IMAP_PORT,
                "encryption": self.SOGO_D_IMAP_ENCRYPTION,
                "auth_mech": self.SOGO_D_IMAP_AUTH_MECH,
                "check_cert": self.SOGO_D_IMAP_CHECK_CERT,
                "ca_path": self.SOGO_D_IMAP_CA_PATH,
                "timeout": self.SOGO_D_IMAP_TIMEOUT,
                "folders_map": {
                    cs.MAIL_FOLDER_INBOX: self.SOGO_D_MAIL_INBOX,
                    cs.MAIL_FOLDER_SENT: self.SOGO_D_MAIL_SENT,
                    cs.MAIL_FOLDER_DRAFT: self.SOGO_D_MAIL_DRAFT,
                    cs.MAIL_FOLDER_JUNK: self.SOGO_D_MAIL_JUNK,
                    cs.MAIL_FOLDER_TRASH: self.SOGO_D_MAIL_TRASH,
                    cs.MAIL_FOLDER_TEMPLATE: self.SOGO_D_MAIL_TEMPLATE,
                }
            }
        raise AggravatedException(err.ERROR_CONFIG_WRONG_MAIL_SERVER.m, err.ERROR_CONFIG_WRONG_MAIL_SERVER)

    def get_mail_filtering_settings_for_type(self, type_filtering: str) -> dict:
        """
        Get the mail server settings for a specific filtering type.

        :param type_filtering: The filtering type (e.g., "sieve")
        :return: A dictionary with the mail server settings
        """
        if type_filtering == "sieve":
            return {
                "server": self.SOGO_D_SIEVE_SERVER,
                "port": self.SOGO_D_SIEVE_PORT,
                "encryption": self.SOGO_D_SIEVE_ENCRYPTION,
                "auth_mech": self.SOGO_D_SIEVE_AUTH_MECH,
                "check_cert": self.SOGO_D_SIEVE_CHECK_CERT,
                "ca_path": self.SOGO_D_SIEVE_CA_PATH,
                "admin_header": self.SOGO_D_SIEVE_HEADER,
                "admin_footer": self.SOGO_D_SIEVE_FOOTER,
            }
        raise AggravatedException(err.ERROR_CONFIG_WRONG_MAIL_FILTERING.m, err.ERROR_CONFIG_WRONG_MAIL_FILTERING)

class CalendarContactSettings(SogoSchema):
    """
    Schema for calendar and contact settings
    """

    subparent = "CALENDAR_CONTACT_SETTINGS"
    dependencies = {
        "SOGO_D_CALDAV_START_TIME": ("SOGO_D_CALDAV_ENABLED", True),
        "SOGO_D_CALDAV_PUBLIC_ACCESS_ENABLE": ("SOGO_D_CALDAV_ENABLED", True),

        "SOGO_D_CARDAV_PUBLIC_ACCESS_ENABLE": ("SOGO_D_CARDAV_ENABLED", True),

        "SOGO_D_JITSI_BASE_URL": ("SOGO_D_JITSI_LINK_ENABLED", True),

    }
    is_secret = set()
    is_needed_by_ui = {"SOGO_D_CALDAV_ENABLED", "SOGO_D_CALDAV_PUBLIC_ACCESS_ENABLE",
                       "SOGO_D_CARDAV_ENABLED", "SOGO_D_CARDAV_PUBLIC_ACCESS_ENABLE",
                       "SOGO_D_JITSI_LINK_ENABLED", "SOGO_D_JITSI_BASE_URL",
                       "SOGO_D_REMINDER_ALLOW_MAIL", "SOGO_D_CALENDAR_PUBLIC_LINK_ENABLED"}

    SOGO_D_CALDAV_ENABLED = fields.Boolean(load_default=True, dump_default=True)
    SOGO_D_CALDAV_PUBLIC_ACCESS_ENABLE = fields.Boolean(load_default=False, dump_default=False) #Enable or not public caldav access
    SOGO_D_CALDAV_START_TIME  = fields.Integer(load_default=0, dump_default=0, validate=validate.Range(min=0)) #limit the the span of time of the events return in a caldav request
                                                                                                               #0 means no limit, 180 means only events that are less than 180 days olds are returned.

    SOGO_D_CARDAV_ENABLED  = fields.Boolean(load_default=True, dump_default=True)
    SOGO_D_CARDAV_PUBLIC_ACCESS_ENABLE = fields.Boolean(load_default=False, dump_default=False) #Enable or not public cardav access
    # Origin of the DAV server as the clients reach it (https://host[:port]), given in their configuration: none if empty
    SOGO_D_DAV_URL_PUBLIC = fields.String(load_default="", dump_default="", validate=validate_public_https_origin)

    SOGO_D_JITSI_LINK_ENABLED = fields.Boolean(load_default=True, dump_default=True)
    SOGO_D_JITSI_BASE_URL     = fields.Url(load_default="https://meet.jit.si", dump_default="https://meet.jit.si", schemes={'http','https'})

    SOGO_D_REMINDER_ALLOW_MAIL = fields.Boolean(load_default=True, dump_default=True) #Allow user to set reminder sent by email for events/tasks

    SOGO_D_CALENDAR_PUBLIC_LINK_ENABLED = fields.Boolean(load_default=True, dump_default=True) #Allow users to expose a calendar through a public .ics subscription URL
    SOGO_D_CALENDAR_INVITATION_FILES_ENABLED = fields.Boolean(load_default=True, dump_default=True) #Attach the files of an event to its invitation mails
    SOGO_D_CALENDAR_INVITATION_FILES_SIZE_LIMIT_MB = fields.Integer(load_default=5, dump_default=5, validate=validate.Range(min=0)) #Max size in MB of the files attached to an invitation mail, base64 not counted. 0 means no limit.

class CalendarContactSettingsObj(SettingsObj):
    """
    Obj with the fields of schema CalendarContactSettings as attributes with the proper type.
    """

    SOGO_D_CALDAV_ENABLED: bool = True
    SOGO_D_CALDAV_PUBLIC_ACCESS_ENABLE: bool = False
    SOGO_D_CALDAV_START_TIME: int = 0
    SOGO_D_CARDAV_ENABLED: bool = True
    SOGO_D_CARDAV_PUBLIC_ACCESS_ENABLE: bool = False
    SOGO_D_DAV_URL_PUBLIC: str = ""
    SOGO_D_JITSI_LINK_ENABLED: bool = True
    SOGO_D_JITSI_BASE_URL: str = "https://meet.jit.si"
    SOGO_D_CALENDAR_PUBLIC_LINK_ENABLED: bool = True
    SOGO_D_CALENDAR_INVITATION_FILES_ENABLED: bool = True
    SOGO_D_CALENDAR_INVITATION_FILES_SIZE_LIMIT_MB: int = 5
    SOGO_D_REMINDER_ALLOW_MAIL: bool = True
