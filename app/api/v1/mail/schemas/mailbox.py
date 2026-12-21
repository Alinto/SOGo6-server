from typing import Any
from marshmallow import Schema, ValidationError, fields, validate, post_load, validates_schema
from app.utils.api.ApiBaseResponse import ApiBaseResponse
from app.utils import constants as cs


class MailServerSchema(Schema):
    """
    Schema for incoming mail server configuration (IMAP/POP3)
    """
    server = fields.String(required=True, validate=validate.Length(min=1))
    port = fields.Integer(required=True, validate=validate.Range(min=1, max=65535))
    encryption = fields.String(
        required=True,
        validate=validate.OneOf(cs.SOCK_ENC_LIST)
    )
    type_ = fields.String(
        load_default="imap",
        dump_default="imap",
        validate=validate.OneOf(["imap"]),
        data_key="type"
    )
    password = fields.String(required=True, validate=validate.Length(min=1))
    username = fields.String(required=True, validate=validate.Length(min=1))
    auth_mech = fields.String(
        required=False,
        allow_none=True,
        validate=validate.OneOf(["plain", "login", "xoauth2"])
    )

    @post_load
    def change_type(self, item: dict, many:bool, **kwargs: dict) -> dict:
        """
        Simply change the type name after a load
        """
        item["type"] = item.pop("type_")
        return item

    @classmethod
    def example(cls) -> dict:
        """Example data for mail server configuration.
        
        :return: Example mail server configuration
        :rtype: dict
        """
        return {
            "server": "imap.example.com",
            "port": 993,
            "encryption": "SSL/TLS",
            "type": "imap",
            "password": "secure_password",
            "username": "user@example.com",
            "auth_mech": "plain"
        }


class MailOutgoingSchema(Schema):
    """
    Schema for outgoing mail server configuration (SMTP)
    """
    server = fields.String(required=True, validate=validate.Length(min=1))
    port = fields.Integer(required=True, validate=validate.Range(min=1, max=65535))
    encryption = fields.String(
        required=True,
        validate=validate.OneOf(cs.SOCK_ENC_LIST)
    )
    password = fields.String(required=True, validate=validate.Length(min=1))
    username = fields.String(required=True, validate=validate.Length(min=1))
    auth_mech = fields.String(
        required=False,
        allow_none=True,
        validate=validate.OneOf(["plain", "login", "xoauth2"])
    )
    type_ = fields.String(
        required=True,
        validate=validate.OneOf(["smtp"]),
        data_key="type"
    )

    @post_load
    def change_type(self, item: dict, many:bool, **kwargs: dict) -> dict:
        """
        Simply change the type name after a load
        """
        item["type"] = item.pop("type_")
        return item

    @classmethod
    def example(cls) -> dict:
        """Example data for outgoing mail server configuration.
        
        :return: Example outgoing mail server configuration
        :rtype: dict
        """
        return {
            "server": "smtp.example.com",
            "port": 587,
            "encryption": "StartTLS",
            "password": "secure_password",
            "username": "user@example.com",
            "auth_mech": "plain",
            "type": "smtp"
        }


class SignatureSchema(Schema):
    """
    Schema for one signature of an identity
    """
    name = fields.String(required=True, validate=validate.Length(min=1))
    content = fields.String(required=True)
    isDefault = fields.Boolean(required=False, load_default=False)

    @classmethod
    def example(cls) -> dict:
        """Example data for signature.

        :return: Example signature
        :rtype: dict
        """
        return {
            "name": "Pro",
            "content": "<p>Best regards,<br>John Doe</p>",
            "isDefault": True
        }


