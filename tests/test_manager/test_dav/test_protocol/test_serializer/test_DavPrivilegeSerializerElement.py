"""Unit tests for DavPrivilegeSerializerElement - the privilege element holding the name of the privilege."""

from xml.etree.ElementTree import tostring

from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavPrivilege import DavPrivilege
from app.manager.dav.protocol.serializer.DavPrivilegeSerializerElement import DavPrivilegeSerializerElement

# ========== Tests for serialize ==========


def test_name_in_privilege():
    element = DavPrivilegeSerializerElement().serialize(
        DavPrivilege(name=DavName(namespace="urn:ietf:params:xml:ns:caldav", name="read-free-busy"))
    )
    assert tostring(element) == (
        b'<D:privilege xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:D="DAV:"><C:read-free-busy /></D:privilege>'
    )
