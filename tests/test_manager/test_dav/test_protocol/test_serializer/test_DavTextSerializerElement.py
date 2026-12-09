"""Unit tests for DavTextSerializerElement - the text of a property, without the characters XML 1.0 forbids."""

from app.manager.dav.protocol.model.DavText import DavText
from app.manager.dav.protocol.serializer.DavTextSerializerElement import DavTextSerializerElement

# ========== Tests for serialize ==========


def test_forbidden_characters_removed():
    assert DavTextSerializerElement().serialize(DavText(value="Week\x01\x0b\ud800ly\tplan\n")) == "Weekly\tplan\n"
