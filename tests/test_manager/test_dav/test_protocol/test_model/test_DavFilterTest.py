"""Unit tests for DavFilterTest."""

import pytest

from app.manager.dav.protocol.model.enums.DavFilterTest import DavFilterTest


@pytest.mark.parametrize(
    "test, results, passed",
    [
        (DavFilterTest.ANYOF, [False, True], True),
        (DavFilterTest.ANYOF, [False, False], False),
        (DavFilterTest.ALLOF, [True, True], True),
        (DavFilterTest.ALLOF, [True, False], False),
    ],
)
def test_combine(test, results, passed):
    assert test.combine(results) is passed
