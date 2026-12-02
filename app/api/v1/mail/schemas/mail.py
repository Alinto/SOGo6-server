from marshmallow import Schema, fields, validate, validates_schema, ValidationError
from webargs.fields import DelimitedList

from app.utils.api.ApiBaseResponse import ApiBaseResponse
from app.utils.api.paginate_sort_filter import DeletedFilterQueryArgsSchema
from app.utils import constants as cs


class MailDeleteSchema(Schema):
    """
    Schema for deleting multiple emails.
    """
    mail_uids = fields.List(fields.Integer(), required=True)

    @classmethod
    def example(cls) -> dict:
        """Example data for mail deletion.
        
        :return: Example mail deletion payload
        :rtype: dict
        """
        return {
            "mail_uids": [1, 2, 3, 4, 5]
        }


class MailMoveSchema(Schema):
    """
    Schema for moving multiple emails to another folder.
    """
    mail_uids = fields.List(fields.Integer(), required=True)
    to_folder_name = fields.String(required=True)

    @classmethod
    def example(cls) -> dict:
        """Example data for moving mails.
        
        :return: Example mail move payload
        :rtype: dict
        """
        return {
            "mail_uids": [1, 2, 3],
            "to_folder_name": "Archive"
        }


class MailFolderQueryArgsSchema(Schema):
    """
    Schema for query parameters when deleting emails in a folder.
    """
    before_date = fields.String(required=False, allow_none=True)

class MailActionSchema(Schema):
    """
    Schema for performing actions on a mail.
    """
    action = fields.String(
        required=True,
        validate=validate.OneOf(['tag', 'untag', 'move', 'spam', 'ham', 'copy', 'delete', 'illegal', 'phishing'])
    )
    data = fields.Raw(required=False, allow_none=True)

    @classmethod
    def example(cls) -> dict:
        """Example data for mail action.
        
        :return: Example mail action payload
        :rtype: dict
        """
        return {
            "action": "tag",
            "data": ["important", "work"]
        }


class MailBatchActionSchema(Schema):
    """
    Schema for performing an action on multiple mails at once.
    """
    uids = fields.List(fields.Integer(), required=True, validate=validate.Length(min=1))
    action = fields.String(
        required=True,
        validate=validate.OneOf(['tag', 'untag', 'move', 'spam', 'ham', 'copy', 'delete', 'illegal', 'phishing', 'download'])
    )
    data = fields.Raw(required=False, allow_none=True)

    @classmethod
    def example(cls) -> dict:
        """Example data for mail batch action.

        :return: Example mail batch action payload
        :rtype: dict
        """
        return {
            "uids": [12345, 12346, 12350],
            "action": "tag",
            "data": ["important", "work"]
        }


class MailBatchActionResponseSchema(ApiBaseResponse):
    """
    Schema for the mail batch action response.
    """
    data = fields.Dict(required=False, allow_none=True)

    @classmethod
    def example(cls) -> dict:
        """Example response for mail batch action.

        :return: Example mail batch action response
        :rtype: dict
        """
        return {
            "error_code": 0,
            "error_msg": "",
            "data": {
                "action": "tag",
                "mail_uids": [12345, 12346, 12350],
                "tags_added": ["important", "work"]
            }
        }


class MailDownloadSchema(Schema):
    """
    Schema for downloading a mail as .eml or .zip.
    """
    format = fields.String(
        required=True,
        validate=validate.OneOf(['eml', 'zip'])
    )

    @classmethod
    def example(cls) -> dict:
        """Example data for mail download.
        
        :return: Example mail download payload
        :rtype: dict
        """
        return {
            "format": "eml"
        }


