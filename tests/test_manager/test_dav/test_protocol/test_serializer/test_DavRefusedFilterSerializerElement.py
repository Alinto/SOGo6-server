"""Unit tests for DavRefusedFilterSerializerElement - the empty filter element, with its name."""

from xml.etree.ElementTree import tostring

from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavRefusedFilter import DavRefusedFilter
from app.manager.dav.protocol.serializer.DavRefusedFilterSerializerElement import DavRefusedFilterSerializerElement

# ========== Tests for serialize ==========


def test_filter_named():
    refused_filter = DavRefusedFilter(
        element=DavName(namespace="urn:ietf:params:xml:ns:caldav", name="comp-filter"), name="VJOURNAL"
    )
    assert tostring(DavRefusedFilterSerializerElement().serialize(refused_filter)) == (
        b'<C:comp-filter xmlns:C="urn:ietf:params:xml:ns:caldav" name="VJOURNAL" />'
    )
