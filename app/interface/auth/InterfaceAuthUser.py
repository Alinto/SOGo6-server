from __future__ import annotations
from typing import TYPE_CHECKING, Callable

from time import monotonic, sleep

from app.auth.User import UserAnonymous
from app.utils.strings import get_domain_from_mail
from app.config.settings.SystemSettings import SystemSettingsObj, SystemSettings
from app.config.settings.DomainSettings import AuthSettingsObj, AuthSettings, UserSourceSettings, UserSourceSettingsObj, MailSettings, MailSettingsObj
from app.config.settings.UserSettings import UserGeneralSettings
from app.module.admin.ModuleAdminConfig import ModuleAdminConfig
from app.module.auth.ModuleAuth import ModuleAuth, build_ui_redirect_url
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.module.auth.mfa.ModuleMfa import ModuleMfa
from app.interface.calendar.calendarResources import to_calendar_resource
from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.module.contact.ModuleContact import ModuleContact
from app.module.mail.ModuleMail import ModuleMail
from app.module.user.ModuleUserProfile import ModuleUserProfile
from app.service import sogo_cache
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.exceptions import RequestException, BugException
from app.utils import errors as err
from app.utils.logger.logger import logger_api
from app.utils import constants as cs
from app.utils.maths.sogo_hash import generate_uuid


if TYPE_CHECKING:
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.auth.User import User
    from app.manager.cache.ClientRedis import ClientRedis
    from app.module.calendar.model.CalCalendar import CalCalendar
    from app.module.contact.model.CardAddressBook import CardAddressBook
    from app.auth.service.VoucherMfaService import MfaSession


