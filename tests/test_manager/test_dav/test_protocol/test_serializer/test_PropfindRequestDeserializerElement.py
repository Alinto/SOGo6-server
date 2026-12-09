"""Unit tests for PropfindRequestDeserializerElement - the properties asked by an element already parsed."""

from xml.etree.ElementTree import fromstring

import pytest

from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest
from app.manager.dav.protocol.model.enums.PropfindKind import PropfindKind
from app.manager.dav.protocol.serializer.PropfindRequestDeserializerElement import PropfindRequestDeserializerElement

_deserializer = PropfindRequestDeserializerElement()


def _deserialize(children):
    return _deserializer.deserialize(fromstring(f'<D:propfind xmlns:D="DAV:">{children}</D:propfind>'))


# ========== Tests for deserialize ==========


@pytest.mark.parametrize(
    "children, propfind",
    [
        (
            "<D:prop><D:displayname/></D:prop>",
            PropfindRequest(kind=PropfindKind.PROP, props=(DavName(namespace="DAV:", name="displayname"),)),
        ),
        ("<D:propname/>", PropfindRequest(kind=PropfindKind.PROPNAME)),
        ("<D:allprop/>", PropfindRequest(kind=PropfindKind.ALLPROP)),
        # A report without any of them asks all the properties
        ("", PropfindRequest(kind=PropfindKind.ALLPROP)),
        # The first of them is the one read
        ("<D:propname/><D:prop><D:displayname/></D:prop>", PropfindRequest(kind=PropfindKind.PROPNAME)),
    ],
)
def test_deserialize(children, propfind):
    assert _deserialize(children) == propfind


def test_allprop_with_include():
    assert _deserialize("<D:allprop/><D:include><D:getetag/></D:include>") == PropfindRequest(
        kind=PropfindKind.ALLPROP, props=(DavName(namespace="DAV:", name="getetag"),)
    )
