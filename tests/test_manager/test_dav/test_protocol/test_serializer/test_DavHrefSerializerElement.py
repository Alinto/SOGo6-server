"""Unit tests for DavHrefSerializerElement - the href element of a path, percent-encoded."""

from xml.etree.ElementTree import tostring

from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.serializer.DavHrefSerializerElement import DavHrefSerializerElement

# ========== Tests for serialize ==========


def test_path_percent_encoded():
    element = DavHrefSerializerElement().serialize(DavHref(path="/dav/alice+tag@example.org/r\u00e9union 50%/"))
    assert tostring(element) == b'<D:href xmlns:D="DAV:">/dav/alice+tag@example.org/r%C3%A9union%2050%25/</D:href>'
