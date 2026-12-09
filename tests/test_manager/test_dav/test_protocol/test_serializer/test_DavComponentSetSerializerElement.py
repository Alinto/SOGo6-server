"""Unit tests for DavComponentSetSerializerElement - one comp element per component."""

from xml.etree.ElementTree import tostring

from app.manager.dav.protocol.model.DavComponentSet import DavComponentSet
from app.manager.dav.protocol.model.enums.DavComponent import DavComponent
from app.manager.dav.protocol.serializer.DavComponentSetSerializerElement import DavComponentSetSerializerElement

# ========== Tests for serialize ==========


def test_one_comp_per_component():
    elements = DavComponentSetSerializerElement().serialize(
        DavComponentSet(components=(DavComponent.VEVENT, DavComponent.VTODO))
    )
    assert [tostring(element) for element in elements] == [
        b'<C:comp xmlns:C="urn:ietf:params:xml:ns:caldav" name="VEVENT" />',
        b'<C:comp xmlns:C="urn:ietf:params:xml:ns:caldav" name="VTODO" />',
    ]
