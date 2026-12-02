"""Unit tests for the identity signatures of the mailbox API Marshmallow schemas."""
import pytest
from marshmallow import ValidationError

from app.api.v1.mail.schemas.mailbox import IdentitySchema, MailboxUpdateSchema


def _identity(signatures: list[dict]) -> dict:
    return {"mail": "user@example.com", "name": "John Doe", "signatures": signatures}


def test_identity_signatures_list_is_loaded():
    loaded = IdentitySchema().load(_identity([
        {"name": "Pro", "content": "<p>Regards</p>", "isDefault": True},
        {"name": "Perso", "content": "<p>Bye</p>"},
    ]))
    assert loaded["signatures"] == [
        {"name": "Pro", "content": "<p>Regards</p>", "isDefault": True},
        {"name": "Perso", "content": "<p>Bye</p>", "isDefault": False},
    ]


def test_identity_without_signatures_defaults_to_empty_list():
    loaded = IdentitySchema().load({"mail": "user@example.com", "name": "John Doe"})
    assert loaded["signatures"] == []


def test_identity_signature_can_be_empty():
    loaded = IdentitySchema().load(_identity([{"name": "New", "content": ""}]))
    assert loaded["signatures"][0]["content"] == ""


def test_identity_rejects_several_default_signatures():
    with pytest.raises(ValidationError) as exc:
        IdentitySchema().load(_identity([
            {"name": "Pro", "content": "a", "isDefault": True},
            {"name": "Perso", "content": "b", "isDefault": True},
        ]))
    assert "signatures" in exc.value.messages


def test_identity_rejects_duplicate_signature_names():
    with pytest.raises(ValidationError) as exc:
        IdentitySchema().load(_identity([
            {"name": "Pro", "content": "a"},
            {"name": "Pro", "content": "b"},
        ]))
    assert "signatures" in exc.value.messages


def test_identity_rejects_empty_signature_name():
    with pytest.raises(ValidationError):
        IdentitySchema().load(_identity([{"name": "", "content": "a"}]))


def test_identity_rejects_legacy_dict_signatures():
    with pytest.raises(ValidationError):
        IdentitySchema().load({"mail": "user@example.com", "name": "John Doe", "signatures": {"Pro": "a"}})


def test_mailbox_update_example_is_valid():
    MailboxUpdateSchema().load(MailboxUpdateSchema.example())


def test_identity_example_is_valid():
    IdentitySchema().load(IdentitySchema.example())
