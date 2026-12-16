from marshmallow import Schema, fields, validate

from app.utils.api.ApiBaseResponse import ApiBaseResponse


class AuthUserGetMechSchema(Schema):
    """
    Data schema of the query for /mode
    """
    username = fields.String(required=True)
    #UI url where the user is sent back after a SSO login, must be under one of SOGO_D_OPENID_ALLOW_REDIRECT
    redirect = fields.String(load_default="", dump_default="")
    #Domain picked on the login page, one of SOGO_S_LOGIN_DOMAINS (GET /system): username is then the login without domain
    domain = fields.String(load_default="", dump_default="")

class AuthUserLogoutSchema(Schema):
    """
    Data schema of the query for /logout
    """
    #UI url where the identity provider sends the user back after its logout (SSO with SOGO_D_OPENID_ENDSESSION_ENABLED),
    #its origin must be one of SOGO_D_OPENID_ALLOW_REDIRECT
    redirect = fields.String(load_default="", dump_default="")

class AuthUserBasicPostSchema(Schema):
    """
    Data schema of the result for /dynamic-form
    """
    username = fields.String(required=True)
    password = fields.String(required=True)
    #Domain picked on the login page, one of SOGO_S_LOGIN_DOMAINS (GET /system): username is then checked as typed
    #in the user sources of this domain (e.g. "john" + "acme.com")
    domain = fields.String(load_default="", dump_default="")

    @classmethod
    def example(cls) -> dict:
        """
        Example for the POST login

        :return: _description_
        :rtype: dict
        """
        return {
            "username": "sogo-tests1@example.org",
            "password": "sogo"
        }


class AuthUserMfaCodeSchema(Schema):
    """
    Body with the code of the second factor
    """
    code = fields.String(required=True, validate=validate.Length(min=1, max=64))

    @classmethod
    def example(cls) -> dict:
        """
        Example for POST /auth/mfa/verify
        """
        return {"code": "123456"}
