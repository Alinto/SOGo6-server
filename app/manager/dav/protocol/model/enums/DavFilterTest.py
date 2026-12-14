from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable


class DavFilterTest(Enum):
    """
    How the conditions of a filter of an address book report combine (RFC 6352 sections 10.5 and 10.5.1): any of them
    (logical OR, the default) or all of them (logical AND).
    """

    ANYOF = "anyof"
    ALLOF = "allof"

    def combine(self, results: Iterable[bool]) -> bool:
        """Return whether the conditions pass the test, from whether each one is met: any of them for anyof, all of
        them for allof."""
        return all(results) if self is DavFilterTest.ALLOF else any(results)
