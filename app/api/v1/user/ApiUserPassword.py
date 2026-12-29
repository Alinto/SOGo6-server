from __future__ import annotations

from flask import g, request
from flask.views import MethodView
from flask.typing import ResponseReturnValue
from flask_smorest import Blueprint

from app.interface.user.InterfaceUserPassword import InterfaceUserPassword
from app.utils.logger.logger import logger_api

from .schema import userPassword as sch


blp = Blueprint("Password", __name__, url_prefix="/password")


@blp.before_request
def init_user_password() -> None:
    """
    Init the interface
    """
    logger_api.debug("Calling before_request for ApiUserPassword")
    g.inter = InterfaceUserPassword(process_settings=g.process_settings, system=g.system_settings,
                                    default_domain=g.default_domain_settings, user=g.user)


@blp.route("")
class ApiUserPassword(MethodView):
    """
    Action, password change by the user
    """

    @blp.arguments(sch.UserPasswordSchema, example=sch.UserPasswordSchema.example(), error_status_code=400)
    @blp.response(200)
    def post(self, new_data: dict) -> ResponseReturnValue:
        """
        Action, change the password of the user in its user source (SOGO_D_PWD_CHANGE_ENABLED).

        The voucher does not change and stays valid. The other sessions of the user are revoked.
        A refused password is a 400, with the reason in `data`:
        - S000932: `password` is not the current password
        - S000933: same password
        - S000934: `{"violations": ["len_min", ...]}`, rules of US_DB_PWD_* not followed
        - S000935: `{"ppolicy": "passwordInHistory"}`, refused by the LDAP server

        S000938 (500): sent but not confirmed, the password may be the old or the new one.
        """
        interface_api: InterfaceUserPassword = g.inter
        return interface_api.change_password(new_data["password"], new_data["new_password"], request.remote_addr)