class MailDetailResponseSchema(ApiBaseResponse):
    """
    Schema for GET /mailboxes/<account_id>/folders/<path:folder_name>/mails/<mail_uid> response

    The mail holds ``rights``: the rights the user has on the mail's folder, only the granted
    ones (see FOLDER_PERMISSION_CODE_TO_RIGHT).
    """
    data = fields.Dict(required=False, allow_none=True)

    @classmethod
    def example(cls) -> dict:
        """Example response for mail detail.
        
        :return: Example mail detail response
        :rtype: dict
        """
        return {
            "error_code": 0,
            "error_msg": "",
            "data": {
                "uid": "42",
                "size": 12543,
                "seen": False,
                "flagged": False,
                "answered": False,
                "forwarded": False,
                "flags": ["\\Recent"],
                "deleted": False,
                "to": [{"name": "Bob Jones", "email": "bob@example.com"}],
                "from": {"name": "Alice Smith", "email": "alice@example.com"},
                "cc": [{"name": "David", "email": "david@example.com"}],
                "reply_to": [],
                "subject": "Important Meeting Tomorrow",
                "date": "Tue, 17 Dec 2024 14:30:00 +0100",
                "return_path": "<alice@example.com>",
                "contents": [
                    {"content": "Hello,\n\nThis is the body of the email...\n\nBest regards,\nAlice", "contentType": "text/plain", "shouldDisplayAttachment": False},
                    {"content": "<p>Hello,<br><br>This is the body of the email...</p><p>Best regards,<br>Alice</p>", "contentType": "text/html", "shouldDisplayAttachment": False}
                ],
                "has_attachment": True,
                "attachments": [
                    {
                        "filename": "document.pdf",
                        "contentType": "application/pdf",
                        "size": 45678,
                        "extension": "pdf"
                    }
                ],
                "is_signed": True,
                "certificates": [],
                "priority": 1,
                "should_ask_receipt": False,
                "metadatas": [
                    {
                        "mail_type": "normal",
                        "mail_type_data": {}
                    }
                ],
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
        }



class MailListQueryArgsSchema(DeletedFilterQueryArgsSchema):
    """Deserializes the query params specific to GET /mailboxes/<account_id>/folders/<path:folder_name>/mails.

    On top of "deleted", ``filter`` is a comma separated list of filters (e.g. ``filter=unread,attachments``).
    Every filter must match (AND). Like "deleted", they are applied as a mail-server search criterion
    before pagination, so a page is never short because of them.
    """

    filter = DelimitedList(
        fields.String(validate=validate.OneOf(list(cs.MAIL_LIST_FILTER_TO_SEARCH_PARAM))),
        load_default=list,
        metadata={"description": f"Comma separated list of filters among: {list(cs.MAIL_LIST_FILTER_TO_SEARCH_PARAM)}. All of them must match."}
    )

    @validates_schema
    def check_filter_not_contradictory(self, data: dict, **kwargs: dict) -> None:
        """Reject filters that can never match together (e.g. read and unread)."""
        values_by_key: dict[str, set[bool]] = {}
        for mail_filter in data.get("filter", []):
            key, value = cs.MAIL_LIST_FILTER_TO_SEARCH_PARAM[mail_filter]
            values_by_key.setdefault(key, set()).add(value)
        if any(len(values) > 1 for values in values_by_key.values()):
            raise ValidationError("Contradictory filters (e.g. read and unread)", field_name="filter")


class MailListResponseSchema(ApiBaseResponse):
    """
    Schema for GET /mailboxes/<account_id>/folders/<path:folder_name>/mails response

    Each mail holds ``rights``: the rights the user has on the folder, only the granted
    ones (see FOLDER_PERMISSION_CODE_TO_RIGHT).
    """
    data = fields.List(fields.Dict(), required=False, allow_none=True)

    @staticmethod
    def sort_by_values() -> set:
        """
        return values available for sorting by
        """
        return {"date", "size", "subject", "to", "from", "cc"}

    @staticmethod
    def filter_by_values() -> set:
        """
        return values available for sorting by
        """
        return {"contents"}

    @classmethod
    def example(cls) -> dict:
        """Example response for mail list.
        
        :return: Example mail list response
        :rtype: dict
        """
        return {
            "error_code": 0,
            "error_msg": "",
            "data": [
                {
                    "uid": "42",
                    "size": 12543,
                    "seen": False,
                    "flagged": False,
                    "answered": False,
                    "forwarded": False,
                    "flags": ["\\Recent"],
                    "deleted": False,
                    "to": [{"name": "Bob Jones", "email": "bob@example.com"}],
                    "from": {"name": "Alice Smith", "email": "alice@example.com"},
                    "cc": [{"name": "David", "email": "david@example.com"}],
                    "reply_to": [],
                    "subject": "Important Meeting Tomorrow",
                    "date": "Tue, 17 Dec 2024 14:30:00 +0100",
                    "return_path": "<alice@example.com>",
                    "contents": [
                        {"content": "Hello,\n\nThis is the body of the email...\n\nBest regards,\nAlice", "contentType": "text/plain", "shouldDisplayAttachment": False}
                    ],
                    "has_attachment": True,
                    "attachments": [
                        {
                            "filename": "document.pdf",
                            "contentType": "application/pdf",
                            "size": 45678,
                            "extension": "pdf"
                        }
                    ],
                    "is_signed": True,
                    "certificates": [],
                    "priority": 3,
                    "should_ask_receipt": False,
                    "mail_type": [],
                    "mail_type_data": [],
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


class MailDeleteResponseSchema(ApiBaseResponse):
    """
    Schema for DELETE /mailboxes/<account_id>/folders/<path:folder_name>/mails/<mail_uid> response
    """
    data = fields.Dict(required=False, allow_none=True)

    @classmethod
    def example(cls) -> dict:
        """Example response for mail deletion.
        
        :return: Example mail deletion response
        :rtype: dict
        """
        return {
            "error_code": 0,
            "error_msg": "",
            "data": {
                "uid_deleted": 42
            }
        }


class MailBulkDeleteResponseSchema(ApiBaseResponse):
    """
    Schema for deleting multiple mails response
    """
    data = fields.Dict(required=False, allow_none=True)

    @classmethod
    def example(cls) -> dict:
        """Example response for bulk mail deletion.
        
        :return: Example bulk deletion response
        :rtype: dict
        """
        return {
            "error_code": 0,
            "error_msg": "",
            "data": {
                "deleted_ids": [1, 2, 3, 4, 5]
            }
        }


class MailMoveResponseSchema(ApiBaseResponse):
    """
    Schema for moving mails response
    """
    data = fields.Dict(required=False, allow_none=True)

    @classmethod
    def example(cls) -> dict:
        """Example response for moving mails.
        
        :return: Example mail move response
        :rtype: dict
        """
        return {
            "error_code": 0,
            "error_msg": "",
            "data": {
                "moved_ids": [1, 2, 3]
            }
        }


class MailRawResponseSchema(ApiBaseResponse):
    """
    Schema for GET /mailboxes/<account_id>/folders/<path:folder_name>/mails/<mail_uid>/raw response
    """
    data = fields.Dict(required=False, allow_none=True)

    @classmethod
    def example(cls) -> dict:
        """Example response for raw mail content.
        
        :return: Example raw mail response
        :rtype: dict
        """
        return {
            "error_code": 0,
            "error_msg": "",
            "data": {
                "raw": "Return-Path: <alice@example.com>\nReceived: from mail.example.com...\nDate: Tue, 17 Dec 2024 14:30:00 +0100\nFrom: Alice Smith <alice@example.com>\nTo: Bob Jones <bob@example.com>\nSubject: Meeting Tomorrow\n\nHello Bob,\n\nLet's meet tomorrow at 10am.\n\nBest regards,\nAlice"
            }
        }


class CertificateNameAttributeSchema(Schema):
    """One attribute of a certificate subject or issuer"""
    name = fields.String(required=True, metadata={"description": "snake_case name (common_name, country_name...), or the OID if unknown"})
    oid = fields.String(required=True)
    value = fields.String(required=True)


class MailSignerCertificateSchema(Schema):
    """Signer certificate (S/MIME) or public key (PGP)"""
    emails = fields.List(fields.String(), required=True)
    name = fields.String(required=True)
    subject = fields.List(fields.Nested(CertificateNameAttributeSchema), required=True, metadata={"description": "S/MIME only"})
    issuer = fields.List(fields.Nested(CertificateNameAttributeSchema), required=True, metadata={"description": "S/MIME only"})
    serial_number = fields.String(allow_none=True, metadata={"description": "S/MIME only, hexadecimal"})
    not_before = fields.String(allow_none=True, metadata={"description": "ISO 8601"})
    not_after = fields.String(allow_none=True, metadata={"description": "ISO 8601, None if the key never expires"})
    fingerprint = fields.String(required=True, metadata={"description": "SHA-256 (S/MIME) or OpenPGP fingerprint"})
    key_algorithm = fields.String(allow_none=True, metadata={"description": "S/MIME only (RSA-4096, EC-secp256r1...)"})
    user_ids = fields.List(fields.String(), required=True, metadata={"description": "PGP only"})
    revoked = fields.Boolean(allow_none=True, metadata={"description": "PGP only"})


class MailSignerSchema(Schema):
    """Signer of a signed mail"""
    protocol = fields.String(required=True, validate=validate.OneOf(["smime", "pgp"]))
    status = fields.String(required=True, metadata={"description": "Same as crypto.signature.status of the mail detail"})
    signed_at = fields.String(allow_none=True)
    reason = fields.String(allow_none=True)
    certificate = fields.Nested(MailSignerCertificateSchema, required=True)


class MailSignerResponseSchema(ApiBaseResponse):
    """
    Schema for GET /mailboxes/<account_id>/folders/<path:folder_name>/mails/<mail_uid>/signer response
    """
    data = fields.Nested(MailSignerSchema, allow_none=True)

    @classmethod
    def example(cls) -> dict:
        """Example response for the signer of a S/MIME signed mail.

        :return: Example signer response
        :rtype: dict
        """
        return {
            "error_code": 0,
            "error_msg": "",
            "data": {
                "protocol": "smime",
                "status": "valid",
                "signed_at": "2026-10-01T12:21:00+00:00",
                "reason": None,
                "certificate": {
                    "emails": ["alice@example.com"],
                    "name": "alice@example.com",
                    "subject": [
                        {"name": "country_name", "oid": "2.5.4.6", "value": "FR"},
                        {"name": "organization_name", "oid": "2.5.4.10", "value": "Example SAS"},
                        {"name": "common_name", "oid": "2.5.4.3", "value": "alice@example.com"},
                    ],
                    "issuer": [
                        {"name": "country_name", "oid": "2.5.4.6", "value": "IE"},
                        {"name": "organization_name", "oid": "2.5.4.10", "value": "Example CA Limited"},
                        {"name": "common_name", "oid": "2.5.4.3", "value": "Example SMIME CA"},
                    ],
                    "serial_number": "1f2e3d4c",
                    "not_before": "2026-01-01T00:00:00+00:00",
                    "not_after": "2028-01-01T00:00:00+00:00",
                    "fingerprint": "9b1c...e7",
                    "key_algorithm": "RSA-4096",
                    "user_ids": [],
                    "revoked": None,
                },
            },
        }


class MailEditResponseSchema(ApiBaseResponse):
    """
    Schema for GET /mailboxes/<account_id>/folders/<path:folder_name>/mails/<mail_uid>/edit response.

    Returns the full mail content along with the newly created tmp_draft ``key`` so the
    caller can subsequently use the draft API to modify and send the mail.
    """
    data = fields.Dict(required=False, allow_none=True)

    @classmethod
    def example(cls) -> dict:
        """Example response for opening a mail for editing.

        :return: Example mail-edit response
        :rtype: dict
        """
        return {
            "error_code": 0,
            "error_msg": "",
            "data": {
                "key": "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4",
                "uid": "42",
                "subject": "Important Meeting Tomorrow",
                "from": {"name": "Alice Smith", "email": "alice@example.com"},
                "to": [{"name": "Bob Jones", "email": "bob@example.com"}],
                "cc": [],
                "contents": [
                    {"content": "Hello,\n\nBest regards,\nAlice", "contentType": "text/plain", "shouldDisplayAttachment": False}
                ],
                "has_attachment": False,
                "attachments": []
            }
        }


class MailReplyResponseSchema(MailDetailResponseSchema):
    """Response schema for the reply endpoint.

    Extends MailDetailResponseSchema with reply-specific fields:
    - key: the tmp_draft key for the new reply draft
    - to: single contact dict (the original sender, overrides the list from MailDetailResponseSchema)
    - cc: list of contacts (original mail's Cc, only present when all=true)
    """

    key = fields.Str(
        required=True,
        metadata={"description": "The tmp_draft key for the new reply draft"},
    )

    @classmethod
    def example(cls) -> dict:
        base = MailDetailResponseSchema.example()
        base["key"] = "abc123def456"
        base["cc"] = [{"email": "cc@example.com", "name": "CC Person"}]
        return base


class MailListQuerySchema(Schema):
    """Schema for mail list query parameters."""

    page = fields.Int(
        validate=validate.Range(min=1),
        load_default=1,
    )
    per_page = fields.Int(
        validate=validate.Range(min=1, max=100),
        load_default=20,
    )