class InterfaceAuthUser:
    """
    Interface for user authentication
    """

    def __init__(self, process: ProcessSetting, system: dict, default_domain: dict, user: User):
        system_settings = SystemSettingsObj(system[SystemSettings.subparent])
        default_auth = AuthSettingsObj(default_domain[AuthSettings.subparent])

        default_us_source_raw: dict = default_domain[UserSourceSettings.subparent]
        default_us_source: dict = {}
        for source_uid, source_settings in default_us_source_raw.items():
            default_us_source[source_uid] = UserSourceSettingsObj(source_settings)

        self.process = process
        self.default_domain = default_domain
        self.user = user
        self.module_auth = ModuleAuth(process, system_settings, default_auth, default_us_source, default_domain)
        self.module_user_profile = ModuleUserProfile(process, default_domain)
        self._module_calendar: ModuleCalendar = ModuleCalendar(process)
        self._module_contact: ModuleContact = ModuleContact(process)

    def get_login_mech(self, user_uid:str, redirect:str, callback_url_builder:Callable[[str, str], str],
                       login_domain:str = "") -> tuple[dict, int]:
        """
        Get the login mech from a uid

        :param user_uid: The user unique ID
        :type user_uid: str
        :param redirect: UI url where the user is sent back after a SSO login, must match SOGO_D_OPENID_ALLOW_REDIRECT
        :type redirect: str
        :param callback_url_builder: Function (kind, domain) -> url of the API callback for SSO
        :type callback_url_builder: Callable[[str, str], str]
        :param login_domain: Domain picked on the login page (SOGO_S_LOGIN_DOMAINS), empty if none
        :type login_domain: str
        :return: Tuple containing the API response dict and HTTP status code
        :rtype: tuple[dict, int]
        """
        try:
            ret = self.module_auth.get_login_mech(user_uid, redirect, callback_url_builder, login_domain)
        except RequestException as e:
            return create_api_base_response(str(e), e.error)
        return create_api_base_response(ret)

    def _check_login(self, uid:str, password:str, login_domain:str = "") -> tuple[bool, User, ModuleUserSource]:
        """
        Check credentials uid/password of a user, only for a domain with plain authentication (SOGO_D_AUTH_TYPE)

        :param uid: login typed by the user
        :type uid: str
        :param password: password
        :type password: str
        :param login_domain: Domain picked on the login page (SOGO_S_LOGIN_DOMAINS), empty if none
        :type login_domain: str
        :raises RequestException: If the domain is invalid or uses a SSO
        :return: True if success, instante of User, instande of Appropriate ModuleUserSource
        :rtype: tuple[bool, User, ModuleUserSource]
        """
        # Prepare the user object for authentication and get domain user sources
        user, domain_user_sources = self.module_auth.get_user_and_domain_user_sources(uid, password, login_domain)

        # Check login using the user source module
        module_us = ModuleUserSource(domain_user_sources)
        return module_us.check_login(user), user, module_us

    def plain_login(self, data:dict, voucher_data:str = "", ip: str | None = None) -> tuple[dict, int]:
        """
        Check a plain login uid/password.
        If the user is already authenticated as this uid, no new session is created
        and the current voucher is returned as is.

        If a second factor is needed, no user session is created: the response holds an MFA voucher
        (`mfa_token`) and either `mfa_required` (the user must call /auth/mfa/verify) or
        `enrollment_required` (MFA enforced, the user must set up a method with /mfa then /mfa/confirm).

        :param data: Dictionary containing 'username' and 'password' keys, and 'domain' if picked on the login page
        :type data: dict
        :param voucher_data: The raw JWT token from the Authorization header, if any
        :type voucher_data: str
        :param ip: client IP, for the MFA audit log
        :type ip: str | None
        :return: Tuple containing the API response dict and HTTP status code
        :rtype: tuple[dict, int]
        """
        uid = data["username"]
        password = data["password"]
        login_domain = data.get("domain", "")
        if (voucher_data and self.user.authenticated and self.user.login == uid
                and self.user.login_domain == login_domain.lower()):
            return create_api_base_response({"jwt_token": voucher_data})

        try:
            success, user, module_us = self._check_login(uid, password, login_domain)
        except RequestException as e:
            return create_api_base_response(str(e), e.error)
        #Failed logins limit (SOGO_D_LOGIN_CHECK_*): count the failure, or forget the failures
        self.module_auth.record_login_result(uid, login_domain, success)

        if not success:
            return create_api_base_response(None, err.ERROR_LOGIN_FAILED)

        try:
            # Not closed: a client of sogo_cache() gives its connection back to the worker pool after each command
            self.onboard_user_and_fill_info(user=user, cache=sogo_cache())
        except RequestException as ex:
            logger_api.error("Request exception when onboarding user %s: %s", uid, str(ex))
            return create_api_base_response(None, ex.error)

        # Second factor, once the user is onboarded: no user session before it is checked
        try:
            auth_settings = self.module_auth.get_auth_settings_for_user(uid, login_domain)
            mfa_ret = ModuleMfa(self.process, auth_settings).start_login(user, ip)
        except RequestException as ex:
            logger_api.error("Request exception when starting MFA for user %s: %s", uid, str(ex))
            return create_api_base_response(None, ex.error)
        except BugException as ex:
            logger_api.error("Bug exception when starting MFA for user %s: %s", uid, str(ex))
            return create_api_base_response(None, ex.error)
        if mfa_ret is not None:
            return create_api_base_response(mfa_ret)

        # Generate the voucher for the authenticated user
        ret = self.module_auth.generate_voucher_from_user(user)
        return create_api_base_response(ret)

    def mfa_verify(self, mfa_session: MfaSession | None, code: str, ip: str | None = None) -> tuple[dict, int]:
        """
        Check the second factor of an MFA session at stage verify and issue the user session

        :param mfa_session: MFA session from the voucher
        :type mfa_session: MfaSession | None
        :param code: code given by the user
        :type code: str
        :param ip: client IP, for rate limiting and audit
        :type ip: str | None
        :return: Tuple containing the API response dict ({"jwt_token": ...}) and HTTP status code
        :rtype: tuple[dict, int]
        """
        if mfa_session is None or mfa_session.stage != cs.MFA_STAGE_VERIFY:
            return create_api_base_response(None, err.ERROR_MFA_SESSION_INVALID)
        try:
            auth_settings = self.module_auth.get_auth_settings_for_domain(mfa_session.domain)
            module_mfa = ModuleMfa(self.process, auth_settings)
            user = module_mfa.verify_login(mfa_session, code, ip)
            ret = module_mfa.issue_user_voucher(user)
        except (RequestException, BugException) as ex:
            return create_api_base_response(None, ex.error)
        return create_api_base_response(ret)

    def sso_callback(self, kind:str, domain:str, callback_data:dict, callback_url_builder:Callable[[str, str], str]) -> str|tuple[dict, int]:
        """
        Authenticate the user with the data sent by the identity provider, then send the user back to the UI url
        given to /auth/mode (kept with the state), with the result in the fragment:
        - success: <ui url>#token=<jwt token>
        - failure: <ui url>#error=<error code>
        If the UI url is unknown (state missing, expired, already used...), the error is returned as an API response.

        :param kind: Kind of SSO of the callback (openid, saml2...)
        :type kind: str
        :param domain: Domain given in the callback url
        :type domain: str
        :param callback_data: Data received on the callback
        :type callback_data: dict
        :param callback_url_builder: Function (kind, domain) -> url of the API callback for SSO
        :type callback_url_builder: Callable[[str, str], str]
        :return: The UI url to redirect to, or the API response and HTTP status code
        :rtype: str|tuple[dict, int]
        """
        try:
            user, _ = self.module_auth.get_user_from_sso_callback(kind, domain, callback_data, callback_url_builder)
            try:
                self.onboard_user_and_fill_info(user=user, cache=sogo_cache())
            except RequestException as ex:
                logger_api.error("Request exception when onboarding user %s: %s", user.uid, str(ex))
                raise
            #Generated once the user is onboarded: no session is created if the onboarding failed
            ret = self.module_auth.generate_voucher_from_user(user)
        except RequestException as e:
            ui_redirect = self.module_auth.sso_ui_redirect
            if not ui_redirect:
                return create_api_base_response(str(e), e.error)
            return build_ui_redirect_url(ui_redirect, {"error": e.error.c})

        return build_ui_redirect_url(self.module_auth.sso_ui_redirect, {"token": ret["jwt_token"]})

    def check_user_and_fill_info(self, user:User) -> bool:
        """
        Directly used by the before_request at init.
        Check that the credentials of the user read from its session are still valid, and fill this same user
        instance with the infos needed (user source info, profile...).

        :param user: The user read from its session (voucher)
        :type user: User
        :return: True if the user credentials are ok
        :rtype: bool
        """
        if user.auth_kind != cs.AUTH_KIND_PLAIN:
            #SSO: the access token must still be valid on the identity provider, then the user must still exist in its user source.
            #default_domain is the settings of the domain of the user here (see before_request)
            auth_settings = AuthSettingsObj(self.default_domain[AuthSettings.subparent])
            module_us = ModuleUserSource.init_from_domain_settings(self.default_domain)
            success = (self.module_auth.check_sso_access_token(user, auth_settings)
                       and module_us.check_user_without_password(user))
        else:
            try:
                domain, domain_user_sources = self.module_auth.get_plain_login_user_sources(user.login, user.login_domain)
            except RequestException as e:
                #The domain is not valid anymore, or uses a SSO now: the password session must end
                logger_api.info("Plain session of %s not valid anymore: %s", user.uid, str(e))
                return False
            #The user sources get the domain of the login, as at login (e.g. %d in US_LDAP_BASE_DN)
            user.domain = domain or get_domain_from_mail(user.login) or ""
            session_dn = user.ldap_dn
            #The session gave the user source (only this one is checked) and the LDAP DN (no DN search)
            success = ModuleUserSource(domain_user_sources).check_login(user)
            if success and user.ldap_dn != session_dn:
                #LDAP entry moved or renamed (or session older than the DN cache): keep the new DN for the next requests
                self.module_auth.save_user_session(user)
        if success:
            self.module_user_profile.get_user_profile(user)
        return success

    def check_user(self, user: User) -> tuple[bool, User]:
        """
        Check the user credentials against the user sources, without loading the profile: a user who never
        signed in has none yet.

        :param user: The user with the credentials to check
        :type user: User
        :return: True and the user found if the credentials are ok, False and an anonymous user otherwise
        :rtype: tuple[bool, User]
        """
        success, user_found, _ = self._check_login(user.uid, user.password)
        if not success:
            return False, UserAnonymous()
        return True, user_found

    def onboard_user_and_fill_info(self, user: User, cache: ClientRedis) -> None:
        """
        Fill the user instance with its profile, after onboarding the user if it signs in for the first time.
        Called by the web sign-in and by every DAV request: DAV clients may connect before any web sign-in.

        The folders of the profile are set once the personal calendar and address book exist: the profile of
        an onboarded user is read once, without reading the onboarding lock.

        :param user: The authenticated user
        :type user: User
        :param cache: The cache client keeping the onboarding lock
        :type cache: ClientRedis
        :raises RequestException: When a step fails, or when the onboarding runs too long in another request
        """
        try:
            self.module_user_profile.get_user_profile(user)
            if user.folders:
                return
        except RequestException as ex:
            if ex.error is not err.ERROR_USER_PROFILE_NOT_FOUND:
                raise
        self._onboard_user(user=user, cache=cache)
        self.module_user_profile.get_user_profile(user)

    def _onboard_user(self, user: User, cache: ClientRedis) -> None:
        """
        Create the profile, the personal calendar and address book and the special mail folders of a user
        signing in for the first time. Clients adding an account often send several requests at once: the
        first one onboards the user under a lock, the others wait for it.
        """
        uid: str = user.uid
        lock_key: str = cs.ONBOARDING_LOCK_PREFIX + uid
        deadline: float = monotonic() + cs.ONBOARDING_WAIT_TIMEOUT
        InterfaceAuthUser._wait_onboarding_end(cache=cache, lock_key=lock_key, deadline=deadline)
        if self.module_user_profile.is_user_profile_present(uid):
            return
        lock_token: str = generate_uuid()
        if not cache.set(key=lock_key, value=lock_token, ttl=cs.ONBOARDING_LOCK_TTL, nx=True):
            InterfaceAuthUser._wait_onboarding_end(cache=cache, lock_key=lock_key, deadline=deadline)
            return
        try:
            # Another request may have onboarded the user between the check and the lock
            if self.module_user_profile.is_user_profile_present(uid):
                return
            # Settings of the user's domain (default ones if the domain has none): profile defaults, mail server...
            user_domain_settings: dict = ModuleAdminConfig(self.process).get_one_domain_setting(user.domain)["settings"]
            module_user_profile: ModuleUserProfile = ModuleUserProfile(self.process, user_domain_settings)
            module_user_profile.create_user_profile(user)
            raw_gen: dict = module_user_profile.get_partial_user_preferences(
                uid, UserGeneralSettings.subparent.lower()
            )
            user_tz: str = raw_gen.get(UserGeneralSettings.subparent, {}).get("SOGO_U_TIMEZONE", "UTC")
            personal_calendar: CalCalendar = (
                self._onboard_resource_calendar(user=user, user_domain_settings=user_domain_settings, user_tz=user_tz)
                if user.user_class == cs.USER_CLASS_RES
                else self._module_calendar.create_personal_calendar(uid, tz=user_tz)
            )
            personal_addressbook: CardAddressBook = self._module_contact.create_personal_addressbook(uid)
            # Update the folders column with the personal calendar and addressbook keys
            if personal_calendar.key and personal_addressbook.key:
                module_user_profile.update_user_folders(
                    uid=uid, calendar_key=personal_calendar.key, addressbook_key=personal_addressbook.key
                )
            mail_settings: MailSettingsObj = MailSettingsObj(user_domain_settings[MailSettings.subparent])
            module_mail: ModuleMail = ModuleMail(user=user, mail_settings=mail_settings, process_setting=self.process)
            module_mail.create_special_folders_if_not_exist(cs.DEFAULT_IDENTITY_KEY_VALUE)
        finally:
            if cache.get(lock_key, expected_type=str) == lock_token:
                cache.delete(lock_key)

    def _onboard_resource_calendar(self, user: User, user_domain_settings: dict, user_tz: str) -> CalCalendar:
        """
        Personal calendar of a resource logging in for the first time, created as on its first booking: flagged
        as a resource calendar (its "anyone" share means the users who find it) and shared with its default ACL.
        Created as a plain user calendar, nobody could see, and so book, the resource.

        :param user: The resource logging in
        :type user: User
        :param user_domain_settings: Settings of its domain
        :type user_domain_settings: dict
        :param user_tz: Its timezone, used only if it cannot be found in the user sources
        :type user_tz: str
        :return: Its personal calendar
        :rtype: CalCalendar
        """
        user_sources: ModuleUserSource = ModuleUserSource.init_from_domain_settings(user_domain_settings)
        found = user_sources.find_resources_by_uid(user, [user.uid], apply_visibility=False).get(user.uid)
        if found is None:
            # Not readable here (a user source binding as the user...): flagged, its share is set by an administrator
            logger_api.warning("Resource %s logging in not found in the user sources: calendar created without share", user.uid)
            return self._module_calendar.create_personal_calendar(user.uid, tz=user_tz, is_resource=True)
        calendar, _ = self._module_calendar.ensure_resource_calendar(to_calendar_resource(found))
        return calendar

    @staticmethod
    def _wait_onboarding_end(cache: ClientRedis, lock_key: str, deadline: float) -> None:
        """Wait for the onboarding run by another request to release its lock, and raise
        ERROR_LOGIN_ONBOARDING_RUNNING if it still runs at the deadline (``monotonic()`` clock)."""
        while cache.get(lock_key, expected_type=str) is not None:
            if monotonic() >= deadline:
                raise RequestException(error=err.ERROR_LOGIN_ONBOARDING_RUNNING)
            sleep(cs.ONBOARDING_WAIT_STEP)

    def logout(self, voucher_data: str, redirect: str = "") -> tuple[dict, int]:
        """
        Revoke the session associated with the given voucher.
        For a SSO user, its tokens are also revoked on the identity provider, and location is the url where the UI
        must send the browser to end the session on the identity provider (SOGO_D_OPENID_ENDSESSION_ENABLED), empty if none.

        :param voucher_data: The raw JWT token from the Authorization header
        :type voucher_data: str
        :param redirect: UI url where the identity provider sends the user back after its logout, empty for none
        :type redirect: str
        :return: Tuple containing the API response dict ({"location": str}) and HTTP status code
        :rtype: tuple[dict, int]
        """
        try:
            self.module_auth.logout_user(voucher_data)
        except RequestException as e:
            return create_api_base_response(None, e.error)
        #self.user is the user of this voucher, checked (and its token refreshed if needed) by the before_request
        location = self.module_auth.logout_from_identity_provider(self.user, redirect)
        return create_api_base_response({"location": location})

