from __future__ import annotations

from app.utils.strings import get_domain_from_mail
from app.utils import constants as cs

class ModuleAccess:
    """
    Simple class for Module Access' Right
    """

    def __init__(self) -> None:
        """
        Define attribute
        """
        self.calendar = True
        self.mail = True
        self.contact = True

class UserProfile:
    """
    Simple class for User Profile
    """
    def __init__(self) -> None:
        """
        Define Attribute
        """
        self.id : str = ""
        self.hash : str = ""
        self.uid : str = ""
        self.preferences : dict = {}
        self.folders : dict = {}
        self.main_account : dict = {}
        self.external_accounts : dict[str, dict]|None = None
        self.filters : dict|None = None
        self.private_salt : str = ""
        self.acl_given : list|None = None
        self.acl_received : list|None = None
        self.delegation_given : list|None = None
        self.delegation_received : list|None = None
        self.mfa_method : dict|None = None

    def __repr__(self) -> str:

        exts = "["
        if self.external_accounts:
            for ext in self.external_accounts.values():
                exts += f"(name={ext.get("name", None)}),"
        exts += "]"

        return f"""{self.__class__.__name__}:
        uid='{self.uid}',
        pref='{self.preferences}',
        folders='{self.folders}',
        main_account='identities:{self.main_account.get("identities", None)}',
        external='{exts}',
        """

