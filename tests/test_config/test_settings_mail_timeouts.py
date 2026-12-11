"""
SOGO_D_IMAP_TIMEOUT / SOGO_D_SMTP_TIMEOUT: seconds to wait for the mail servers.
"""
import pytest
from marshmallow import ValidationError

from app.config.settings.DomainSettings import MailSettings, MailSettingsObj


def test_defaults():
    data = MailSettings().load({})
    assert data["SOGO_D_IMAP_TIMEOUT"] == 10
    assert data["SOGO_D_SMTP_TIMEOUT"] == 20
    assert MailSettingsObj({}).SOGO_D_IMAP_TIMEOUT == 10
    assert MailSettingsObj({}).SOGO_D_SMTP_TIMEOUT == 20


def test_imap_settings_carry_the_timeout():
    settings = MailSettingsObj(MailSettings().load({"SOGO_D_IMAP_TIMEOUT": 30}))
    assert settings.get_mail_server_settings_for_type("imap")["timeout"] == 30


@pytest.mark.parametrize("key", ["SOGO_D_IMAP_TIMEOUT", "SOGO_D_SMTP_TIMEOUT"])
@pytest.mark.parametrize("value", [0, -1, 301])
def test_out_of_range_is_refused(key, value):
    with pytest.raises(ValidationError) as error:
        MailSettings().load({key: value})
    assert key in error.value.messages
