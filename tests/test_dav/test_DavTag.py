"""Unit tests for DavTag - the change tag of a collection and the entity tag of a resource."""

from app.dav.DavTag import DavTag

MASTER = {"key": "k-master", "title": "Weekly"}
MOVED = {"key": "k-moved", "title": "Weekly, moved"}


# ========== Tests for collection_tag ==========


def test_collection_tag():
    assert DavTag.collection_tag(7) == "7"


# ========== Tests for resource_tag ==========


def test_resource_tag_quoted_and_stable_whatever_the_order():
    tag = DavTag.resource_tag([MASTER, MOVED])
    assert tag.startswith('"') and tag.endswith('"')
    assert tag == DavTag.resource_tag([MOVED, MASTER])


def test_resource_tag_changes_with_any_row():
    tag = DavTag.resource_tag([MASTER, MOVED])
    assert tag != DavTag.resource_tag([MASTER, {**MOVED, "title": "Weekly, renamed"}])
    assert tag != DavTag.resource_tag([MASTER])
