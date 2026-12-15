"""Unit tests for SystemSettingsObj: the domain rules of the logins."""

import pytest

from app.config.settings.SystemSettings import SystemSettingsObj


def _system(domainless=False, reject=False, known=()):
    return SystemSettingsObj(
        {
            "SOGO_S_DOMAINLESS_LOGIN": domainless,
            "SOGO_S_REJECT_UNKNOWN_DOMAIN": reject,
            "SOGO_S_KNOWN_DOMAIN": list(known),
        }
    )


@pytest.mark.parametrize(
    "login, system, allowed",
    [
        ("jdoe", _system(domainless=True), True),
        ("jdoe", _system(), False),
        ("jdoe@example.org", _system(), True),
        ("jdoe@other.org", _system(reject=True, known=("Example.org",)), False),
        ("jdoe@example.org", _system(reject=True, known=("Example.org",)), True),
    ],
)
def test_is_login_domain_allowed(login, system, allowed):
    assert system.is_login_domain_allowed(login) is allowed