class IdentitySchema(Schema):
    """
    Schema for email identity
    """
    mail = fields.Email(required=True)
    name = fields.String(required=True, validate=validate.Length(min=1))
    replyTo = fields.Email(required=False, allow_none=True)
    isDefault = fields.Boolean(required=False, load_default=False)
    signatures = fields.List(fields.Nested(SignatureSchema), required=False, load_default=list)

    @validates_schema
    def validate_signatures(self, data: dict, **_kwargs: Any) -> None:
        """
        Signature names must be unique and at most one signature can be the default one

        :raises ValidationError: If two signatures have the same name or several are default
        """
        signatures: list[dict] = data.get("signatures", [])
        names = [signature["name"] for signature in signatures]
        if len(names) != len(set(names)):
            raise ValidationError("Signature names must be unique", "signatures")
        if sum(1 for signature in signatures if signature.get("isDefault")) > 1:
            raise ValidationError("Only one signature can be the default one", "signatures")

    @classmethod
    def example(cls) -> dict:
        """Example data for identity.

        :return: Example identity
        :rtype: dict
        """
        return {
            "mail": "user@example.com",
            "name": "John Doe",
            "replyTo": "noreply@example.com",
            "isDefault": True,
            "signatures": [
                SignatureSchema.example(),
                {"name": "Short", "content": "<p>John</p>", "isDefault": False}
            ]
        }

class MailServerUpdateSchema(Schema):
    """
    Schema for incoming mail server configuration (IMAP/POP3)
    """
    server = fields.String(validate=validate.Length(min=1))
    port = fields.Integer(validate=validate.Range(min=1, max=65535))
    encryption = fields.String(validate=validate.OneOf(cs.SOCK_ENC_LIST))
    type_ = fields.String(
        validate=validate.OneOf(["imap"]),
        data_key="type"
    )
    password = fields.String(validate=validate.Length(min=1))
    username = fields.String(validate=validate.Length(min=1))
    auth_mech = fields.String(
        allow_none=True,
        validate=validate.OneOf(["plain", "login", "xoauth2"])
    )

    @post_load
    def change_type(self, item: dict, many:bool, **kwargs: dict) -> dict:
        """
        Simply change the type name after a load
        """
        if "type_" in item:
            item["type"] = item.pop("type_")
        return item

    @classmethod
    def example(cls) -> dict:
        """Example data for mail server configuration.
        
        :return: Example mail server configuration
        :rtype: dict
        """
        return {
            "server": "imap.example.com",
            "port": 993,
            "encryption": "SSL/TLS",
            "type": "imap",
            "password": "secure_password",
            "username": "user@example.com",
            "auth_mech": "plain"
        }


class MailOutgoingUpdateSchema(Schema):
    """
    Schema for outgoing mail server configuration (SMTP)
    """
    server = fields.String(validate=validate.Length(min=1))
    port = fields.Integer(validate=validate.Range(min=1, max=65535))
    encryption = fields.String(
        validate=validate.OneOf(cs.SOCK_ENC_LIST)
    )
    password = fields.String(validate=validate.Length(min=1))
    username = fields.String(validate=validate.Length(min=1))
    auth_mech = fields.String(
        allow_none=True,
        validate=validate.OneOf(["plain", "login", "xoauth2"])
    )
    type_ = fields.String(
        validate=validate.OneOf(["smtp"]),
        data_key="type"
    )

    @post_load
    def change_type(self, item: dict, many:bool, **kwargs: dict) -> dict:
        """
        Simply change the type name after a load
        """
        if "type_" in item:
            item["type"] = item.pop("type_")
        return item

    @classmethod
    def example(cls) -> dict:
        """Example data for outgoing mail server configuration.
        
        :return: Example outgoing mail server configuration
        :rtype: dict
        """
        return {
            "server": "smtp.example.com",
            "port": 587,
            "encryption": "StartTLS",
            "password": "secure_password",
            "username": "user@example.com",
            "auth_mech": "plain",
            "type": "smtp"
        }


