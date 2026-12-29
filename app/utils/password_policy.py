"""
Password policy of the SQL user sources (US_DB_PWD_*), checked when a user changes its password.
An LDAP server checks its own policy.

The UI checks the same rules before sending (password-policy.ts): keep the rules and the names of the violations identical.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import TYPE_CHECKING
import unicodedata

if TYPE_CHECKING:
    from app.config.settings.DomainSettings import UserSourceSettingsObj

VIOLATION_LEN_MIN = "len_min"
VIOLATION_LEN_MAX = "len_max"
#: Algorithm limit (bcrypt), whatever the policy
VIOLATION_LEN_MAX_BYTES = "len_max_bytes"
VIOLATION_SPECIAL_NOT_ALLOWED = "special_not_allowed"

FORBIDDEN = 0


@dataclass(frozen=True)
class PasswordPolicy:
    """
    Rules on the password. For each class of characters: -1 allowed but not required, 0 forbidden, n at least n
    """
    len_min: int
    len_max: int  # 0: no limit
    uppercase_min: int
    lowercase_min: int
    digits_min: int
    special_min: int
    special_allowed: str

    @staticmethod
    def from_user_source(settings: UserSourceSettingsObj) -> PasswordPolicy | None:
        """
        Policy of a user source, None if it has none

        :param settings: The user source
        :type settings: UserSourceSettingsObj
        :rtype: PasswordPolicy | None
        """
        if settings.US_TYPE != "db" or not settings.US_DB_PWD_POLICY:
            return None
        return PasswordPolicy(len_min=settings.US_DB_PWD_LEN_MIN, len_max=settings.US_DB_PWD_LEN_MAX,
                              uppercase_min=settings.US_DB_PWD_UPPERCASE_MIN, lowercase_min=settings.US_DB_PWD_LOWERCASE_MIN,
                              digits_min=settings.US_DB_PWD_DIGITS_MIN, special_min=settings.US_DB_PWD_SPECIAL_MIN,
                              special_allowed=settings.US_DB_PWD_SPECIAL_ALLOWED)

    def get_violations(self, password: str) -> list[str]:
        """
        Every rule this password does not follow: len_min, len_max, <class>_min, <class>_forbidden, special_not_allowed.

        Classes come from the Unicode categories: uppercase (Lu), lowercase (Ll), digits (Nd). The letters without
        case (e.g. Chinese) belong to no class. Everything else, space included, is a special character.

        :param password: The new password
        :type password: str
        :return: The violations, empty if the password follows the policy
        :rtype: list[str]
        """
        violations: list[str] = []
        if len(password) < self.len_min:
            violations.append(VIOLATION_LEN_MIN)
        if 0 < self.len_max < len(password):
            violations.append(VIOLATION_LEN_MAX)

        categories = [unicodedata.category(char) for char in password]
        specials = [char for char, category in zip(password, categories) if category[0] != "L" and category != "Nd"]
        for name, count, minimum in (("uppercase", categories.count("Lu"), self.uppercase_min),
                                     ("lowercase", categories.count("Ll"), self.lowercase_min),
                                     ("digits", categories.count("Nd"), self.digits_min),
                                     ("special", len(specials), self.special_min)):
            if minimum == FORBIDDEN and count > 0:
                violations.append(f"{name}_forbidden")
            elif count < minimum:
                violations.append(f"{name}_min")
        if self.special_min != FORBIDDEN and any(char not in self.special_allowed for char in specials):
            violations.append(VIOLATION_SPECIAL_NOT_ALLOWED)
        return violations
