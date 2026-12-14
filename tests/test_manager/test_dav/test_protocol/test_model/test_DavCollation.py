"""Unit tests for DavCollation."""

import pytest

from app.manager.dav.protocol.model.enums.DavCollation import DavCollation


@pytest.mark.parametrize(
    "collation, folded",
    [
        (DavCollation.OCTET, "Élan ABC"),
        (DavCollation.ASCII_CASEMAP, "Élan abc"),
        (DavCollation.UNICODE_CASEMAP, "élan abc"),
    ],
)
def test_fold(collation, folded):
    assert collation.fold("Élan ABC") == folded
