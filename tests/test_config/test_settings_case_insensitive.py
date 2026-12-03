"""
Tests of SogoSchema.case_insensitive (auth mechanisms of MailSettings)
"""
import pytest
from marshmallow import ValidationError

from app.config.settings.DomainSettings import MailSettings


@pytest.mark.parametrize("field, given, stored", [
    ("SOGO_D_SMTP_AUTH_MECH", "PLAIN", "plain"),
    ("SOGO_D_SMTP_AUTH_MECH", "Plain", "plain"),
    ("SOGO_D_SMTP_AUTH_MECH", "plain", "plain"),
    ("SOGO_D_SMTP_AUTH_MECH", "none", "None"),
    ("SOGO_D_SMTP_AUTH_MECH", "OAuthBearer", "oauthbearer"),
    ("SOGO_D_IMAP_AUTH_MECH", "LOGIN", "login"),
    ("SOGO_D_IMAP_AUTH_MECH", "XOAuth2", "xoauth2"),
    ("SOGO_D_SIEVE_AUTH_MECH", "NONE", "None"),
    ("SOGO_D_SIEVE_AUTH_MECH", "Plain", "plain"),
])
def test_auth_mech_is_case_insensitive(field, given, stored):
    """Any case is accepted, the canonical spelling is stored (the clients compare it as is)"""
    assert MailSettings().load({field: given})[field] == stored


@pytest.mark.parametrize("field, given", [
    ("SOGO_D_SMTP_AUTH_MECH", "cram-md5"),
    ("SOGO_D_IMAP_AUTH_MECH", "None"),      # not a choice for IMAP
    ("SOGO_D_SIEVE_AUTH_MECH", "login"),    # not a choice for Sieve
])
def test_auth_mech_unknown_value_still_rejected(field, given):
    with pytest.raises(ValidationError) as e:
        MailSettings().load({field: given})
    assert field in e.value.messages


def test_other_fields_stay_case_sensitive():
    """Only the listed fields are normalized: SOGO_D_SIEVE_FOLDER_ENCODING keeps its strict check"""
    with pytest.raises(ValidationError):
        MailSettings().load({"SOGO_D_SIEVE_FOLDER_ENCODING": "UTF-8"})