class QuotaSchema(Schema):
    """
    Schema for mailbox quota information
    """
    storage_used = fields.Integer(required=True, metadata={"description": "Storage used in KB"})
    storage_limit = fields.Integer(required=True, metadata={"description": "Storage limit in KB (0 if unlimited)"})
    soft_quota_value = fields.Integer(required=True, metadata={"description": "Soft quota value from domain settings (SOGO_D_SOFT_EMAIL_QUOTA)"})

    @classmethod
    def example(cls) -> dict:
        return {
            "storage_used": 1024,
            "storage_limit": 512000,
            "soft_quota_value": 10000,
        }


class MailboxCreateSchema(Schema):
    """
    Schema for POST /mailboxes - Create a new external mailbox account
    The server will generate the account hash and identity hashes
    Identities are provided as a list instead of a dict
    """
    name = fields.String(required=True, validate=validate.Length(min=1))
    mail_server = fields.Nested(MailServerSchema, required=True)
    receipts = fields.Dict(required=False, load_default={})
    identities = fields.List(
        fields.Nested(IdentitySchema),
        required=True
    )
    certificates = fields.Dict(required=False, load_default={})
    mail_outgoing = fields.Nested(MailOutgoingSchema, required=True)

    @classmethod
    def example(cls) -> dict:
        """Example data for creating a mailbox.
        
        :return: Example mailbox creation payload
        :rtype: dict
        """
        return {
            "name": "External Account",
            "mail_server": {
                "server": "imap.example.com",
                "port": 993,
                "encryption": "None",
                "type": "imap",
                "password": "secure_password",
                "username": "user@example.com",
                "auth_mech": "plain"
            },
            "receipts": {},
            "identities": [
                {
                    "mail": "user@example.com",
                    "name": "John Doe",
                    "replyTo": "noreply@example.com",
                    "isDefault": True,
                    "signatures": [
                        {"name": "default", "content": "Best regards,\nJohn Doe", "isDefault": True},
                        {"name": "professional", "content": "Sincerely,\nJohn Doe", "isDefault": False}
                    ]
                },
                {
                    "mail": "user2@example.com",
                    "name": "John Doe",
                    "replyTo": "noreply@example.com",
                    "isDefault": False,
                    "signatures": []
                }
            ],
            "certificates": {},
            "mail_outgoing": {
                "server": "smtp.example.com",
                "port": 587,
                "encryption": "StartTLS",
                "password": "secure_password",
                "username": "user@example.com",
                "auth_mech": "plain",
                "type": "smtp"
            }
        }



class MailboxUpdateSchema(Schema):
    """
    Schema for PATCH /mailboxes/<account_id> - Update an existing mailbox
    Uses the same structure as MailboxCreateSchema (identities as a list)
    All fields are optional for partial updates
    """
    # Inherit all fields from MailboxCreateSchema but make them optional
    name = fields.String(required=False, validate=validate.Length(min=1))
    mail_server = fields.Nested(MailServerUpdateSchema, required=False)
    mail_outgoing = fields.Nested(MailOutgoingUpdateSchema, required=False)
    identities = fields.List(
        fields.Nested(IdentitySchema),
    )
    receipts = fields.Dict(required=False)
    certificates = fields.Dict(required=False)

    @classmethod
    def example(cls) -> dict:
        """Example data for updating a mailbox.
        
        :return: Example mailbox update payload
        :rtype: dict
        """
        return {
            "name": "Updated External Account",
            "mail_server": {
                "server": "imap.newserver.com",
                "port": 993,
                "encryption": "None",
                "type": "imap",
                "password": "new_secure_password",
                "username": "newuser@example.com",
                "auth_mech": "plain"
            },
            "receipts": {},
            "identities": [
                {
                    "mail": "newuser@example.com",
                    "name": "Jane Doe",
                    "replyTo": "noreply@example.com",
                    "isDefault": True,
                    "signatures": [{"name": "default", "content": "Kind regards,\nJane", "isDefault": True}]
                }
            ],
            "certificates": {},
            "mail_outgoing": {
                "server": "smtp.newserver.com",
                "port": 465,
                "encryption": "None",
                "password": "new_secure_password",
                "username": "newuser@example.com",
                "auth_mech": "plain",
                "type": "smtp"
            }
        }


