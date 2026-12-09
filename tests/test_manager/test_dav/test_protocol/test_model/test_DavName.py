"""Unit tests for DavName - the Clark notation of a name."""

import pytest

from app.manager.dav.protocol.model.DavName import DavName

# ========== Tests for clark ==========


@pytest.mark.parametrize(
    "name, clark",
    [(DavName(namespace="DAV:", name="displayname"), "{DAV:}displayname"), (DavName(namespace="", name="x"), "x")],
)
def test_clark(name, clark):
    assert name.clark == clark
