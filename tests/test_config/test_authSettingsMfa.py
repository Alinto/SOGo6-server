"""
MFA settings of AuthSettings: invalid values are refused on save.
"""
import pytest
from marshmallow import ValidationError, EXCLUDE

from app.config.settings.DomainSettings import AuthSettings, AuthSettingsObj


def load(data: dict) -> dict:
    return AuthSettings().load(data, unknown=EXCLUDE)


def test_defaults():
    ret = load({})
    assert ret["SOGO_D_LOGIN_MFA"] is True
    assert ret["SOGO_D_LOGIN_MFA_FORCE"] is False
    assert ret["SOGO_D_LOGIN_MFA_TOTP_ISSUER"] == "SOGo"


def test_force_without_method_refused():
    with pytest.raises(ValidationError) as exc:
        load({"SOGO_D_LOGIN_MFA": True, "SOGO_D_LOGIN_MFA_FORCE": True, "SOGO_D_LOGIN_MFA_METHOD": []})
    assert "SOGO_D_LOGIN_MFA_FORCE" in exc.value.messages


def test_force_with_method_ok():
    ret = load({"SOGO_D_LOGIN_MFA_FORCE": True, "SOGO_D_LOGIN_MFA_METHOD": ["totp"]})
    assert ret["SOGO_D_LOGIN_MFA_FORCE"] is True


def test_force_ignored_when_mfa_disabled():
    load({"SOGO_D_LOGIN_MFA": False, "SOGO_D_LOGIN_MFA_FORCE": True})


@pytest.mark.parametrize("methods", [["sms"], ["external_otp"], ["totp", "push"]])
def test_unknown_method_refused(methods):
    with pytest.raises(ValidationError):
        load({"SOGO_D_LOGIN_MFA_METHOD": methods})


def test_empty_issuer_refused():
    with pytest.raises(ValidationError):
        load({"SOGO_D_LOGIN_MFA_TOTP_ISSUER": ""})


@pytest.mark.parametrize("name, default, too_low, too_high", [
    ("SOGO_D_LOGIN_MFA_TOTP_PREVIOUS_CODES", 1, -1, 3),
    ("SOGO_D_LOGIN_MFA_TOTP_NEXT_CODES", 1, -1, 3),
    ("SOGO_D_LOGIN_MFA_VERIFY_TTL", 300, 59, 901),
    ("SOGO_D_LOGIN_MFA_ENROLL_TTL", 600, 299, 1801),
    ("SOGO_D_LOGIN_MFA_MAX_ATTEMPTS", 5, 0, 11),
    ("SOGO_D_LOGIN_MFA_RL_USER_MAX", 10, 2, 51),
    ("SOGO_D_LOGIN_MFA_RL_USER_WINDOW", 300, 59, 3601),
    ("SOGO_D_LOGIN_MFA_RL_USER_DAILY_MAX", 30, 9, 201),
])
def test_mfa_policy_defaults_and_bounds(name, default, too_low, too_high):
    """The bounds are mandatory: a huge value would silently disable the protection."""
    assert load({})[name] == default
    assert getattr(AuthSettingsObj, name) == default
    for value in (too_low, too_high):
        with pytest.raises(ValidationError):
            load({name: value})