class MailboxResponseSchema(ApiBaseResponse):
    """
    Schema for response when getting or creating a mailbox
    """
    data = fields.Dict(required=False, allow_none=True)

    @classmethod
    def example(cls) -> dict:
        """Example response for mailbox operations.
        
        :return: Example mailbox response
        :rtype: dict
        """
        return {
            "error_code": 0,
            "error_msg": "",
            "data": {
                "name": "External Account",
                "mail_server": {
                    "server": "imap.example.com",
                    "port": 993,
                    "encryption": "None",
                    "type": "imap",
                    "password": "secure_password",
                    "username": "user@example.com",
                    "auth_mech": "plain"
                },
                "receipts": {},
                "identities": {
                    "0000": {
                        "mail": "user@example.com",
                        "name": "John Doe",
                        "replyTo": "noreply@example.com",
                        "isDefault": True,
                        "signatures": [{"name": "default", "content": "Best regards,\nJohn Doe", "isDefault": True}]
                    }
                },
                "certificates": {},
                "mail_outgoing": {
                    "server": "smtp.example.com",
                    "port": 587,
                    "encryption": "None",
                    "password": "secure_password",
                    "username": "user@example.com",
                    "auth_mech": "plain",
                    "type": "smtp"
                },
                "quota": {
                    "storage_used": 1024,
                    "storage_limit": 512000,
                }
            }
        }


class MailboxListResponseSchema(ApiBaseResponse):
    """
    Schema for response when listing all mailboxes
    The 'data' field contains a list of accounts
    """
    data = fields.List(fields.Dict(), required=False, allow_none=True)

    @classmethod
    def example(cls) -> dict:
        """Example response for listing mailboxes.
        
        :return: Example mailbox list response
        :rtype: dict
        """
        return {
            "error_code": 0,
            "error_msg": "",
            "data": [
                {
                    "id": "0",
                    "name": "Main Account",
                    "mail_server": {
                        "server": "imap.main.com",
                        "port": 993,
                        "encryption": "None",
                        "type": "imap",
                        "username": "main@example.com",
                        "auth_mech": "plain"
                    },
                    "identities": {
                        "0000": {
                            "mail": "main@example.com",
                            "name": "Main User",
                            "isDefault": True
                        }
                    },
                    "mail_outgoing": {
                        "server": "smtp.main.com",
                        "port": 587,
                        "encryption": "None"
                    }
                },
                {
                    "id": "DRFK",
                    "name": "External Account 1",
                    "mail_server": {
                        "server": "imap.example.com",
                        "port": 993,
                        "encryption": "None",
                        "type": "imap",
                        "username": "user@example.com",
                        "auth_mech": "plain"
                    },
                    "identities": {
                        "0000": {
                            "mail": "user@example.com",
                            "name": "John Doe",
                            "isDefault": True
                        }
                    },
                    "mail_outgoing": {
                        "server": "smtp.example.com",
                        "port": 587,
                        "encryption": "None"
                    }
                }
            ]
        }


class MailboxTagSchema(Schema):
    """
    Schema for a single mail tag of the mailbox
    """
    name = fields.String(required=True)
    color = fields.String(required=True, allow_none=True, metadata={"description": "Tag color, null for a tag only found on the IMAP server"})
    is_default = fields.Boolean(required=True)


class MailboxTagsResponseSchema(ApiBaseResponse):
    """
    Schema for response when listing all mail tags of the mailbox.

    The 'data' field merges the mail categories from the user preferences
    (USER_MAIL_CATEGORY_SETTINGS.SOGO_U_MAIL_CATEGORIES) with the tags found on the IMAP server.
    """
    data = fields.List(fields.Nested(MailboxTagSchema), required=False, allow_none=True)

    @classmethod
    def example(cls) -> dict:
        """Example response for listing mail tags.

        :return: Example mail tags list response
        :rtype: dict
        """
        return {
            "error_code": 0,
            "error_msg": "",
            "data": [
                {"name": "Facture", "color": "#22c55e", "is_default": False},
                {"name": "Urgent", "color": "#ef4444", "is_default": True},
                {"name": "Projet-X", "color": None, "is_default": False}
            ]
        }


