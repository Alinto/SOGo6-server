"""Unit tests for DavHrefsSerializerElement - one href element per path."""

from xml.etree.ElementTree import tostring

from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavHrefs import DavHrefs
from app.manager.dav.protocol.serializer.DavHrefsSerializerElement import DavHrefsSerializerElement

# ========== Tests for serialize ==========


def test_one_href_per_path():
    elements = DavHrefsSerializerElement().serialize(
        DavHrefs(hrefs=(DavHref(path="/dav/a b/"), DavHref(path="mailto:alice@example.org")))
    )
    assert [tostring(element) for element in elements] == [
        b'<D:href xmlns:D="DAV:">/dav/a%20b/</D:href>',
        b'<D:href xmlns:D="DAV:">mailto:alice@example.org</D:href>',
    ]
