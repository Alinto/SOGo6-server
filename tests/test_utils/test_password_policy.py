"""
Tests for app.utils.password_policy (US_DB_PWD_*)
"""
import pytest

from app.config.settings.DomainSettings import UserSourceSettingsObj
from app.utils.password_policy import PasswordPolicy

ALLOWED = r'%$&*(){}[]!?\/@#.,:;+=<>-_'


def make_policy(**rules) -> PasswordPolicy:
    params = {"len_min": 1, "len_max": 0, "uppercase_min": -1, "lowercase_min": -1, "digits_min": -1,
              "special_min": -1, "special_allowed": ALLOWED}
    return PasswordPolicy(**{**params, **rules})


# The same cases are tested in the UI (password-policy.test.ts)
@pytest.mark.parametrize("rules, password, expected", [
    ({}, "aB1!", []),
    ({"len_min": 5}, "aB1!", ["len_min"]),
    ({"len_min": 4}, "aB1!", []),
    ({"len_max": 3}, "aB1!", ["len_max"]),
    ({"uppercase_min": 2}, "Abc", ["uppercase_min"]),
    ({"uppercase_min": 1}, "Éa", []),
    ({"uppercase_min": 0}, "Abc", ["uppercase_forbidden"]),
    ({"lowercase_min": 1}, "ABC", ["lowercase_min"]),
    ({"digits_min": 0}, "a1", ["digits_forbidden"]),
    ({"digits_min": 2}, "a1", ["digits_min"]),
    ({"special_min": 1}, "abc", ["special_min"]),
    ({"special_min": 0}, "a!", ["special_forbidden"]),
    ({}, "a b", ["special_not_allowed"]),
    ({}, "a€", ["special_not_allowed"]),
    ({"len_min": 2}, "😀", ["len_min", "special_not_allowed"]),
    ({"uppercase_min": 1, "lowercase_min": 1}, "密码", ["uppercase_min", "lowercase_min"]),
    ({"len_min": 8, "uppercase_min": 1, "digits_min": 1}, "abc", ["len_min", "uppercase_min", "digits_min"]),
])
def test_violations(rules, password, expected):
    assert make_policy(**rules).get_violations(password) == expected


def test_policy_only_for_sql_sources():
    settings = {"US_DB_PWD_POLICY": True, "US_DB_PWD_LEN_MIN": 9}
    assert PasswordPolicy.from_user_source(UserSourceSettingsObj({**settings, "US_TYPE": "ldap"})) is None
    assert PasswordPolicy.from_user_source(UserSourceSettingsObj({"US_TYPE": "db"})) is None
    policy = PasswordPolicy.from_user_source(UserSourceSettingsObj({**settings, "US_TYPE": "db"}))
    assert policy is not None and policy.len_min == 9
