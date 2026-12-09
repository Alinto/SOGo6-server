"""Unit tests for DavResourceTypeSerializerElement - one empty element per type."""

from xml.etree.ElementTree import tostring

from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavResourceType import DavResourceType
from app.manager.dav.protocol.serializer.DavResourceTypeSerializerElement import DavResourceTypeSerializerElement

# ========== Tests for serialize ==========


def test_one_element_per_type():
    resource_type = DavResourceType(
        types=(
            DavName(namespace="DAV:", name="collection"),
            DavName(namespace="urn:ietf:params:xml:ns:caldav", name="calendar"),
        )
    )
    elements = DavResourceTypeSerializerElement().serialize(resource_type)
    assert [tostring(element) for element in elements] == [
        b'<D:collection xmlns:D="DAV:" />',
        b'<C:calendar xmlns:C="urn:ietf:params:xml:ns:caldav" />',
    ]
