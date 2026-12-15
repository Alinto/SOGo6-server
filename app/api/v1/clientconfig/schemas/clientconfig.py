from __future__ import annotations

from marshmallow import Schema, fields

from app.utils.api.ApiBaseResponse import ApiBaseResponse


class ClientConfigClientSchema(Schema):
    """A client the user can configure: "ios" and "macos" download a profile, "davx5" opens its link."""

    client = fields.String(metadata={"example": "davx5"})
    link = fields.String(metadata={"example": "davx5://jdoe%40example.org@dav.example.org/dav/jdoe%40example.org/"})


class ClientConfigServerSchema(Schema):
    """A mail server to type in a client."""

    host = fields.String(metadata={"example": "imap.example.org"})
    port = fields.Integer(metadata={"example": 993})
    security = fields.String(metadata={"example": "SSL/TLS"})
    username = fields.String(metadata={"example": "jdoe@example.org"})


class ClientConfigMailSchema(Schema):
    """The mail account to type in a client."""

    imap = fields.Nested(ClientConfigServerSchema)
    smtp = fields.Nested(ClientConfigServerSchema)


class ClientConfigDavSchema(Schema):
    """A CalDAV or CardDAV account to type in a client."""

    url = fields.String(metadata={"example": "https://dav.example.org/dav/jdoe@example.org/"})
    username = fields.String(metadata={"example": "jdoe@example.org"})


class ClientConfigManualSchema(Schema):
    """The parameters to type in a client that configures nothing by itself, null for an account not given."""

    mail = fields.Nested(ClientConfigMailSchema, allow_none=True)
    caldav = fields.Nested(ClientConfigDavSchema, allow_none=True)
    carddav = fields.Nested(ClientConfigDavSchema, allow_none=True)


class ClientConfigListDataSchema(Schema):
    """The clients the user can configure, and the parameters to type in the other ones."""

    clients = fields.List(fields.Nested(ClientConfigClientSchema))
    manual = fields.Nested(ClientConfigManualSchema)


class ClientConfigListResponseSchema(ApiBaseResponse):
    """Response schema for the configuration of the clients."""

    data = fields.Nested(ClientConfigListDataSchema, allow_none=True)


class ClientConfigDownloadSchema(Schema):
    """The link that downloads a configuration profile, once."""

    url = fields.String(metadata={"example": "https://sogo.example.org/api/user/v1/client-configs/downloads/<token>"})
    expires_in = fields.Integer(metadata={"description": "Seconds the link lasts", "example": 300})


class ClientConfigDownloadResponseSchema(ApiBaseResponse):
    """Response schema for the download of a configuration profile."""

    data = fields.Nested(ClientConfigDownloadSchema, allow_none=True)
