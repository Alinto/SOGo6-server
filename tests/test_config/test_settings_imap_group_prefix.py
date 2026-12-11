"""
SOGO_D_IMAP_GROUP_PREFIX: prefix of group names in IMAP ACLs (Dovecot "$", Cyrus "group:").
"""
import pytest
from marshmallow import ValidationError

from app.config.settings.DomainSettings import MailSettings, MailSettingsObj


def test_default_is_dovecot_prefix():
    assert MailSettings().load({})["SOGO_D_IMAP_GROUP_PREFIX"] == "$"
    assert MailSettingsObj({}).SOGO_D_IMAP_GROUP_PREFIX == "$"


def test_cyrus_prefix_is_accepted():
    data = MailSettings().load({"SOGO_D_IMAP_GROUP_PREFIX": "group:"})

    assert data["SOGO_D_IMAP_GROUP_PREFIX"] == "group:"
    assert MailSettingsObj(data).SOGO_D_IMAP_GROUP_PREFIX == "group:"


def test_empty_prefix_is_refused():
    with pytest.raises(ValidationError) as error:
        MailSettings().load({"SOGO_D_IMAP_GROUP_PREFIX": ""})

    assert "SOGO_D_IMAP_GROUP_PREFIX" in error.value.messages
