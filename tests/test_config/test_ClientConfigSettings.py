"""Unit tests for the public settings of the client configuration (mail servers and DAV URL seen by the clients)."""

import pytest
from marshmallow import ValidationError

from app.config.settings.DomainSettings import (
    CalendarContactSettings,
    CalendarContactSettingsObj,
    MailSettings,
    MailSettingsObj,
    UserModuleSettings,
    UserModuleSettingsObj,
)


def test_public_mail_defaults():
    settings = MailSettingsObj(MailSettings().load({}))
    assert settings.SOGO_D_IMAP_SERVER_PUBLIC == ""
    assert settings.SOGO_D_IMAP_PORT_PUBLIC == 993
    assert settings.SOGO_D_IMAP_ENCRYPTION_PUBLIC == "SSL/TLS"
    assert settings.SOGO_D_SMTP_SERVER_PUBLIC == ""
    assert settings.SOGO_D_SMTP_PORT_PUBLIC == 465
    assert settings.SOGO_D_SMTP_ENCRYPTION_PUBLIC == "SSL/TLS"


@pytest.mark.parametrize("name", ["SOGO_D_IMAP_ENCRYPTION_PUBLIC", "SOGO_D_SMTP_ENCRYPTION_PUBLIC"])
def test_public_encryption_refused_outside_the_list(name):
    with pytest.raises(ValidationError):
        MailSettings().load({name: "TLS1.3"})


def test_public_dav_url():
    assert CalendarContactSettingsObj(CalendarContactSettings().load({})).SOGO_D_DAV_URL_PUBLIC == ""
    loaded = CalendarContactSettings().load({"SOGO_D_DAV_URL_PUBLIC": "https://dav.example.org:8443"})
    assert CalendarContactSettingsObj(loaded).SOGO_D_DAV_URL_PUBLIC == "https://dav.example.org:8443"


@pytest.mark.parametrize("url", ["dav.example.org", "ftp://dav.example.org", "https://dav.example.org/dav/"])
def test_public_dav_url_refused(url):
    with pytest.raises(ValidationError):
        CalendarContactSettings().load({"SOGO_D_DAV_URL_PUBLIC": url})


@pytest.mark.parametrize(
    "url", ["http://dav.example.org", "https://dav.example.org:99999", "https://dav.example.org:0"]
)
def test_public_dav_url_refused_without_tls_or_valid_port(url):
    with pytest.raises(ValidationError):
        CalendarContactSettings().load({"SOGO_D_DAV_URL_PUBLIC": url})


def test_client_config_enabled_by_default():
    assert UserModuleSettingsObj(UserModuleSettings().load({})).SOGO_D_CLIENT_CONFIG_ENABLED is True
    loaded = UserModuleSettings().load({"SOGO_D_CLIENT_CONFIG_ENABLED": False})
    assert UserModuleSettingsObj(loaded).SOGO_D_CLIENT_CONFIG_ENABLED is False
    assert "SOGO_D_CLIENT_CONFIG_ENABLED" in UserModuleSettings.is_needed_by_ui
