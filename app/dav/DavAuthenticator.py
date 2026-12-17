from __future__ import annotations
from typing import TYPE_CHECKING

from base64 import b64decode

from app.auth.User import ModuleAccess, User, UserAnonymous
from app.config.init_config import init_get_system_and_default_domain_settings, init_get_user_domain_settings
from app.config.settings.DomainSettings import (
    AuthSettings,
    AuthSettingsObj,
    CalendarContactSettings,
    CalendarContactSettingsObj,
    UserModuleSettings,
    UserModuleSettingsObj,
)
from app.config.settings.SystemSettings import SystemSettings, SystemSettingsObj
from app.dav.DavConst import DAV_LOGIN_FORBIDDEN_CHARS
from app.dav.DavLoginCache import DavLoginCache
from app.dav.DavLoginLimiter import DavLoginLimiter
from app.dav.model.DavAccount import DavAccount
from app.dav.model.DavContext import DavContext
from app.interface.auth.InterfaceAuthUser import InterfaceAuthUser
from app.manager.dav.DavConst import DAV_ACCOUNT_ALIAS_SEPARATOR
from app.manager.dav.protocol.model.enums.DavClient import DavClient
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_dav
from app.utils.strings import lower_login_domain

if TYPE_CHECKING:
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.dav.model.DavRequest import DavRequest
    from app.manager.cache.ClientRedis import ClientRedis