class DelegationSchema(Schema):
    """
    Schema for a single delegation entry
    """
    email = fields.String(required=True, validate=validate.Email())

    @classmethod
    def example(cls) -> dict:
        """Example data for a delegation.
        
        :return: Example delegation
        :rtype: dict
        """
        return {
            "email": "delegate@example.com"
        }


class DelegationCreateSchema(Schema):
    """
    Schema for POST /mailboxes/<account_id>/delegate - Add a delegation
    """
    email = fields.Email(required=True)

    @classmethod
    def example(cls) -> dict:
        """Example data for creating a delegation.
        
        :return: Example delegation creation payload
        :rtype: dict
        """
        return {
            "emails": ["delegate@example.com", "delegate2@example.com"]
        }


class DelegationListResponseSchema(ApiBaseResponse):
    """
    Schema for response when listing delegations
    The 'data' field contains a list of email addresses
    """
    data = fields.List(fields.String(), required=False, allow_none=True)

    @classmethod
    def example(cls) -> dict:
        """Example response for listing delegations.
        
        :return: Example delegation list response
        :rtype: dict
        """
        return {
            "error_code": 0,
            "error_msg": "",
            "data": [
                "delegate1@example.com",
                "delegate2@example.com"
            ]
        }


class DelegationResponseSchema(ApiBaseResponse):
    """
    Schema for response when creating a delegation
    """
    data = fields.String(required=False, allow_none=True)

    @classmethod
    def example(cls) -> dict:
        """Example response for creating a delegation.
        
        :return: Example delegation creation response
        :rtype: dict
        """
        return {
            "error_code": 0,
            "error_msg": "",
            "data": "delegate@example.com"
        }


class MailboxPurgeSchema(Schema):
    """
    Schema for POST /mailboxes/<account_id>/purge - Purge all folders in a mailbox
    """
    permanently_delete = fields.Boolean(load_default=False, dump_default=False)
    date = fields.String(required=True)

    @classmethod
    def example(cls) -> dict:
        """Example data for mailbox purge.
        
        :return: Example mailbox purge payload
        :rtype: dict
        """
        return {
            "permanently_delete": True,
            "date": "2025-12-11"
        }


class MailboxBatchActionSchema(Schema):
    """
    Schema for POST /mailboxes/<account_id>/batch-action - Perform an action on multiple mails
    spanning multiple folders of the same account in a single call.
    """
    uids = fields.Dict(
        keys=fields.String(),
        values=fields.List(fields.Integer(), validate=validate.Length(min=1)),
        required=True,
        validate=validate.Length(min=1)
    )
    action = fields.String(
        required=True,
        validate=validate.OneOf(['tag', 'untag', 'move', 'spam', 'ham', 'copy', 'delete', 'illegal', 'phishing', 'download'])
    )
    data = fields.Raw(required=False, allow_none=True)

    @classmethod
    def example(cls) -> dict:
        """Example data for mailbox batch action.

        :return: Example mailbox batch action payload
        :rtype: dict
        """
        return {
            "uids": {
                "INBOX": [42, 43, 27, 21],
                "Trash": [42, 43]
            },
            "action": "tag",
            "data": ["important"]
        }


