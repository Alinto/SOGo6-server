"""Unit tests for DavMatchType."""

import pytest

from app.manager.dav.protocol.model.enums.DavMatchType import DavMatchType


@pytest.mark.parametrize(
    "match_type, value, found",
    [
        (DavMatchType.EQUALS, "john", True),
        (DavMatchType.EQUALS, "john doe", False),
        (DavMatchType.CONTAINS, "a john b", True),
        (DavMatchType.CONTAINS, "jo hn", False),
        (DavMatchType.STARTS_WITH, "john doe", True),
        (DavMatchType.STARTS_WITH, "doe john", False),
        (DavMatchType.ENDS_WITH, "doe john", True),
        (DavMatchType.ENDS_WITH, "john doe", False),
    ],
)
def test_matches(match_type, value, found):
    assert match_type.matches(value=value, text="john") is found
