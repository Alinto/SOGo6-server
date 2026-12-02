from marshmallow import Schema, ValidationError, fields, validate, validates_schema
from webargs.fields import DelimitedList

from app.utils.api.ApiBaseResponse import ApiBaseResponse

_KEY_EXAMPLE = {
    "hash": "3f2a9c0d8b7e6a5f4e3d2c1b0a998877",
    "scope": "own",
    "source": "import",
    "protocol": "smime",
    "account_id": "0",
    "email": "alice@example.org",
    "emails": ["alice@example.org"],
    "fingerprint": "58c3adf7ba575cb04fec6e8a2fa12f4eaee7086f537c7d857396802e41d58fab",
    "expires_at": 1827502568,
    "created_at": 1795966568,
    "metadata": {"subject": "CN=Alice", "issuer": "CN=Example CA", "serial": "407f7c95", "algo": "RSA-2048",
                 "not_before": 1795966568, "can_encrypt": True, "protection": "server"},
}


class SmimeImportSchema(Schema):
    """multipart/form-data of a PKCS#12 import. Only the file is read by the schema, ``password`` is a form field."""
    file = fields.Raw(required=True, metadata={"type": "string", "format": "binary", "description": ".p12/.pfx file (64 KiB max)"})
    password = fields.String(required=False, metadata={"description": "Form field: password of the PKCS#12 file, never stored"})


class ContactKeyImportSchema(Schema):
    """multipart/form-data of a correspondent key import. Only the file is read by the schema, ``email`` is a form field."""
    file = fields.Raw(required=True, metadata={"type": "string", "format": "binary", "description": ".cer/.pem/.asc file (64 KiB max)"})
    email = fields.String(required=False, metadata={"description": "Form field: address to file the key under, default to the first one of the key"})


class PgpKeySchema(Schema):
    """Body of POST /mailboxes/<account_id>/keys/pgp: import an armored secret key, or generate a key."""
    armored = fields.String(required=False, load_default=None, allow_none=True, validate=validate.Length(max=65536),
                            metadata={"description": "ASCII-armored OpenPGP secret key"})
    passphrase = fields.String(required=False, load_default="", metadata={"description": "Passphrase of the secret key"})
    generate = fields.Boolean(required=False, load_default=False, metadata={"description": "Generate an Ed25519/Cv25519 key for the account address"})

    @validates_schema
    def validate_one_of(self, data: dict, **_kwargs: dict) -> None:
        """Either armored or generate."""
        if bool(data.get("armored")) == bool(data.get("generate")):
            raise ValidationError("Give either 'armored' or 'generate': true")

    @classmethod
    def example(cls) -> dict:
        """Example"""
        return {"generate": True}


class DeleteOwnKeyQuerySchema(Schema):
    """Query of DELETE /mailboxes/<account_id>/keys/<hash>."""
    confirm = fields.Boolean(load_default=False, metadata={"description": "Must be true: the mails encrypted for this key become unreadable"})


class ContactKeysQuerySchema(Schema):
    """Query of GET /keys/contacts."""
    protocol = fields.String(load_default=None, allow_none=True, validate=validate.OneOf(["smime", "pgp"]))


class LookupQuerySchema(Schema):
    """Query of GET /keys/lookup."""
    protocol = fields.String(required=True, validate=validate.OneOf(["smime", "pgp"]))
    emails = DelimitedList(fields.String(), required=True, validate=validate.Length(min=1, max=100),
                                  metadata={"description": "Comma separated addresses (100 max)"})


class KeyResponseSchema(ApiBaseResponse):
    """One key (never the private part)."""
    data = fields.Dict(required=False, allow_none=True)

    @classmethod
    def example(cls) -> dict:
        """Example"""
        return {"error_code": "S000000", "error_msg": "No Error", "data": _KEY_EXAMPLE}


class KeyListResponseSchema(ApiBaseResponse):
    """List of keys (never the private part)."""
    data = fields.List(fields.Dict(), required=False, allow_none=True)

    @classmethod
    def example(cls) -> dict:
        """Example"""
        return {"error_code": "S000000", "error_msg": "No Error", "data": [_KEY_EXAMPLE]}


class LookupResponseSchema(ApiBaseResponse):
    """For each address: true if a usable encryption key is known."""
    data = fields.Dict(keys=fields.String(), values=fields.Boolean(), required=False, allow_none=True)

    @classmethod
    def example(cls) -> dict:
        """Example"""
        return {"error_code": "S000000", "error_msg": "No Error", "data": {"alice@example.org": True, "bob@example.net": False}}


class EmptyResponseSchema(ApiBaseResponse):
    """No data."""
    data = fields.Dict(required=False, allow_none=True)
