from __future__ import annotations
from typing import TYPE_CHECKING
import hmac

from redis.exceptions import RedisError

from app.auth.User import UserAnonymous
from app.config.settings.DomainSettings import AuthSettings, AuthSettingsObj, UserSourceSettings, UserSourceSettingsObj
from app.config.settings.SystemSettings import SystemSettings, SystemSettingsObj
from app.module.auth.ModuleAuth import ModuleAuth
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.exceptions import PasswordChangeException, SogoException
from app.utils.logger.logger import logger_audit, logger_auth

if TYPE_CHECKING:
    from app.auth.User import User
    from app.config.settings.ProcessSetting import ProcessSetting


class InterfaceUserPassword:
    """
    Interface for the password change made by the user (preferences -> security)
    """

    def __init__(self, process_settings: ProcessSetting, system: dict, default_domain: dict, user: User):
        self.user = user
        default_us = {source_id: UserSourceSettingsObj(source)
                      for source_id, source in default_domain[UserSourceSettings.subparent].items()}
        self.module_auth = ModuleAuth(process_settings, SystemSettingsObj(system[SystemSettings.subparent]),
                                      AuthSettingsObj(default_domain[AuthSettings.subparent]), default_us, default_domain)

    def change_password(self, old_password: str, new_password: str, ip: str | None = None) -> tuple[dict, int]:
        """
        Change the password of the user, who stays logged in. Its other sessions are revoked: they hold the old
        password, and would send it again until the account is locked.

        :param old_password: Current password, typed again by the user
        :type old_password: str
        :param new_password: New password
        :type new_password: str
        :param ip: client IP, for the audit log
        :type ip: str | None
        :return: Tuple containing the API response dict and HTTP status code
        :rtype: tuple[dict, int]
        """
        user = self.user
        if isinstance(user, UserAnonymous) or not user.authenticated:
            return create_api_base_response(None, err.ERROR_AUTHENTICATED_ROUTE)
        try:
            self._change_password(old_password, new_password)
        except PasswordChangeException as ex:
            logger_audit.warning("event=password_change_refused uid=%s ip=%s source=%s error=%s data=%s",
                                 user.uid, ip, user.source_id, ex.error.c, ex.data)
            return create_api_base_response(ex.data, ex.error)
        except SogoException as ex:
            # Raised before the password is sent to the user source
            if ex.error is err.ERROR_LOGIN_BLOCKED:
                return create_api_base_response(None, ex.error)
            logger_auth.error("Password change of %s failed: %s (%s)", user.uid, ex, ex.error.c)
            return create_api_base_response(None, err.ERROR_PWD_CHANGE_FAILED)
        logger_audit.info("event=password_changed uid=%s ip=%s source=%s", user.uid, ip, user.source_id)
        self._update_sessions(new_password)
        return create_api_base_response(None)

    def _change_password(self, old_password: str, new_password: str) -> None:
        """
        Check that the user can change its password, then change it in its user source

        :raises SogoException: If the change is refused or failed
        """
        user = self.user
        if user.auth_kind != cs.AUTH_KIND_PLAIN:
            raise PasswordChangeException(err.ERROR_PWD_CHANGE_SSO)
        # Same domain, user sources and failed logins as the login of this session. Raises if the login is blocked
        _, user_sources = self.module_auth.get_user_and_domain_user_sources(user.login, old_password, user.login_domain)
        auth_settings = self.module_auth.login_auth_settings
        if auth_settings is None or not auth_settings.SOGO_D_PWD_CHANGE_ENABLED:
            raise PasswordChangeException(err.ERROR_PWD_CHANGE_DISABLED)

        # The password of the session was just checked by the user source (before_request). Comparing with it first means
        # that a typing error is not a failed bind: it cannot lock the account on the LDAP server
        if not hmac.compare_digest(old_password.encode(), user.password.encode()):
            self.module_auth.record_login_result(user.login, user.login_domain, False)
            raise PasswordChangeException(err.ERROR_PWD_WRONG_CURRENT)
        ModuleUserSource(user_sources).change_password(user, old_password, new_password)
        self.module_auth.record_login_result(user.login, user.login_domain, True)

    def _update_sessions(self, new_password: str) -> None:
        """
        Keep the new password in this session, or its next request would fail, and revoke the other ones.
        The password is already changed: an error here is only logged.
        """
        user = self.user
        user.password = new_password
        try:
            if not self.module_auth.save_user_session(user):
                logger_auth.warning("Session of %s ended during its password change", user.uid)
            revoked = self.module_auth.end_other_sessions(user)
            logger_audit.info("event=sessions_revoked uid=%s revoked=%s", user.uid, revoked)
        except (RedisError, SogoException) as ex:
            logger_auth.error("Password of %s changed, but its sessions are not updated: %s", user.uid, repr(ex))
