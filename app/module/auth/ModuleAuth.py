from __future__ import annotations
from typing import TYPE_CHECKING, Callable, Type
from copy import deepcopy
from urllib.parse import unquote, urlencode, urlsplit, urlunsplit
from uuid import uuid4
from hashlib import sha256
import time

from redis import exceptions as rexc

from app.auth.User import User
from app.auth.service.VoucherUserService import VoucherUserService
from app.config.db import tables as tbl
from app.config.settings.DomainSettings import AuthSettings, AuthSettingsObj, UserSourceSettings, UserSourceSettingsObj
from app.module.common_module import get_sogo6_database
from app.module.auth.IdentityProvider import IdentityProvider
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.module.auth.OpenIDProvider import OpenIDProvider
from app.service import sogo_cache
from app.utils.db.Condition import EqualCondition
from app.utils import constants as cs
from app.utils import errors as err
from app.utils import redis_keys as rk
from app.utils.dict import merge_patch
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_auth
from app.utils.strings import get_domain_from_mail

if TYPE_CHECKING:
    from app.config.settings.SystemSettings import SystemSettingsObj
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.manager.db.ClientSQL import ClientSQL
    from app.manager.cache.ClientRedis import ClientRedis

#Identity providers for SSO, by SOGO_D_AUTH_TYPE
IDENTITY_PROVIDERS: dict[str, Type[IdentityProvider]] = {
    OpenIDProvider.kind: OpenIDProvider,
}
#Domain used in the SSO callback url when there is no domain (SOGO_S_DOMAINLESS_LOGIN)
SSO_NO_DOMAIN = "none"


def _split_redirect_url(url:str) -> tuple[str, str]|None:
    """
    Return the origin (scheme://host[:port], lower case) and the path of a redirection url.
    None if the url is not http(s), has credentials (user@host), a backslash or a dot segment (/../):
    the browser would not go where the path seems to point.

    :param url: The url
    :type url: str
    :return: (origin, path) or None
    :rtype: tuple[str, str]|None
    """
    url = url.strip()
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc or "@" in parts.netloc or "\\" in url:
        return None
    path = parts.path or "/"
    if any(segment in (".", "..") for segment in unquote(path).split("/")):
        return None
    return f"{parts.scheme}://{parts.netloc}".lower(), path


def _get_origin(url:str) -> str:
    """
    Return the origin (scheme://host[:port]) of an url, lower case, empty if the url is not a valid redirection

    :param url: The url
    :type url: str
    :return: The origin or empty string
    :rtype: str
    """
    split = _split_redirect_url(url)
    return split[0] if split else ""


def _is_url_under(url:str, allowed_url:str) -> bool:
    """
    Return True if url has the same origin as allowed_url, and its path starts with the path of allowed_url
    (on a path segment: /sso allows /sso, /sso/ and /sso/x, not /sso-x). The query of url is not checked.

    :param url: Url to check
    :type url: str
    :param allowed_url: Allowed url prefix
    :type allowed_url: str
    :return: True if url is under allowed_url
    :rtype: bool
    """
    split, allowed = _split_redirect_url(url), _split_redirect_url(allowed_url)
    if split is None or allowed is None or split[0] != allowed[0]:
        return False
    prefix = allowed[1].rstrip("/")
    return not prefix or split[1] == prefix or split[1].startswith(f"{prefix}/")


def build_ui_redirect_url(ui_redirect:str, params:dict) -> str:
    """
    Put the parameters in the fragment of the UI url (its own fragment is replaced, its query is kept).
    The fragment is never sent to a server nor in the Referer header, so the jwt token does not end in access logs.

    :param ui_redirect: UI url
    :type ui_redirect: str
    :param params: Parameters to put in the fragment
    :type params: dict
    :return: The full url
    :rtype: str
    """
    parts = urlsplit(ui_redirect)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, urlencode(params)))