class DavAuthenticator:
    """Authenticate DAV requests with HTTP Basic and build their context.

    Clients send their credentials with every request, there is no session. The credentials are checked against the
    user source, then the account found is kept by DavLoginCache, without the password: the next requests of the
    client, sent by dozens in a sync, do not query the user source again for DAV_LOGIN_CHECKED_TTL seconds.
    """

    def __init__(self, process_settings: ProcessSetting, require_secure: bool = True) -> None:
        self._process_settings: ProcessSetting = process_settings
        self._require_secure: bool = require_secure

    def authenticate(self, request: DavRequest, cache: ClientRedis) -> DavContext:  # pylint: disable=too-many-locals
        """
        Check the Basic credentials of the request and build its context.

        Basic credentials travel in clear and are refused without TLS (RFC 4918 section 20.1, RFC 4791
        section 11). That refusal is a 403: a 401 would carry the Basic challenge, forbidden as well.

        A user signing in for the first time is onboarded once the domain of its account accepts passwords and
        CalDAV.

        A login "<login>!<alias>" signs in as the login. The alias is kept in the account of the context, with the
        root the request went through. The context names the vendor of the client, by its User-Agent (see DavClient).

        :param request: The DAV request
        :type request: DavRequest
        :param cache: The cache client of the request, keeping the wrong passwords, the blocked logins, the accounts
            whose password the user source accepted and the onboarding lock
        :type cache: ClientRedis
        :raises RequestException: 403 without TLS or when the domain of the login refuses passwords or CalDAV, 401
            when the credentials are missing, malformed or refused, or when the domain of the account refuses
            passwords or CalDAV, 429 while the login is blocked, 503 while another request onboards the user for too
            long
        :return: The context of the request, with the authenticated user
        :rtype: DavContext
        """
        if self._require_secure and not request.secure:
            raise RequestException(error=err.ERROR_DAV_INSECURE_CONNECTION)
        login, password = DavAuthenticator._parse_basic(request.headers.get("authorization", ""))
        login, account_alias = DavAuthenticator._split_account_alias(login)
        login = DavAuthenticator._normalize_login(login)
        if not password:
            # An empty password asks LDAP for an unauthenticated bind (RFC 4513 section 5.1.2), that some
            # directories grant without checking anything
            raise RequestException(error=err.ERROR_LOGIN_FAILED)

        system_settings, default_domain_settings = init_get_system_and_default_domain_settings()
        DavAuthenticator._check_login_domain(login, SystemSettingsObj(system_settings[SystemSettings.subparent]))
        user: User = User(login, password)
        user_domain_settings: dict = init_get_user_domain_settings(user, default_domain_settings)
        auth_settings: AuthSettingsObj = AuthSettingsObj(user_domain_settings[AuthSettings.subparent])
        refusal: err.E | None = DavAuthenticator._domain_refusal(user_domain_settings)
        if refusal is not None:
            # Refused before the password is tried: no request to the user source
            raise RequestException(error=refusal)
        limiter: DavLoginLimiter = DavLoginLimiter(cache, aes_key=self._process_settings.SOGO_AES_ENC_KEY)
        limiter.check_not_blocked(login=login, auth_settings=auth_settings)

        interface: InterfaceAuthUser = InterfaceAuthUser(
            process=self._process_settings, system=system_settings, default_domain=user_domain_settings, user=user
        )
        login_cache: DavLoginCache = DavLoginCache(cache, aes_key=self._process_settings.SOGO_AES_ENC_KEY)
        user_found: User | None = login_cache.get_user(login=login, password=password)
        checked: bool = user_found is None
        if user_found is None:
            creds_ok, user_found = interface.check_user(user=user)
            if not creds_ok:
                limiter.record_failure(login=login, password=password, auth_settings=auth_settings)
                raise RequestException(error=err.ERROR_LOGIN_FAILED)
            user_found.domain = user_found.domain.lower()
        if user_found.domain != user.domain:
            # The login only chose the user source: the account may belong to another domain, whose rules apply.
            # The password has been checked: a refusal other than the one of a wrong password would confirm it.
            user_domain_settings = init_get_user_domain_settings(user_found, default_domain_settings)
            refusal = DavAuthenticator._domain_refusal(user_domain_settings)
            if refusal is not None:
                logger_dav.info(
                    "Login %s refused by the domain %s of the account: %s", login, user_found.domain, refusal.m
                )
                limiter.record_failure(login=login, password=password, auth_settings=auth_settings)
                raise RequestException(error=err.ERROR_LOGIN_FAILED)
            # The account is onboarded with the settings of its own domain
            interface = InterfaceAuthUser(
                process=self._process_settings,
                system=system_settings,
                default_domain=user_domain_settings,
                user=user_found,
            )
        if checked:
            login_cache.record_user(login=login, password=password, user=user_found)
        interface.onboard_user_and_fill_info(user=user_found, cache=cache)
        return DavContext(
            process_settings=self._process_settings,
            system_settings=system_settings,
            user_domain_settings=user_domain_settings,
            account=DavAccount(
                user=user_found,
                alias=account_alias,
                root=request.root,
                origin=request.origin,
                access=DavAuthenticator._access(user=user_found, user_domain_settings=user_domain_settings),
            ),
            cache=cache,
            client=DavClient.from_user_agent(request.headers.get("user-agent", "")),
        )

    def public_context(self, request: DavRequest, address: str, cache: ClientRedis) -> DavContext:
        """
        Build the context of a request without credentials, for the busy time of an address (see DavPublicHandler):
        the anonymous user of the domain of the address, with the settings of that domain, which must serve CalDAV
        and open its public access (SOGO_D_CALDAV_PUBLIC_ACCESS_ENABLE). The address is checked as a login: no
        wildcard reaches the user sources, its domain follows the domain rules of the logins.

        :param request: The DAV request, without credentials
        :type request: DavRequest
        :param address: The address whose busy time is read
        :type address: str
        :param cache: The cache client of the request
        :type cache: ClientRedis
        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an address refused or a domain closed, without
            saying which
        :return: The context of the request, with the anonymous user
        :rtype: DavContext
        """
        try:
            login: str = DavAuthenticator._normalize_login(address)
            system_settings, default_domain_settings = init_get_system_and_default_domain_settings()
            DavAuthenticator._check_login_domain(login, SystemSettingsObj(system_settings[SystemSettings.subparent]))
        except RequestException as ex:
            raise RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND) from ex
        user: User = UserAnonymous()
        user.domain = User(login).domain
        user_domain_settings: dict = init_get_user_domain_settings(user, default_domain_settings)
        calendar_settings: CalendarContactSettingsObj = CalendarContactSettingsObj(
            user_domain_settings[CalendarContactSettings.subparent]
        )
        if not (calendar_settings.SOGO_D_CALDAV_ENABLED and calendar_settings.SOGO_D_CALDAV_PUBLIC_ACCESS_ENABLE):
            raise RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND)
        return DavContext(
            process_settings=self._process_settings,
            system_settings=system_settings,
            user_domain_settings=user_domain_settings,
            account=DavAccount(user=user, alias=None, root=request.root, origin=request.origin),
            cache=cache,
            client=DavClient.from_user_agent(request.headers.get("user-agent", "")),
        )

    @staticmethod
    def _parse_basic(header: str) -> tuple[str, str]:
        """Extract login and password from an Authorization header (RFC 7617 section 2).

        A login cannot contain a colon, a password can: the credentials are split on the first one.
        """
        if not header:
            raise RequestException(error=err.ERROR_AUTHENTICATED_ROUTE)
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "basic":
            raise RequestException(error=err.ERROR_WRONG_AUTHORIZATION_TYPE)
        try:
            credentials: str = b64decode(token.strip(), validate=True).decode("utf-8")
        except ValueError as ex:
            raise RequestException(error=err.ERROR_WRONG_AUTHORIZATION_TYPE) from ex
        login, separator, password = credentials.partition(":")
        if not separator or not login:
            raise RequestException(error=err.ERROR_WRONG_AUTHORIZATION_TYPE)
        return login, password

    @staticmethod
    def _split_account_alias(login: str) -> tuple[str, str | None]:
        """Split a login "<login>!<alias>" into the login checked against the user source and the alias of its
        account, None without "!" (see DAV_ACCOUNT_ALIAS_SEPARATOR).

        An empty login or alias, or an alias with a character refused in a login, is refused like a wrong
        password: the alias is part of the path of the principal.
        """
        login, separator, account_alias = login.partition(DAV_ACCOUNT_ALIAS_SEPARATOR)
        if not separator:
            return login, None
        if not login or not account_alias or DavAuthenticator._has_forbidden_char(account_alias):
            raise RequestException(error=err.ERROR_LOGIN_FAILED)
        return login, account_alias

    @staticmethod
    def _normalize_login(login: str) -> str:
        """Refuse the logins that would alter the queries of the user source, and lower the case of the
        domain (RFC 4343): the domain settings are looked up with the exact domain name.

        Logins with a space, a non-printable character (control, invisible), more than one "@", a leading
        "#" or a character of ``DAV_LOGIN_FORBIDDEN_CHARS`` are refused like a wrong password. A space would
        change the domain looked up in the settings, while LDAP ignores it. The local part is kept as is.
        """
        if login.count("@") > 1 or login.startswith("#") or DavAuthenticator._has_forbidden_char(login):
            raise RequestException(error=err.ERROR_LOGIN_FAILED)
        return lower_login_domain(login)

    @staticmethod
    def _has_forbidden_char(value: str) -> bool:
        """Whether a value has a space, a non-printable character or a character of DAV_LOGIN_FORBIDDEN_CHARS."""
        return not value.isprintable() or any(char.isspace() or char in DAV_LOGIN_FORBIDDEN_CHARS for char in value)

    @staticmethod
    def _check_login_domain(login: str, system_settings: SystemSettingsObj) -> None:
        """Refuse like a wrong password the logins that the domain rules of the user sources refuse: no domain
        while domainless logins are off, unknown domain while unknown domains are rejected. The user sources
        raise these refusals without error code, a 500 that clients do not take for a wrong login."""
        if not system_settings.is_login_domain_allowed(login):
            raise RequestException(error=err.ERROR_LOGIN_FAILED)

    @staticmethod
    def _access(user: User, user_domain_settings: dict) -> ModuleAccess:
        """Return the access of a user to the modules, as the REST API checks it: the modules its domain gives it
        (SOGO_D_MODULE_ACCESS, named as the attributes of ModuleAccess) that its user source does not refuse it
        (US_MODULE_ACCESS, read in user.access by the user source or kept by DavLoginCache)."""
        allowed: list[str] = UserModuleSettingsObj(
            user_domain_settings.get(UserModuleSettings.subparent, {})
        ).SOGO_D_MODULE_ACCESS
        access: ModuleAccess = ModuleAccess()
        for module in list(vars(access)):
            setattr(access, module, module in allowed and getattr(user.access, module, True))
        return access

    @staticmethod
    def _password_login_allowed(auth_settings: AuthSettingsObj) -> bool:
        """Whether the domain checks passwords against its user sources (not an identity provider)."""
        return auth_settings.SOGO_D_AUTH_TYPE == cs.AUTH_KIND_PLAIN

    @staticmethod
    def _domain_refusal(user_domain_settings: dict) -> err.E | None:
        """Return the error refusing the DAV requests of a domain, None when the domain serves them: a domain
        authenticated by an identity provider, whose second factor the password would bypass, or a domain that
        disables CalDAV (SOGO_D_CALDAV_ENABLED)."""
        auth_settings: AuthSettingsObj = AuthSettingsObj(user_domain_settings[AuthSettings.subparent])
        if not DavAuthenticator._password_login_allowed(auth_settings):
            return err.ERROR_DAV_PASSWORD_LOGIN_DISABLED
        calendar_settings: CalendarContactSettingsObj = CalendarContactSettingsObj(
            user_domain_settings[CalendarContactSettings.subparent]
        )
        if not calendar_settings.SOGO_D_CALDAV_ENABLED:
            return err.ERROR_DAV_CALDAV_DISABLED
        return None
