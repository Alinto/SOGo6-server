from __future__ import annotations
from typing import TYPE_CHECKING, cast

from flask import g, redirect as flask_redirect, request, url_for, Response
from flask.views import MethodView
from flask.typing import ResponseReturnValue
from flask_smorest import Blueprint

from app.config.settings.SystemSettings import SystemSettingsObj
from app.interface.auth.InterfaceAuthUser import InterfaceAuthUser
from app.utils.logger.logger import logger_api

from .schema import authUser as sch

if TYPE_CHECKING:
    from app.config.settings.ProcessSetting import ProcessSetting


blp = Blueprint("Auth", __name__, url_prefix="/auth")

#Endpoint of the SSO callback, by SOGO_D_AUTH_TYPE
SSO_CALLBACK_ENDPOINTS = {
    "openid": ".ApiAuthUserCallbackOpenid",
}


def build_sso_callback_url(kind:str, domain:str) -> str:
    """
    Return the full url of the SSO callback for this kind and domain.
    This is the redirect_uri given to the identity provider.

    :param kind: SOGO_D_AUTH_TYPE of the domain
    :type kind: str
    :param domain: Domain of the user
    :type domain: str
    :return: The callback url, empty if this kind has no callback (plain)
    :rtype: str
    """
    endpoint = SSO_CALLBACK_ENDPOINTS.get(kind)
    if endpoint is None:
        return ""
    return url_for(endpoint, domain=domain, _external=True)


@blp.before_request
def init_admin_config() -> None:
    """
    Init the interface and others if needed 
    """
    logger_api.debug("Calling before_request for ApiAdminConfig")
    process: ProcessSetting = g.process_settings
    system_settings: dict = g.system_settings
    default_domain: dict = g.default_domain_settings
    interface_api = InterfaceAuthUser(process, system_settings, default_domain, user=g.user)
    g.inter = interface_api


@blp.route("/mode")
class ApiAuthUserMode(MethodView):
    """
    Action

    Return the authnetication mode for this user
    """
    @blp.arguments(sch.AuthUserGetMechSchema, location='query', as_kwargs=True, error_status_code=400)
    @blp.response(200)
    def get(self, username:str, redirect:str, domain:str) -> ResponseReturnValue:
        """
        Action, return the url location of the login system for this username.
        redirect is only useful for SSO that needs callback: UI url where the user is sent back after the login,
        it must be under one of SOGO_D_OPENID_ALLOW_REDIRECT. The API does not bind the login to the browser:
        the UI must put a nonce of its own in this url and check it when the user comes back (login CSRF).
        """
        interface_api: InterfaceAuthUser = g.inter
        # build_sso_callback_url is the function used to construct the full SSO callback URL for the given kind and domain
        # It is determined by the kind of SSO and the domain, ensuring the correct callback URL is used.
        return interface_api.get_login_mech(username, redirect, build_sso_callback_url, domain)


@blp.route("/login")
class ApiAuthUserLogin(MethodView):
    """
    Action, plain login for user
    """

    @blp.arguments(sch.AuthUserBasicPostSchema, example=sch.AuthUserBasicPostSchema.example(), error_status_code=400)
    @blp.response(200)
    def post(self, new_data:dict) -> ResponseReturnValue:
        """
        Action, Authenticate the user for plain mode.
        If already authenticated as this user, the JWT token from the Authorization header is returned.
        """
        auth_header = request.authorization
        voucher_data: str = ""
        if auth_header and auth_header.token:
            voucher_data = auth_header.token
        interface_api : InterfaceAuthUser = g.inter
        return interface_api.plain_login(new_data, voucher_data, request.remote_addr)


@blp.route("/mfa/verify")
class ApiAuthUserMfaVerify(MethodView):
    """
    Action, second step of the login: check the code of the second factor.

    Only reachable with an MFA voucher (returned by /auth/login with `mfa_required`) in the
    Authorization header. On success the MFA session is deleted and the user session is issued.
    """

    @blp.arguments(sch.AuthUserMfaCodeSchema, example=sch.AuthUserMfaCodeSchema.example(), error_status_code=400)
    @blp.response(200)
    def post(self, new_data: dict) -> ResponseReturnValue:
        """
        Action, check the MFA code and return the user voucher (jwt_token).
        After SOGO_D_LOGIN_MFA_MAX_ATTEMPTS wrong codes (5 by default) the MFA session is deleted,
        error S000231 (401): the user must log in again.
        S000220 (429, rate limit per user/IP) keeps the MFA session.
        """
        interface_api: InterfaceAuthUser = g.inter
        return interface_api.mfa_verify(g.get("mfa_session"), new_data["code"], request.remote_addr)


@blp.route("/callback/openid/<string:domain>")
class ApiAuthUserCallbackOpenid(MethodView):
    """
    Action, is the callback for openid SSO
    """

    @blp.response(302)
    def get(self, domain:str) -> ResponseReturnValue:
        """
        Action, Callback for this domain when doing openid SSO.
        The query parameters are given by the openid server (code, or error and error_description)
        Redirect to the UI url given to /mode with #token=<jwt token>, or #error=<error code>.
        If the UI url is unknown (invalid state), return the error.
        """
        interface_api : InterfaceAuthUser = g.inter
        ret = interface_api.sso_callback("openid", domain, request.args.to_dict(), build_sso_callback_url)
        if isinstance(ret, str):
            return flask_redirect(ret, 302)
        return ret


@blp.route("/logout")
class ApiAuthUserLogout(MethodView):
    """
    Action, revoke the current user session
    """

    @blp.arguments(sch.AuthUserLogoutSchema, location='query', as_kwargs=True, error_status_code=400)
    @blp.response(200)
    def post(self, redirect:str) -> ResponseReturnValue:
        """
        Action, logout the authenticated user by revoking the session associated
        with the JWT token present in the Authorization header.
        For a SSO user, the tokens are revoked on the identity provider, and data.location is the url where the UI
        must send the browser to also end the session on the identity provider (empty if none, see SOGO_D_OPENID_ENDSESSION_ENABLED).
        redirect is where the identity provider sends the user back after its logout.
        """
        auth_header = request.authorization
        voucher_data: str = ""
        if auth_header and auth_header.token:
            voucher_data = auth_header.token
        interface_api: InterfaceAuthUser = g.inter
        return interface_api.logout(voucher_data, redirect)
