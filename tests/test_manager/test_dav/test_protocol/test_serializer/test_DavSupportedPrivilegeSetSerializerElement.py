"""Unit tests for DavSupportedPrivilegeSetSerializerElement - one supported-privilege element per top privilege."""

from xml.etree.ElementTree import tostring

from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavPrivilege import DavPrivilege
from app.manager.dav.protocol.model.DavSupportedPrivilege import DavSupportedPrivilege
from app.manager.dav.protocol.model.DavSupportedPrivilegeSet import DavSupportedPrivilegeSet
from app.manager.dav.protocol.serializer.DavSupportedPrivilegeSetSerializerElement import (
    DavSupportedPrivilegeSetSerializerElement,
)

# ========== Tests for serialize ==========


def test_one_supported_privilege_per_top_privilege():
    privileges = DavSupportedPrivilegeSet(
        privileges=(
            DavSupportedPrivilege(
                privilege=DavPrivilege(name=DavName(namespace="DAV:", name="read")), description="Read"
            ),
            DavSupportedPrivilege(
                privilege=DavPrivilege(name=DavName(namespace="DAV:", name="write")), description="Write"
            ),
        )
    )
    elements = DavSupportedPrivilegeSetSerializerElement().serialize(privileges)
    assert [tostring(element) for element in elements] == [
        b'<D:supported-privilege xmlns:D="DAV:"><D:privilege><D:read /></D:privilege>'
        b'<D:description xml:lang="en">Read</D:description></D:supported-privilege>',
        b'<D:supported-privilege xmlns:D="DAV:"><D:privilege><D:write /></D:privilege>'
        b'<D:description xml:lang="en">Write</D:description></D:supported-privilege>',
    ]