class MailboxBatchActionResponseSchema(ApiBaseResponse):
    """
    Schema for POST /mailboxes/<account_id>/batch-action response
    """
    data = fields.Dict(required=False, allow_none=True)

    @classmethod
    def example(cls) -> dict:
        """Example response for mailbox batch action.

        :return: Example mailbox batch action response
        :rtype: dict
        """
        return {
            "error_code": 0,
            "error_msg": "",
            "data": {
                "action": "tag",
                "results": {
                    "INBOX": {"action": "tag", "mail_uid": ["42", "43", "27", "21"], "tags_added": ["important"]},
                    "Trash": {"action": "tag", "mail_uid": ["42", "43"], "tags_added": ["important"]}
                },
                "errors": {}
            }
        }


class MailboxPurgeResponseSchema(ApiBaseResponse):
    """
    Schema for POST /mailboxes/<account_id>/purge response
    """
    data = fields.Dict(required=False, allow_none=True)

    @classmethod
    def example(cls) -> dict:
        """Example response for mailbox purge.
        
        :return: Example mailbox purge response
        :rtype: dict
        """
        return {
            "error_code": 0,
            "error_msg": "",
            "data": {
                "mails_deleted": 42
            }
        }

class DateRangeSchema(Schema):
    """
    Schema for date range filter in advanced search
    """
    start = fields.String(required=False, allow_none=True, metadata={"description": "Start date in ISO 8601 format (e.g. 2026-05-01T00:00:00Z), or a bare date (e.g. 2026-05-01). A bare date includes the entire day regardless of time."})
    end = fields.String(required=False, allow_none=True, metadata={"description": "End date in ISO 8601 format (e.g. 2026-05-19T23:59:59Z), or a bare date (e.g. 2026-05-19). A bare date includes the entire day regardless of time."})

    @classmethod
    def example(cls) -> dict:
        return {
            "start": "2026-05-01T00:00:00Z",
            "end": "2026-05-19T23:59:59Z"
        }


class SizeFilterSchema(Schema):
    """
    Schema for the size filter in advanced search
    """
    value = fields.Integer(required=True, validate=validate.Range(min=0), metadata={"description": "Size threshold, expressed in the given unit"})
    operator = fields.String(required=True, validate=validate.OneOf([">", "<"]), metadata={"description": "'>' for mails larger than value, '<' for mails smaller than value"})
    unit = fields.String(required=False, load_default="kb", validate=validate.OneOf(["kb", "mb", "gb"]), metadata={"description": "Unit of 'value': kb, mb or gb"})

    @classmethod
    def example(cls) -> dict:
        return {
            "value": 15,
            "operator": ">",
            "unit": "kb"
        }


