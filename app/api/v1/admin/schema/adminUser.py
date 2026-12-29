from marshmallow import Schema, fields, validates_schema, ValidationError

from app.utils.api.ApiBaseResponse import ApiBaseResponse
from app.utils import redis_keys as rk
from app.utils.maths.sogo_hash import is_uuid


class AdminUserActiveSchema(ApiBaseResponse):
    """
    Schema for GET /users/active response.
    Returns the list of currently active users with their last activity timestamp.
    """
    data = fields.List(fields.Dict(), required=False, allow_none=True)

    @staticmethod
    def sort_by_values() -> set:
        """
        return values available for sorting by
        """
        return {"uid", "domain", "last_activity"}

    @classmethod
    def example(cls) -> dict:
        """
        Example response for active users list.

        :return: Example active users response
        :rtype: dict
        """
        return {
            "error_code": "S000000",
            "error_msg": "No Error",
            "data": [
                {
                    "uid": "jdoe@example.org",
                    "domain": "example.org",
                    "last_activity": "1775049291",
                    "session_key": "user_session:abc123"
                },
                {
                    "uid": "jsmith@example.org",
                    "domain": "example.org",
                    "last_activity": "1775049289",
                    "session_key": "user_session:def456"
                }
            ]
        }


class AdminUserRevokeSchema(ApiBaseResponse):
    """
    Schema for POST /users/revoke response.
    Returns the number of sessions that were revoked.
    """
    data = fields.Dict(required=False, allow_none=True)

    @classmethod
    def example(cls) -> dict:
        """
        Example response for a revoke call.

        :return: Example revoke response
        :rtype: dict
        """
        return {
            "error_code": "S000000",
            "error_msg": "No Error",
            "data": {
                "revoked": 2
            }
        }


def _is_session_key(key: str) -> None:
    """Only the key of a user session can be revoked: any other Redis key (lock, job, MFA...) is refused."""
    if not (key.startswith(rk.USER_SESSION) and is_uuid(key[len(rk.USER_SESSION):])):
        raise ValidationError(f"Not a user session key ({rk.USER_SESSION}<id>): {key}")


class AdminUserRevokeBodySchema(Schema):
    """
    Schema for POST /users/revoke request body.
    Exactly one of ``uid`` or ``redis_key`` must be provided.
    """
    uid = fields.List(fields.String(), load_default=None, metadata={"description": "List of UIDs to revoke"})
    redis_key = fields.List(fields.String(validate=_is_session_key), load_default=None,
                            metadata={"description": "List of Redis keys of user sessions to revoke (user_session:<id>)"})

    @validates_schema
    def validate_exclusive_fields(self, data: dict, **kwargs: object) -> None:
        """
        Ensure exactly one of ``uid`` or ``redis_key`` is provided.
        """
        has_uid = data.get("uid") is not None
        has_key = data.get("redis_key") is not None
        if has_uid == has_key:
            raise ValidationError("Exactly one of 'uid' or 'redis_key' must be provided.")

    @classmethod
    def example(cls) -> dict:
        """
        Example request body for a revoke call.

        :return: Example revoke request body
        :rtype: dict
        """
        return {
            "uid": [
                "jdoe@example.org",
                "jsmith@example.org"
            ]
        }


class AdminUserInactiveBodySchema(Schema):
    """
    Schema for POST /users/inactive request body.
    Contains a Unix timestamp; sessions whose last activity is older than
    this value will be revoked.
    """
    timestamp = fields.Integer(
        required=True,
        metadata={"description": "Unix timestamp. Sessions with last activity ≤ this value are revoked."},
    )

    @classmethod
    def example(cls) -> dict:
        """
        Example request body for an inactive revoke call.

        :return: Example inactive revoke request body
        :rtype: dict
        """
        return {
            "timestamp": 1774283186
        }


class AdminUserInactiveSchema(ApiBaseResponse):
    """
    Schema for POST /users/inactive response.
    Returns the number of inactive sessions that were revoked.
    """
    data = fields.Dict(required=False, allow_none=True)

    @classmethod
    def example(cls) -> dict:
        """
        Example response for an inactive revoke call.

        :return: Example inactive revoke response
        :rtype: dict
        """
        return {
            "error_code": "S000000",
            "error_msg": "No Error",
            "data": {
                "revoked": 5
            }
        }
