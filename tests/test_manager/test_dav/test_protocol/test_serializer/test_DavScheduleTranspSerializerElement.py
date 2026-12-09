"""Unit tests for DavScheduleTranspSerializerElement - the opaque or transparent element."""

from xml.etree.ElementTree import tostring

import pytest

from app.manager.dav.protocol.model.DavScheduleTransp import DavScheduleTransp
from app.manager.dav.protocol.serializer.DavScheduleTranspSerializerElement import DavScheduleTranspSerializerElement

# ========== Tests for serialize ==========


@pytest.mark.parametrize("opaque, expected", [(True, b"opaque"), (False, b"transparent")])
def test_transparency(opaque, expected):
    elements = DavScheduleTranspSerializerElement().serialize(DavScheduleTransp(opaque=opaque))
    assert [tostring(element) for element in elements] == [
        b"<C:" + expected + b' xmlns:C="urn:ietf:params:xml:ns:caldav" />'
    ]