class ModuleAuth:  # pylint: disable=too-many-instance-attributes
    """
    Module to handle authentication. Thos module only take one user source.
    """
    def __init__(self, process: ProcessSetting,
                 system: SystemSettingsObj,
                 default_auth_settings: AuthSettingsObj,
                 default_us_source: dict[str, UserSourceSettingsObj],
                 default_domain_settings: dict | None = None):
        """
        Initialize the authentication module

        :param process: Process settings
        :type process: ProcessSetting
        :param system: System settings object
        :type system: SystemSettingsObj
        :param default_auth_settings: Default authentication settings
        :type default_auth_settings: AuthSettingsObj
        :param default_us_source: Default user source settings mapped by source UID
        :type default_us_source: dict[str, UserSourceSettingsObj]
        :param default_domain_settings: Raw default domain settings, used to merge the domain diff on top of them
        :type default_domain_settings: dict | None
        """
        self.process_settings = process

        self.do_domains     = system.SOGO_S_DO_DOMAIN
        self.domainless     = system.SOGO_S_DOMAINLESS_LOGIN
        self.known_domains  = {domain.lower() for domain in system.SOGO_S_KNOWN_DOMAIN}
        self.reject_unknown = system.SOGO_S_REJECT_UNKNOWN_DOMAIN
        self.login_domains  = {domain.lower() for domain in system.SOGO_S_LOGIN_DOMAINS}

        #UI url of the last SSO callback, known once the identity provider has read its state, even if the login failed
        self.sso_ui_redirect = ""

        self.default_auth = default_auth_settings
        self.default_us = default_us_source
        self.default_domain_settings = default_domain_settings
        #Auth settings of the domain of the last plain login (get_user_and_domain_user_sources), for record_login_result
        self.login_auth_settings: AuthSettingsObj | None = None

    def _check_domain(self, uid:str, login_domain:str = "") -> str:
        """
        Check if a domain is found and if it matches system settings rules.
        The domain is lower case: the settings of the domain and the SSO callback url do not depend on the case typed.

        :param uid: The login typed by the user
        :type uid: str
        :param login_domain: Domain picked on the login page, must be one of SOGO_S_LOGIN_DOMAINS.
                             It is then the domain of the login, the login itself is not looked at.
        :type login_domain: str
        :raises RequestException: When the picked domain is not in SOGO_S_LOGIN_DOMAINS
        :raises RequestException: When no domain is given but domainless login is disabled
        :raises RequestException: When domain is not in known domains and unknown domains are rejected
        :return: empty string or the domain
        :rtype: str
        """
        if login_domain:
            picked = login_domain.lower()
            if picked not in self.login_domains:
                raise RequestException(f"Login domain {login_domain} is not in SOGO_S_LOGIN_DOMAINS",
                                       error=err.ERROR_LOGIN_DOMAIN_NOT_LISTED)
            return picked

        domain = ""
        if not self.domainless:
            tmp_domain = (get_domain_from_mail(uid) or "").lower()
            if not tmp_domain:
                raise RequestException("No domain given for auth when this is required")
            if self.reject_unknown and tmp_domain not in self.known_domains:
                raise RequestException("Domain given for auth is not registered in SOGO_S_REJECT_UNKNOWN_DOMAIN")
            domain = tmp_domain
        return domain

    def _get_domain_auth_and_user_source_settings(self, domain:str) -> tuple[AuthSettingsObj, dict[str, UserSourceSettingsObj]]:
        """
        Return the authentication and user source settings for this domain, or the default ones

        :param domain: The domain name
        :type domain: str
        :return: Tuple containing auth settings and user source settings mapped by source UID
        :rtype: tuple[AuthSettingsObj, dict[str, UserSourceSettingsObj]]
        """
        domain_auth_settings = self.default_auth
        domain_user_source = self.default_us
        if domain and self.do_domains:
            sogo_db_manager: ClientSQL = get_sogo6_database(self.process_settings)
            condition = EqualCondition(tbl.COL_DOMAIN_NAME.name, domain)
            sogo_db_manager.connect()
            result = list(sogo_db_manager.select_from_table(tbl.TABLE_DOMAIN,
                                                [tbl.COL_DOMAIN_SETTINGS],
                                                condition=condition))
            if len(result) == 1:
                #The table only stores the diff with the default domain settings: merge it on top of them.
                domain_diff: dict = result[0][0] or {} #result[0][0]: first column of the first row of the result
                if self.default_domain_settings is not None:
                    domain_settings = deepcopy(self.default_domain_settings)
                    merge_patch(domain_diff, domain_settings)
                else:
                    domain_settings = domain_diff
                if AuthSettings.subparent in domain_settings:
                    domain_auth_settings = AuthSettingsObj(domain_settings[AuthSettings.subparent])
                if UserSourceSettings.subparent in domain_settings:
                    domain_user_source_raw = domain_settings[UserSourceSettings.subparent]
                    domain_user_source = {}
                    for source_uid, source_settings in domain_user_source_raw.items():
                        domain_user_source[source_uid] = UserSourceSettingsObj(source_settings)

        return domain_auth_settings, domain_user_source

    def _check_callback_domain(self, domain:str) -> str:
        """
        Check the domain given in a SSO callback url, the same way _check_domain does for a uid.
        With a domainless login, the callback url has SSO_NO_DOMAIN instead of a domain (see get_login_mech).

        :param domain: The domain from the callback url
        :type domain: str
        :raises RequestException: When domain is not in known domains and unknown domains are rejected
        :return: empty string or the domain, lower case
        :rtype: str
        """
        if self.domainless:
            if domain != SSO_NO_DOMAIN:
                raise RequestException(f"Login is domainless, the SSO callback must be for '{SSO_NO_DOMAIN}'", err.ERROR_LOGIN_NO_DOMAIN)
            return ""
        domain = domain.lower()
        if self.reject_unknown and domain not in self.known_domains:
            raise RequestException("Domain given for auth is not registered in SOGO_S_REJECT_UNKNOWN_DOMAIN")
        return domain

    @staticmethod
    def is_ui_redirect_allowed(ui_redirect:str, auth_settings:AuthSettingsObj) -> bool:
        """
        Check that the UI url is under one of SOGO_D_OPENID_ALLOW_REDIRECT of the domain: same origin,
        and its path starts with the path of the allowed url (see _is_url_under).
        The jwt token is sent to this url: the narrower the allowed urls, the fewer pages can read it.

        :param ui_redirect: UI url given by the UI
        :type ui_redirect: str
        :param auth_settings: Authentication settings of the domain
        :type auth_settings: AuthSettingsObj
        :return: True if the UI url can be used as redirection
        :rtype: bool
        """
        return any(_is_url_under(ui_redirect, allowed) for allowed in auth_settings.SOGO_D_OPENID_ALLOW_REDIRECT)

    @staticmethod
    def is_post_logout_redirect_allowed(redirect:str, auth_settings:AuthSettingsObj) -> bool:
        """
        Check that the origin of the UI url where the identity provider sends the user back after its logout
        is the origin of one of SOGO_D_OPENID_ALLOW_REDIRECT. Nothing secret is sent to this url, any page of the UI is allowed.
        The identity provider also checks it (post_logout_redirect_uri registered for the client).

        :param redirect: UI url given by the UI
        :type redirect: str
        :param auth_settings: Authentication settings of the domain
        :type auth_settings: AuthSettingsObj
        :return: True if the UI url can be used as redirection after the logout
        :rtype: bool
        """
        allowed_origins = {_get_origin(url) for url in auth_settings.SOGO_D_OPENID_ALLOW_REDIRECT} - {""}
        origin = _get_origin(redirect)
        return bool(origin) and origin in allowed_origins

    @staticmethod
    def _get_identity_provider(auth_settings:AuthSettingsObj, callback_url:str) -> IdentityProvider|None:
        """
        Return the identity provider for this domain, None if the authentication is not a SSO (plain)

        :param auth_settings: Authentication settings of the domain
        :type auth_settings: AuthSettingsObj
        :param callback_url: API url called by the identity provider after the user logged in
        :type callback_url: str
        :return: The identity provider or None
        :rtype: IdentityProvider|None
        """
        provider_class = IDENTITY_PROVIDERS.get(auth_settings.SOGO_D_AUTH_TYPE)
        if provider_class is None:
            return None
        return provider_class(auth_settings, callback_url)

    def get_auth_settings_for_user(self, uid: str, login_domain: str = "") -> AuthSettingsObj:
        """
        Return the effective authentication settings (default merged with the domain ones) for this uid

        :param uid: username/mail/uid of the user
        :type uid: str
        :param login_domain: domain picked on the login page (SOGO_S_LOGIN_DOMAINS), if any
        :type login_domain: str
        :return: The authentication settings of the user's domain
        :rtype: AuthSettingsObj
        """
        domain = self._check_domain(uid, login_domain)
        auth_settings, _ = self._get_domain_auth_and_user_source_settings(domain)
        return auth_settings

    def get_auth_settings_for_domain(self, domain: str) -> AuthSettingsObj:
        """
        Return the effective authentication settings (default merged with the domain ones) of a known domain,
        e.g. the domain kept in an MFA session: the login may not carry it (SOGO_S_LOGIN_DOMAINS, domainless login)

        :param domain: domain of the user, empty for the default settings
        :type domain: str
        :return: The authentication settings of this domain
        :rtype: AuthSettingsObj
        """
        auth_settings, _ = self._get_domain_auth_and_user_source_settings(domain.lower())
        return auth_settings

    def get_login_mech(self, uid:str, ui_redirect:str, callback_url_builder:Callable[[str, str], str],
                       login_domain:str = "") -> dict:
        """
        Get the login mechanism for this uid

        :param uid: username/mail/uid of the user
        :type uid: str
        :param ui_redirect: UI url where the user is sent back after a SSO login, ignored for plain
        :type ui_redirect: str
        :param callback_url_builder: Function (kind, domain) -> url of the API callback for SSO
        :type callback_url_builder: Callable[[str, str], str]
        :param login_domain: Domain picked on the login page (SOGO_S_LOGIN_DOMAINS), empty if none
        :type login_domain: str
        :raises RequestException: If the domain is invalid or ui_redirect is not allowed for a SSO
        :return: Dictionary containing the authentication kind and location
        :rtype: dict
        """
        domain = self._check_domain(uid, login_domain)
        domain_auth_settings, _ = self._get_domain_auth_and_user_source_settings(domain)
        kind = domain_auth_settings.SOGO_D_AUTH_TYPE
        location = ""
        #The callback route needs a domain: SSO_NO_DOMAIN when the login is domainless (see _check_callback_domain)
        callback_url = callback_url_builder(kind, domain or SSO_NO_DOMAIN)
        provider = self._get_identity_provider(domain_auth_settings, callback_url)
        if provider:
            if not self.is_ui_redirect_allowed(ui_redirect, domain_auth_settings):
                logger_auth.warning("SSO login asked with a redirect not in SOGO_D_OPENID_ALLOW_REDIRECT: %s", ui_redirect)
                raise RequestException(error=err.ERROR_SSO_REDIRECT_NOT_ALLOWED)
            location = provider.get_login_location(ui_redirect)

        ret = {
            "kind": kind,
            "SOGO_D_PWD_RECOVERY": domain_auth_settings.SOGO_D_PWD_RECOVERY,
            "location": location
        }
        return ret

    def get_user_from_sso_callback(self, kind:str, domain:str, callback_data:dict,
                                   callback_url_builder:Callable[[str, str], str]) -> tuple[User, dict[str, UserSourceSettingsObj]]:
        """
        Authenticate a user with the data sent by the identity provider on the SSO callback

        :param kind: Kind of SSO of the callback (openid, saml2...)
        :type kind: str
        :param domain: Domain given in the callback url
        :type domain: str
        :param callback_data: Data received on the callback (query parameters for openid)
        :type callback_data: dict
        :param callback_url_builder: Function (kind, domain) -> url of the API callback for SSO
        :type callback_url_builder: Callable[[str, str], str]
        :raises RequestException: If the state is invalid, the domain is not configured for this SSO or the authentication failed
        After the call, sso_ui_redirect is the UI url kept with the state if it could be read (and is still allowed).
        :return: Tuple of (authenticated User, domain user sources settings)
        :rtype: tuple[User, dict[str, UserSourceSettingsObj]]
        """
        callback_domain = domain
        domain = self._check_callback_domain(domain)
        domain_auth_settings, domain_user_sources = self._get_domain_auth_and_user_source_settings(domain)
        if domain_auth_settings.SOGO_D_AUTH_TYPE != kind:
            raise RequestException(error=err.ERROR_SSO_WRONG_AUTH_TYPE)

        #redirect_uri must be exactly the same as the one given in get_login_mech, the state is bound to it
        provider = self._get_identity_provider(domain_auth_settings, callback_url_builder(kind, callback_domain))
        if provider is None:
            raise RequestException(error=err.ERROR_SSO_WRONG_AUTH_TYPE)
        try:
            identity = provider.authenticate_from_callback(callback_data)
        finally:
            #Checked again: SOGO_D_OPENID_ALLOW_REDIRECT may have changed since get_login_mech
            if self.is_ui_redirect_allowed(provider.ui_redirect, domain_auth_settings):
                self.sso_ui_redirect = provider.ui_redirect
            elif provider.ui_redirect:
                logger_auth.warning("SSO state with a redirect not in SOGO_D_OPENID_ALLOW_REDIRECT anymore: %s", provider.ui_redirect)

        #The access token is kept as password to authenticate on the mail servers (xoauth2)
        if self.domainless:
            user = User(identity.mail, identity.access_token, is_domainless=True)
        else:
            user = User(identity.mail, identity.access_token, domain=domain)
        user.mail = identity.mail
        user.auth_kind = kind
        user.refresh_token = identity.refresh_token
        user.token_expires_at = identity.expires_at
        user.id_token = identity.id_token

        #The identity provider authenticated the user, the user sources give its uid, cn, source_id...
        module_us = ModuleUserSource(domain_user_sources)
        if not module_us.check_user_without_password(user):
            logger_auth.info("SSO user %s not found in the user sources", identity.mail)
            raise RequestException(error=err.ERROR_SSO_USER_NOT_FOUND)
        if domain and (user.domain or "").lower() != domain:
            logger_auth.warning("SSO user %s found with domain %s but the callback is for domain %s", identity.mail, user.domain, domain)
            raise RequestException(error=err.ERROR_SSO_LOGIN_FAILED)

        return user, domain_user_sources

    def check_sso_access_token(self, user:User, auth_settings:AuthSettingsObj) -> bool:
        """
        Check that the access token of a SSO user (kept as password) is still valid, refresh it when needed.

        The access token is proactively refreshed when it is about to expire (within SSO_REFRESH_MARGIN) to 
        prevent expired tokens from being sent to mail servers.
        If expiration is unknown, the token is checked with the identity provider and refreshed when invalid. 
        If the provider is unavailable, the current token is used until it expires.

        The new tokens are saved in the user session in redis: the voucher (jwt) of the UI is unchanged, it only references the session.
        The UI sends concurrent requests: a lock per session (cs.SSO_REFRESH_LOCK_KEY_PREFIX) lets only one of them refresh,
        the others wait for it and read the new tokens from the session. Without it, each request would refresh,
        and with a rotation with reuse detection (keycloak "Revoke Refresh Token") all but one would end the session.

        :param user: User logged in with a SSO, its access token, refresh token and expiration are updated if refreshed
        :type user: User
        :param auth_settings: Authentication settings of the domain of the user
        :type auth_settings: AuthSettingsObj
        :return: True if the domain still uses this SSO and the token is valid (or has been refreshed).
                 False if the identity provider is unreachable and the token cannot be trusted anymore.
        :rtype: bool
        """
        provider = None
        if auth_settings.SOGO_D_AUTH_TYPE != user.auth_kind:
            logger_auth.info("SSO user %s logged in with %s but its domain now uses %s", user.uid, user.auth_kind, auth_settings.SOGO_D_AUTH_TYPE)
        else:
            provider = self._get_identity_provider(auth_settings, "") #No callback needed to check a token
        if provider is None:
            return False

        can_refresh = auth_settings.SOGO_D_OPENID_REFRESH_ENABLE and bool(user.refresh_token)
        now = time.time()
        if can_refresh and user.token_expires_at and now >= user.token_expires_at - cs.SSO_REFRESH_MARGIN:
            #Proactive: the current token is still usable until it really expires if the refresh cannot be done now
            logger_auth.info("Refreshing SSO access token for user %s", user.uid)
            return self._refresh_sso_access_token(user, provider, still_valid=now < user.token_expires_at)

        try:
            is_valid = provider.check_access_token(user.password)
        except RequestException:
            return False
        if is_valid or not can_refresh:
            return is_valid
        #Expiration unknown, or token revoked before it: the identity provider said it is not valid anymore
        return self._refresh_sso_access_token(user, provider, still_valid=False)

    def _refresh_sso_access_token(self, user:User, provider:IdentityProvider, still_valid:bool) -> bool:
        """
        Refresh the access token of the user, once per user session (see check_sso_access_token).
        The request holding the lock refreshes, the others wait for it and read the new tokens from the session.

        :param user: SSO user with a refresh token, updated with the new tokens
        :type user: User
        :param provider: Identity provider of the domain of the user
        :type provider: IdentityProvider
        :param still_valid: True if the current access token can still be used when the refresh cannot be done now
        :type still_valid: bool
        :return: True if the user has a valid access token
        :rtype: bool
        """
        if not user.session_id:
            #Not read from a voucher: no session to share the new tokens with, only this request uses them
            return self._do_refresh_sso_access_token(user, provider, still_valid, None)

        voucher_service = VoucherUserService(self.process_settings)
        lock_key = f"{cs.SSO_REFRESH_LOCK_KEY_PREFIX}{user.session_id}"
        lock_value = str(uuid4())
        got_lock = False
        cache = sogo_cache()
        try:
            got_lock = cache.lock_acquire([lock_key], lock_value, cs.SSO_REFRESH_LOCK_TTL * 1000)
            if not got_lock:
                self._wait_refresh_lock(cache, lock_key)

            #Refreshed by a concurrent request, while waiting or between the read of the session and the lock?
            loaded = self._load_sso_tokens_from_session(user, voucher_service)
            if loaded is None:
                return False
            if loaded:
                return True
            if not got_lock:
                logger_auth.info("Concurrent refresh of the SSO access token of %s failed", user.uid)
                return still_valid
            return self._do_refresh_sso_access_token(user, provider, still_valid, voucher_service)
        except (rexc.ConnectionError, rexc.TimeoutError) as e:
            logger_auth.error("Cannot use redis to refresh the SSO access token of %s: %s", user.uid, repr(e))
            return False
        finally:
            try:
                if got_lock:
                    cache.lock_release([lock_key], lock_value)
            except (rexc.ConnectionError, rexc.TimeoutError) as e:
                logger_auth.warning("Cannot release the SSO refresh lock %s, it expires in %ss: %s", lock_key, cs.SSO_REFRESH_LOCK_TTL, repr(e))
            cache.close()

    @staticmethod
    def _wait_refresh_lock(cache:ClientRedis, lock_key:str) -> None:
        """
        Wait until the refresh lock is released by the request holding it, at most cs.SSO_REFRESH_LOCK_WAIT seconds:
        a slow identity provider must not hold a worker for each concurrent request of the session.
        If the lock is still held, the request uses the current token while it is not expired (see _refresh_sso_access_token).

        :param cache: Redis client
        :type cache: ClientRedis
        :param lock_key: Redis key of the lock
        :type lock_key: str
        """
        deadline = time.monotonic() + cs.SSO_REFRESH_LOCK_WAIT
        while cache.get(lock_key, str) is not None and time.monotonic() < deadline:
            time.sleep(0.1)

    @staticmethod
    def _load_sso_tokens_from_session(user:User, voucher_service:VoucherUserService) -> bool|None:
        """
        Read the tokens of the user session again, and update the user if another request has refreshed them

        :param user: SSO user read from a voucher
        :type user: User
        :param voucher_service: Service to read the user session
        :type voucher_service: VoucherUserService
        :return: True if the user got new tokens, False if unchanged, None if the session does not exist anymore
        :rtype: bool|None
        """
        try:
            session_data = voucher_service.read_user_session(user.session_id, user.session_key)
        except RequestException as e:
            logger_auth.warning("Cannot read the user session of %s again: %s", user.uid, str(e))
            return None
        if session_data is None:
            logger_auth.info("User session of %s is expired or revoked", user.uid)
            return None
        access_token = session_data.get(cs.USER_PWD, "")
        if not access_token or access_token == user.password:
            return False
        user.password = access_token
        user.refresh_token = session_data.get(cs.USER_REFRESH_TOKEN, "")
        user.token_expires_at = session_data.get(cs.USER_TOKEN_EXPIRES_AT, 0)
        user.id_token = session_data.get(cs.USER_ID_TOKEN, "")
        return True

    @staticmethod
    def _do_refresh_sso_access_token(user:User, provider:IdentityProvider, still_valid:bool,
                                     voucher_service:VoucherUserService|None) -> bool:
        """
        Ask the identity provider for new tokens, update the user and its session with them

        :param user: SSO user with a refresh token
        :type user: User
        :param provider: Identity provider of the domain of the user
        :type provider: IdentityProvider
        :param still_valid: Returned if the identity provider is unreachable
        :type still_valid: bool
        :param voucher_service: Service to save the user session, None to only update the user
        :type voucher_service: VoucherUserService|None
        :return: True if the user has a valid access token
        :rtype: bool
        """
        try:
            tokens = provider.refresh_access_token(user.refresh_token)
        except RequestException:
            return still_valid
        if tokens is None:
            logger_auth.info("SSO session of %s ended on the identity provider, it must log in again", user.uid)
            return False

        user.password = tokens.access_token
        user.refresh_token = tokens.refresh_token
        user.token_expires_at = tokens.expires_at
        if tokens.id_token:
            user.id_token = tokens.id_token
        if voucher_service is not None and not voucher_service.save_user_session(user):
            return False
        logger_auth.info("SSO access token of %s refreshed", user.uid)
        return True

    def get_plain_login_user_sources(self, login:str, login_domain:str = "") -> tuple[str, dict[str, UserSourceSettingsObj]]:
        """
        Check the domain of a login for a plain (password) authentication and get the user sources of this domain.
        Used at login, and on each request to check the credentials of the session again.

        :param login: What the user typed to log in (uid, mail...)
        :type login: str
        :param login_domain: Domain picked on the login page (SOGO_S_LOGIN_DOMAINS), empty if none
        :type login_domain: str
        :raises RequestException: If the domain is invalid or does not use plain authentication (SOGO_D_AUTH_TYPE)
        :return: Tuple of (domain of the login, empty with SOGO_S_DOMAINLESS_LOGIN; domain user sources settings)
        :rtype: tuple[str, dict[str, UserSourceSettingsObj]]
        """
        domain, _, domain_user_sources = self._get_plain_login_settings(login, login_domain)
        return domain, domain_user_sources

    def _get_plain_login_settings(self, login:str, login_domain:str = "") -> tuple[str, AuthSettingsObj, dict[str, UserSourceSettingsObj]]:
        """
        Same as get_plain_login_user_sources, also returning the auth settings of the domain

        :raises RequestException: If the domain is invalid or does not use plain authentication (SOGO_D_AUTH_TYPE)
        :return: Tuple of (domain of the login, auth settings of the domain, domain user sources settings)
        :rtype: tuple[str, AuthSettingsObj, dict[str, UserSourceSettingsObj]]
        """
        domain = self._check_domain(login, login_domain)
        domain_auth_settings, domain_user_sources = self._get_domain_auth_and_user_source_settings(domain)
        #A domain using a SSO must not accept the password of the user source: it would skip the identity provider (MFA, lockout...)
        if domain_auth_settings.SOGO_D_AUTH_TYPE != cs.AUTH_KIND_PLAIN:
            logger_auth.info("Login with password refused for %s, its domain uses %s", login, domain_auth_settings.SOGO_D_AUTH_TYPE)
            raise RequestException(error=err.ERROR_PLAIN_LOGIN_NOT_ALLOWED)
        return domain, domain_auth_settings, domain_user_sources

    @staticmethod
    def _login_check_key(login:str, login_domain:str) -> str:
        """
        Hash of a login, for the failed login keys: the case typed does not give new attempts

        :param login: What the user typed to log in
        :type login: str
        :param login_domain: Domain picked on the login page, empty if none
        :type login_domain: str
        :rtype: str
        """
        return sha256(f"{login.lower()}|{login_domain.lower()}".encode()).hexdigest()

    def _check_login_not_blocked(self, login:str, login_domain:str, auth_settings:AuthSettingsObj) -> None:
        """
        Refuse a login blocked after too many failed logins (SOGO_D_LOGIN_CHECK_*). Nothing is read when disabled.
        If redis cannot be reached, the login is not refused (logged): the session cannot be created anyway.

        :raises RequestException: ERROR_LOGIN_BLOCKED if the login is blocked
        """
        if auth_settings.SOGO_D_LOGIN_CHECK_MAX_ATTEMPT <= 0:
            return
        cache = sogo_cache()
        try:
            blocked = cache.exists(cs.LOGIN_BLOCK_KEY_PREFIX + self._login_check_key(login, login_domain))
        except (rexc.ConnectionError, rexc.TimeoutError) as e:
            logger_auth.error("Cannot use redis to check the failed logins of %s: %s", login, repr(e))
            return
        finally:
            cache.close()
        if blocked:
            logger_auth.warning("Login of %s refused: blocked after too many failed logins", login)
            raise RequestException(error=err.ERROR_LOGIN_BLOCKED)

    def record_login_result(self, login:str, login_domain:str, success:bool) -> None:
        """
        After a password check of a plain login (get_user_and_domain_user_sources then the user source check):
        - failure: count it in a sliding window of SOGO_D_LOGIN_CHECK_TIME_SPAN seconds. At SOGO_D_LOGIN_CHECK_MAX_ATTEMPT
          failures, the login is blocked for SOGO_D_LOGIN_CHECK_BLOCK_TIME seconds.
        - success: forget the failures.
        Every key expires by itself. Nothing is done when disabled. Never raises.

        :param login: What the user typed to log in
        :type login: str
        :param login_domain: Domain picked on the login page, empty if none
        :type login_domain: str
        :param success: True if the password was right
        :type success: bool
        """
        auth_settings = self.login_auth_settings
        if auth_settings is None or auth_settings.SOGO_D_LOGIN_CHECK_MAX_ATTEMPT <= 0:
            return
        key = self._login_check_key(login, login_domain)
        fail_key = cs.LOGIN_FAIL_KEY_PREFIX + key
        cache = sogo_cache()
        try:
            if success:
                cache.delete(fail_key)
                return
            failures = cache.zset_add_in_window(fail_key, time.time(), auth_settings.SOGO_D_LOGIN_CHECK_TIME_SPAN)
            if failures >= auth_settings.SOGO_D_LOGIN_CHECK_MAX_ATTEMPT:
                cache.set(cs.LOGIN_BLOCK_KEY_PREFIX + key, "1", auth_settings.SOGO_D_LOGIN_CHECK_BLOCK_TIME)
                cache.delete(fail_key)
                logger_auth.warning("Login of %s blocked for %ss: %d failed logins in %ss", login,
                                    auth_settings.SOGO_D_LOGIN_CHECK_BLOCK_TIME, failures, auth_settings.SOGO_D_LOGIN_CHECK_TIME_SPAN)
        except (rexc.ConnectionError, rexc.TimeoutError) as e:
            logger_auth.error("Cannot use redis to record the failed logins of %s: %s", login, repr(e))
        finally:
            cache.close()

    def get_user_and_domain_user_sources(self, username:str, password:str,
                                         login_domain:str = "") -> tuple[User, dict[str, UserSourceSettingsObj]]:
        """
        Prepare a User object for plain login authentication and get the domain user sources

        :param username: username/mail/uid of the user
        :type username: str
        :param password: password
        :type password: str
        :param login_domain: Domain picked on the login page (SOGO_S_LOGIN_DOMAINS), empty if none
        :type login_domain: str
        :raises RequestException: If the domain is invalid or does not use plain authentication (SOGO_D_AUTH_TYPE),
                                  or if the login is blocked after too many failed logins (SOGO_D_LOGIN_CHECK_*)
        :return: Tuple of (User object ready for authentication, domain user sources settings)
        :rtype: tuple[User, dict[str, UserSourceSettingsObj]]
        """
        domain, domain_auth_settings, domain_user_sources = self._get_plain_login_settings(username, login_domain)
        self.login_auth_settings = domain_auth_settings
        self._check_login_not_blocked(username, login_domain, domain_auth_settings)

        if self.domainless and not domain:
            user = User(username, password, is_domainless=True)
        else:
            user = User(username, password, domain=domain)
        #Kept in the session: the credentials checked again on each request use the same domain and user sources
        user.login_domain = domain if login_domain else ""

        return user, domain_user_sources

    def generate_voucher_from_user(self, user: User) -> dict:
        """
        Generate a voucher from an authenticated user

        :param user: Authenticated user object
        :type user: User
        :return: Dictionary containing the jwt_token
        :rtype: dict
        """
        voucher_user_service = VoucherUserService(self.process_settings)
        voucher_data = voucher_user_service.generate_voucher_from_user(user)
        return {"jwt_token": voucher_data}

    def save_user_session(self, user: User) -> bool:
        """
        Save again the user session (sensitive data) of a user read from a voucher, e.g. when its LDAP DN changed.

        :param user: User read from a voucher (session_id and session_key are set)
        :type user: User
        :return: False if the user has no session or the session does not exist anymore
        :rtype: bool
        """
        return VoucherUserService(self.process_settings).save_user_session(user)

    def end_other_sessions(self, user: User) -> int:
        """
        Revoke every session of the user but the one of this request

        :param user: User read from a voucher (session_id is set)
        :type user: User
        :return: Number of sessions revoked
        :rtype: int
        """
        cache = sogo_cache()
        try:
            return cache.revoke_user_sessions_by_uid([user.uid], exclude_keys=[f"{rk.USER_SESSION}{user.session_id}"])
        finally:
            cache.close()

    def logout_user(self, voucher_data: str) -> None:
        """
        Revoke the session associated with the given voucher.

        :param voucher_data: The raw voucher (JWT token) from the Authorization header
        :type voucher_data: str
        :raises RequestException: If the voucher is invalid or the session cannot be revoked
        """
        voucher_user_service = VoucherUserService(self.process_settings)
        redis_key = voucher_user_service.get_redis_session_key_from_voucher(voucher_data)

        cache = sogo_cache()
        cache.revoke_user_sessions_by_key([redis_key])
        cache.close()

    def logout_from_identity_provider(self, user:User, post_logout_redirect:str) -> str:
        """
        For a SSO user, once its user session is revoked (see logout_user): revoke its tokens on the identity provider,
        and return the url where the browser must go to end its session on the identity provider (if enabled).
        Never raises: the user is logged out of SOGo anyway.

        :param user: User logging out, read from its voucher
        :type user: User
        :param post_logout_redirect: UI url where the identity provider sends the user back after its logout.
                                     Ignored if its origin is not in SOGO_D_OPENID_ALLOW_REDIRECT.
        :type post_logout_redirect: str
        :return: Logout url of the identity provider, empty if none
        :rtype: str
        """
        if not user.authenticated or user.auth_kind == cs.AUTH_KIND_PLAIN:
            return ""
        try:
            #Same settings as the login: the default ones for a domainless login
            domain = "" if self.domainless else user.domain
            auth_settings, _ = self._get_domain_auth_and_user_source_settings(domain)
        except Exception as e: # pylint: disable=broad-exception-caught
            logger_auth.error("Cannot read the auth settings of %s to logout from the identity provider: %s", user.uid, repr(e))
            return ""
        if auth_settings.SOGO_D_AUTH_TYPE != user.auth_kind:
            return ""
        provider = self._get_identity_provider(auth_settings, "") #No callback needed to logout
        if provider is None:
            return ""
        if post_logout_redirect and not self.is_post_logout_redirect_allowed(post_logout_redirect, auth_settings):
            logger_auth.warning("SSO logout asked with a redirect not in SOGO_D_OPENID_ALLOW_REDIRECT: %s", post_logout_redirect)
            post_logout_redirect = ""
        return provider.logout(user.password, user.refresh_token, user.id_token, post_logout_redirect)