class User:
    """
    Reprensation of a User, can be anonymous
    """

    @staticmethod
    def init_from_user_session(user_session:dict, is_domainless:bool = False) -> User:
        """
        Create a User instance from a payload

        :param payload: _description_
        :type payload: dict
        :param is_domainless: _description_, defaults to False
        :type is_domainless: bool, optional
        :return: _description_
        :rtype: User
        """
        uid = user_session[cs.USER_UID]
        password = user_session[cs.USER_PWD]
        domain = user_session[cs.USER_DOMAIN]
        user = User(uid, password, domain=domain, is_domainless=is_domainless)
        #Sessions created before USER_LOGIN existed: the uid was the typed login
        user.login = user_session.get(cs.USER_LOGIN, uid)
        user.ldap_dn = user_session.get(cs.USER_LDAP_DN, "")
        user.login_domain = user_session.get(cs.USER_LOGIN_DOMAIN, "")
        user.mail = user_session[cs.USER_EMAIL]
        user.source_id = user_session[cs.USER_SRC_ID]
        user.unit = user_session[cs.USER_UNIT]
        user.auth_kind = user_session.get(cs.USER_AUTH_KIND, cs.AUTH_KIND_PLAIN)
        user.refresh_token = user_session.get(cs.USER_REFRESH_TOKEN, "")
        user.token_expires_at = user_session.get(cs.USER_TOKEN_EXPIRES_AT, 0)
        user.id_token = user_session.get(cs.USER_ID_TOKEN, "")
        return user

    def __init__(self, uid:str, password:str= "", cn:str= "", domain:str= "", is_domainless:bool = False):
        """
        _summary_

        :param uid: Unique identifier of the user in the user source, often be the mail but could be anything
        :type uid: str
        :param password: password of the user, used to login (mail password can be different)
        :type password: str
        :param cn: Common name of the user "John Doe", defaults to ""
        :type cn: str, optional
        :param domain: domain of the user, defaults to ""
        :type domain: str, optional
        :param is_domainless: True if sogo use domainless login, defaults to False
        :type is_domainless: bool, optional
        """
        self.uid = uid #Identity of the user, key of all its data. After a login: the US_FIELD_UID value of its record
        #What the user typed to log in (uid, mail, any US_LDAP_BIND_FIELDS...): used to check the password again.
        #Several logins can lead to the same record, so it must never be used as the identity.
        self.login = uid
        self.ldap_dn = "" #LDAP with US_LDAP_BIND_FIELDS: DN found at login, saves the DN search when the password is checked again
        self.login_domain = "" #Domain picked on the login page (SOGO_S_LOGIN_DOMAINS): the login is checked in its user sources
        self.cn = cn
        self.password = password
        self.is_domainless = is_domainless
        self.authenticated = False
        self.anonymous = False
        self.user_class = cs.USER_CLASS_USER
        self.unit = "" # Depends on US_UNIT_FIELD, user will see others users with the same unit
        self.auth_kind = cs.AUTH_KIND_PLAIN #SOGO_D_AUTH_TYPE used to log in. For SSO, password is the access token of the identity provider
        self.refresh_token = "" #SSO only: refresh token of the identity provider, empty if it gave none
        self.token_expires_at = 0 #SSO only: unix timestamp when the access token (password) expires, 0 if unknown
        self.id_token = "" #SSO openid only: id_token given at the login (or the last refresh), sent back to the identity provider on logout

        #Reference of the user session in redis, set when the user is read from a voucher (see VoucherUserService).
        #Needed to save the session again when the access token is refreshed. Never stored in the session itself.
        self.session_id = ""
        self.session_key = ""

        uid_domain = get_domain_from_mail(uid)


        self.domain: str = domain

        if not domain and uid_domain:
            self.domain = uid_domain

        #Those will be set after the login is checked
        self.mail: str = ""  #Don't assume that mail = uid or mail = uid + domain. Uid can be anything.
        self.source_id: str = "" #Set to avoid checking several user sources in the future for this user.
        self.profile = UserProfile()
        self.extra_mail: list = [] #List of aliases
        self.extra_info: dict = {} #Contains extra info about the user (company name, telephone, ...)

        self.login_mail_server: str = ""
        self.login_mail_outgoing: str = ""
        self.login_mail_filtering: str = ""
        self.access = ModuleAccess()

        #DEPRECATED but legacy, only work with imap
        self.imap_host: str = ""
        #Legacy (SOGo 5 SieveHostFieldName), only work with sieve
        self.sieve_host: str = ""

    @property
    def folders(self) -> dict:
        """
        Shortcut to the folders stored in the user profile (column ``folders`` of TABLE_USER).

        :return: The user's folders
        :rtype: dict
        """
        return self.profile.folders

    def get_user_session(self) -> dict:
        """
        The user session is stored by the server ans is used to 
        instantiate the user after a aunthenticated request.

        :return: _description_
        :rtype: dict
        """
        ret = {
            cs.USER_UID:    self.uid,
            cs.USER_LOGIN:  self.login,
            cs.USER_LDAP_DN: self.ldap_dn,
            cs.USER_LOGIN_DOMAIN: self.login_domain,
            cs.USER_PWD:    self.password,
            cs.USER_DOMAIN: self.domain,
            cs.USER_EMAIL:  self.mail,
            cs.USER_SRC_ID: self.source_id,
            cs.USER_UNIT: self.unit,
            cs.USER_AUTH_KIND: self.auth_kind,
            cs.USER_REFRESH_TOKEN: self.refresh_token,
            cs.USER_TOKEN_EXPIRES_AT: self.token_expires_at,
            cs.USER_ID_TOKEN: self.id_token
        }

        return ret

    def get_voucher_payload(self) -> dict:
        """
        The voucher is send to the API client.


        :return: _description_
        :rtype: dict
        """
        ret = {
            cs.USER_UID: self.uid,
            cs.USER_CN: self.cn,
            cs.USER_EMAIL: self.mail
        }

        return ret

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(uid='{self.uid},cn='{self.cn}',email='{self.mail}',unit='{self.unit}',auth='{self.authenticated}')"

class UserAnonymous(User):
    """
    Just a subclass for any non-authneticated user.
    This class avoid to return None
    And also avoid to have conflict with a legit User chose uid is "anonymous"

    :param User: _description_
    :type User: _type_
    """

    def __init__(self) -> None:
        super().__init__(uid="anonymous", password="anonymous")
        self.authenticated = False
        self.anonymous = True
