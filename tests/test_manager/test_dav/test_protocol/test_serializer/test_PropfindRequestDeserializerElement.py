"""Unit tests for PropfindRequestDeserializerElement - the properties asked by an element already parsed."""

from xml.etree.ElementTree import fromstring

import pytest

from app.manager.dav.protocol.DavProtocolConst import DAV_MAX_PROPERTIES
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest
from app.manager.dav.protocol.model.enums.PropfindKind import PropfindKind
from app.manager.dav.protocol.serializer.PropfindRequestDeserializerElement import PropfindRequestDeserializerElement
from app.utils import errors as err
from app.utils.exceptions import RequestException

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


def test_property_asked_once():
    """A property asked twice is answered once: a response holds each property of each resource asked."""
    propfind = _deserialize("<D:prop><D:getetag/><D:displayname/><D:getetag/></D:prop>")
    assert propfind.props == (DavName(namespace="DAV:", name="getetag"), DavName(namespace="DAV:", name="displayname"))


@pytest.mark.parametrize("element", ["prop", "include"])
def test_too_many_properties_refused(element):
    """Each property is answered for each resource, a Depth 1 multiplying them by the members."""
    names = "".join(f'<X:p{index} xmlns:X="urn:x"/>' for index in range(DAV_MAX_PROPERTIES + 1))
    children = f"<D:prop>{names}</D:prop>" if element == "prop" else f"<D:allprop/><D:include>{names}</D:include>"
    with pytest.raises(RequestException) as exc_info:
        _deserialize(children)
    assert exc_info.value.error is err.ERROR_DAV_REQUEST_TOO_LARGE
