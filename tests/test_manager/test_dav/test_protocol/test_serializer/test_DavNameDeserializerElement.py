"""Unit tests for DavNameDeserializerElement - the namespace and the local name of a tag."""

from xml.etree.ElementTree import Element

import pytest

from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.serializer.DavNameDeserializerElement import DavNameDeserializerElement

# ========== Tests for deserialize ==========


@pytest.mark.parametrize(
    "tag, name",
    [
        (
            "{http://apple.com/ns/ical/}calendar-color",
            DavName(namespace="http://apple.com/ns/ical/", name="calendar-color"),
        ),
        ("x-without-namespace", DavName(namespace="", name="x-without-namespace")),
    ],
)
def test_name_of_the_tag(tag, name):
    assert DavNameDeserializerElement().deserialize(Element(tag)) == name
