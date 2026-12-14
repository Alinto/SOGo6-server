from __future__ import annotations

from enum import Enum


class DavMatchType(Enum):
    """
    Where the text of a text-match is looked for in a value (RFC 6352 section 10.5.4): the whole value, anywhere in it
    (the default), at its start or at its end.
    """

    EQUALS = "equals"
    CONTAINS = "contains"
    STARTS_WITH = "starts-with"
    ENDS_WITH = "ends-with"

    def matches(self, value: str, text: str) -> bool:
        """Return whether the text is found in a value where the match type looks for it, both folded by the collation
        of the text-match before (see DavCollation.fold)."""
        if self is DavMatchType.EQUALS:
            return value == text
        if self is DavMatchType.STARTS_WITH:
            return value.startswith(text)
        if self is DavMatchType.ENDS_WITH:
            return value.endswith(text)
        return text in value
