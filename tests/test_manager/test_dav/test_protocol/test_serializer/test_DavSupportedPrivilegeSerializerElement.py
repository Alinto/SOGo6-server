"""Unit tests for DavSupportedPrivilegeSerializerElement - a privilege, then the privileges it aggregates."""

from xml.etree.ElementTree import tostring

from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavPrivilege import DavPrivilege
from app.manager.dav.protocol.model.DavSupportedPrivilege import DavSupportedPrivilege
from app.manager.dav.protocol.serializer.DavSupportedPrivilegeSerializerElement import (
    DavSupportedPrivilegeSerializerElement,
)

# ========== Tests for serialize ==========


def test_abstract_privilege_and_contained_ones():
    read = DavSupportedPrivilege(
        privilege=DavPrivilege(name=DavName(namespace="DAV:", name="read")), description="Read"
    )
    privilege = DavSupportedPrivilege(
        privilege=DavPrivilege(name=DavName(namespace="DAV:", name="all")),
        description="All",
        abstract=True,
        contained=(read,),
    )
    assert tostring(DavSupportedPrivilegeSerializerElement().serialize(privilege)) == (
        b'<D:supported-privilege xmlns:D="DAV:"><D:privilege><D:all /></D:privilege><D:abstract />'
        b'<D:description xml:lang="en">All</D:description>'
        b'<D:supported-privilege><D:privilege><D:read /></D:privilege><D:description xml:lang="en">Read</D:description>'
        b"</D:supported-privilege></D:supported-privilege>"
    )
