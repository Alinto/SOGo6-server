from marshmallow import Schema, ValidationError, fields, validate

#: Longer passwords are refused before any hash is computed
PASSWORD_MAX_LEN = 512


def _refuse_nul(value: str) -> None:
    """
    A NUL character cannot be stored by PostgreSQL, and ends the string for crypt and some LDAP servers
    """
    if "\x00" in value:
        raise ValidationError("NUL character not allowed.")


class UserPasswordSchema(Schema):
    """
    Body of POST /password. The values are kept as typed: a space is part of the password
    """
    password = fields.String(required=True, load_only=True, validate=[validate.Length(min=1, max=PASSWORD_MAX_LEN), _refuse_nul])
    new_password = fields.String(required=True, load_only=True, validate=[validate.Length(min=1, max=PASSWORD_MAX_LEN), _refuse_nul])

    @classmethod
    def example(cls) -> dict:
        """
        Example for POST /password
        """
        return {"password": "my current password", "new_password": "my new password"}
