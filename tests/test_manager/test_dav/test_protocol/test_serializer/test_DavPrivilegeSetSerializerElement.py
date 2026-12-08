"""Unit tests for DavPrivilegeSetSerializerElement - one privilege element per privilege."""

from xml.etree.ElementTree import tostring

from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.manager.dav.protocol.serializer.DavPrivilegeSetSerializerElement import DavPrivilegeSetSerializerElement

# ========== Tests for serialize ==========


def test_one_privilege_element_per_privilege():
    privileges = DavPrivilegeSet(privileges=("{DAV:}read", "{urn:ietf:params:xml:ns:caldav}read-free-busy"))
    elements = DavPrivilegeSetSerializerElement().serialize(privileges)
    assert [tostring(element) for element in elements] == [
        b'<D:privilege xmlns:D="DAV:"><D:read /></D:privilege>',
        b'<D:privilege xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:D="DAV:"><C:read-free-busy /></D:privilege>',
    ]