class MailboxSearchSchema(Schema):
    """
    Schema for POST /mailboxes/<account_id>/search - Advanced mail search.

    All fields are optional. When multiple criteria are provided, they are combined
    using the "operator" field: "AND" (default, every criterion must match) or
    "OR" (at least one criterion must match).
    """
    operator = fields.String(
        required=False,
        allow_none=True,
        load_default="AND",
        validate=validate.OneOf(["AND", "OR"]),
        metadata={"description": "Logical operator combining the search criteria below: 'AND' (default) requires every provided criterion to match, 'OR' requires at least one to match"}
    )
    text = fields.String(required=False, allow_none=True, load_default=None, metadata={"description": "Full-text search in body and headers"})
    from_ = fields.List(fields.String(), required=False, allow_none=True, load_default=None, data_key="from", metadata={"description": "Filter by sender email address(es). A mail matches if its sender is any of the given addresses"})
    to = fields.List(fields.String(), required=False, allow_none=True, load_default=None, metadata={"description": "Filter by recipient email address(es) (matches either the To or the Cc header). A mail matches if any of the given addresses appears in either header"})
    bcc = fields.List(fields.String(), required=False, allow_none=True, load_default=None, metadata={"description": "Filter by Bcc recipient email address(es). A mail matches if its Bcc header contains any of the given addresses"})
    subject = fields.String(required=False, allow_none=True, load_default=None, metadata={"description": "Filter by subject (substring match)"})
    has_attachment = fields.Boolean(required=False, allow_none=True, load_default=None, metadata={"description": "Filter mails that have (or don't have) attachments"})
    attachment_type = fields.List(fields.String(), required=False, allow_none=True, load_default=None, metadata={"description": "Filter by attachment file extensions (e.g. ['pdf', 'jpg'])"})
    date_range = fields.Nested(DateRangeSchema, required=False, allow_none=True, load_default=None, metadata={"description": "Filter by date range"})
    is_read = fields.Boolean(required=False, allow_none=True, load_default=None, metadata={"description": "Filter by read/unread status"})
    is_flagged = fields.Boolean(required=False, allow_none=True, load_default=None, metadata={"description": "Filter by starred (flagged) status"})
    folders = fields.List(fields.String(), required=False, allow_none=True, load_default=None, metadata={"description": "Folders to search in (use ['all'] for entire mailbox)"})
    include_subfolders = fields.Boolean(required=False, allow_none=True, load_default=True, metadata={"description": "If True (default), also search in the subfolders of each folder listed in 'folders'. If False, search only in the exact folders listed"})
    labels = fields.List(fields.String(), required=False, allow_none=True, load_default=None, metadata={"description": "Filter by IMAP keyword labels"})
    labels_operator = fields.String(
        required=False,
        allow_none=True,
        load_default=None,
        validate=validate.OneOf(["AND", "OR"]),
        metadata={"description": "How the labels combine with each other: 'AND' requires every label, 'OR' any of them. "
                                 "The labels then form one criterion, combined with the others by 'operator'. "
                                 "Absent or null: the labels follow 'operator'"}
    )
    size = fields.Nested(SizeFilterSchema, required=False, allow_none=True, load_default=None, metadata={"description": "Filter by mail size"})

    @classmethod
    def example(cls) -> dict:
        """Example data for advanced mail search.

        :return: Example search payload
        :rtype: dict
        """
        return {
            "operator": "AND",
            "text": "contrat urgent",
            "from": ["customer@entreprise.com", "provider@entreprise.com"],
            "to": ["jdoe@domaine.com"],
            "bcc": ["hidden@domaine.com"],
            "subject": "Projet X",
            "has_attachment": True,
            "attachment_type": ["pdf", "jpg"],
            "date_range": {
                "start": "2025-05-01T00:00:00Z",
                "end": "2026-05-19T23:59:59Z"
            },
            "is_read": False,
            "is_flagged": True,
            "folders": ["INBOX", "Archive"],
            "include_subfolders": True,
            "labels": ["important", "work"],
            "size": {
                "value": 15,
                "operator": ">",
                "unit": "kb"
            },
        }


class MailboxSearchResponseSchema(ApiBaseResponse):
    """
    Schema for the response of the advanced mail search endpoint.

    Each mail holds ``rights``: the rights the user has on the mail's folder, only the
    granted ones (see FOLDER_PERMISSION_CODE_TO_RIGHT).
    """
    data = fields.Dict(required=False, allow_none=True, metadata={"description": "Search results with mails list and total count"})

    @classmethod
    def example(cls) -> dict:
        return {
            "error_code": 0,
            "error_msg": "",
            "data": {
                "total": 2,
                "mails": [
                    {
                        "uid": "42",
                        "subject": "Projet X - Contrat urgent",
                        "from": {"name": "Client", "email": "client@entreprise.com"},
                        "date": "Tue, 19 May 2026 10:00:00 +0000",
                        "seen": False,
                        "flagged": True,
                        "has_attachment": True,
                        "folder": "INBOX",
                        "rights": {
                            "user_can_insert_mails": 1,
                            "user_can_mark_mails_read": 1,
                            "user_can_post_mails": 1,
                            "user_can_read_mails": 1,
                            "user_can_remove_folder": 1,
                            "user_can_view_folder": 1,
                            "user_can_write_mails": 1,
                            "user_is_administrator": 1
                        }
                    }
                ]
            }
        }
