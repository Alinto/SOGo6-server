from __future__ import annotations
from typing import TYPE_CHECKING
import hmac

from app.auth.User import UserAnonymous
from app.auth.service.VoucherUserService import VoucherUserService
from app.config.settings.DomainSettings import AuthSettings, AuthSettingsObj
from app.module.auth.mfa.MfaProvider import MfaContext
from app.module.auth.mfa.ModuleMfa import ModuleMfa
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.exceptions import BugException, RequestException
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.logger.logger import logger_mfa

if TYPE_CHECKING:
    from app.auth.User import User
    from app.auth.service.VoucherMfaService import MfaSession
    from app.config.settings.ProcessSetting import ProcessSetting


class InterfaceUserMfa:
    """
    Interface for the user MFA endpoints (preferences -> security, and forced enrollment).

    The caller is either an authenticated user, or an MFA session at stage enroll
    (the access control in create_app only lets the enroll stage reach POST /mfa and POST /mfa/confirm).
    """

    def __init__(self, process_settings: ProcessSetting, user_domain: dict, user: User,
                 mfa_session: MfaSession | None = None, voucher_data: str | None = None):
        """
        :param voucher_data: raw voucher of the request, used to keep the current user session
                             when the other sessions are revoked
        :type voucher_data: str | None
        """
        self.process_settings = process_settings
        self.user = user
        self.mfa_session = mfa_session
        self.voucher_data = voucher_data
        auth_settings = AuthSettingsObj(user_domain.get(AuthSettings.subparent, {}))
        self.module_mfa = ModuleMfa(process_settings, auth_settings)

        self.ctx: MfaContext | None = None
        self.enroll_session: MfaSession | None = None
        if user is not None and not isinstance(user, UserAnonymous) and user.authenticated:
            self.ctx = MfaContext(uid=user.uid, mail=user.mail, auth_settings=auth_settings)
        elif mfa_session is not None and mfa_session.stage == cs.MFA_STAGE_ENROLL:
            self.ctx = MfaContext(uid=mfa_session.uid, mail=mfa_session.mail, auth_settings=auth_settings)
            self.enroll_session = mfa_session

    def _current_session_key(self) -> str | None:
        """
        Cache key of the current user session, None if unknown (then every session is revoked,
        the current one included: the safe side)
        """
        if self.enroll_session is not None or not self.voucher_data:
            return None
        try:
            return VoucherUserService(self.process_settings).get_redis_session_key_from_voucher(self.voucher_data)
        except RequestException:
            logger_mfa.warning("Cannot read the current session key, every session of %s will be revoked",
                               self.ctx.uid if self.ctx else None)
            return None

    def _check_session_password(self, password: str) -> bool:
        """
        Compare the password given with the one of the current session (typed at login).
        A stolen voucher does not give the password: it is encrypted in the cache with a key
        only found in the voucher, and never returned by the API.
        """
        expected = getattr(self.user, "password", "") or ""
        return bool(expected) and hmac.compare_digest(password.encode("utf-8"), expected.encode("utf-8"))

    def get_status(self) -> tuple[dict, int]:
        """
        Return the MFA state of the user: allowed methods, enforcement, active method (never the secret)
        """
        if self.ctx is None:
            return create_api_base_response(None, err.ERROR_AUTHENTICATED_ROUTE)
        try:
            ret = self.module_mfa.get_status(self.ctx.uid)
        except (RequestException, BugException) as ex:
            return create_api_base_response(None, ex.error)
        return create_api_base_response(ret)

    def begin_enrollment(self, provider_id: str | None, current_code: str | None, ip: str | None,
                         password: str | None = None) -> tuple[dict, int, dict]:
        """
        Start the setup of a method. TOTP: returns the otpauth:// URI (to render as a QR code)
        and the secret for manual entry. The response must not be cached.

        From a user session, the first method requires the password (a stolen session must not
        be able to bind the account to another device). Not in the forced enrollment: the password
        has just been checked at login.
        """
        no_store = {"Cache-Control": "no-store"}
        if self.ctx is None:
            return *create_api_base_response(None, err.ERROR_AUTHENTICATED_ROUTE), no_store
        try:
            check_password = self._check_session_password if self.enroll_session is None else None
            ret = self.module_mfa.begin_enrollment(self.ctx, provider_id, current_code, ip,
                                                   password=password, check_password=check_password)
        except (RequestException, BugException) as ex:
            return *create_api_base_response(None, ex.error), no_store
        return *create_api_base_response(ret), no_store

    def confirm_enrollment(self, code: str, ip: str | None) -> tuple[dict, int]:
        """
        Save the pending method after one valid code and revoke the other sessions of the user.
        From the forced enrollment (MFA session), the user session is issued right away:
        the code just checked is the second factor.
        """
        if self.ctx is None:
            return create_api_base_response(None, err.ERROR_AUTHENTICATED_ROUTE)
        try:
            status = self.module_mfa.confirm_enrollment(self.ctx, code, ip, self.enroll_session,
                                                        keep_session_key=self._current_session_key())
            if self.enroll_session is not None:
                return create_api_base_response(self.module_mfa.finish_enrollment_login(self.enroll_session))
        except (RequestException, BugException) as ex:
            return create_api_base_response(None, ex.error)
        return create_api_base_response(status)

    def disable(self, code: str, ip: str | None) -> tuple[dict, int]:
        """
        Remove the method of the user (refused when MFA is enforced). The other sessions are revoked.
        """
        if self.ctx is None or self.enroll_session is not None:
            return create_api_base_response(None, err.ERROR_AUTHENTICATED_ROUTE)
        try:
            self.module_mfa.disable(self.ctx, code, ip, keep_session_key=self._current_session_key())
            ret = self.module_mfa.get_status(self.ctx.uid)
        except (RequestException, BugException) as ex:
            return create_api_base_response(None, ex.error)
        return create_api_base_response(ret)
