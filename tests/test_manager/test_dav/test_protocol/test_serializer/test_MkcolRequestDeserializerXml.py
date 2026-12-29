"""Unit tests for MkcolRequestDeserializerXml."""

import pytest

from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_CALENDAR,
    CALDAV_MKCALENDAR,
    CARDDAV_ADDRESSBOOK,
    DAV_COLLECTION,
    DAV_MKCOL,
)
from app.manager.dav.protocol.model.DavComponentSet import DavComponentSet
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavText import DavText
from app.manager.dav.protocol.model.MkcolRequest import MkcolRequest
from app.manager.dav.protocol.model.enums.DavComponent import DavComponent
from app.manager.dav.protocol.serializer.MkcolRequestDeserializerXml import MkcolRequestDeserializerXml
from app.utils import errors as err
from app.utils.exceptions import RequestException

DISPLAYNAME = DavName(namespace="DAV:", name="displayname")
COLOR = DavName(namespace="http://apple.com/ns/ical/", name="calendar-color")
COMPONENTS = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="supported-calendar-component-set")
_NS = (
    b'xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:CR="urn:ietf:params:xml:ns:carddav" '
    b'xmlns:A="http://apple.com/ns/ical/"'
)

_mkcalendar = MkcolRequestDeserializerXml(
    root=CALDAV_MKCALENDAR, resource_types=frozenset({DAV_COLLECTION, CALDAV_CALENDAR})
)
_mkcol = MkcolRequestDeserializerXml(root=DAV_MKCOL, resource_types=frozenset({DAV_COLLECTION}))


# ========== Tests for deserialize ==========


def test_mkcalendar_as_apple_sends_it():
    body = (
        b"<C:mkcalendar " + _NS + b"><D:set><D:prop><D:displayname>Work</D:displayname>"
        b"<A:calendar-color>#FF2968FF</A:calendar-color><C:supported-calendar-component-set>"
        b'<C:comp name="VTODO"/></C:supported-calendar-component-set></D:prop></D:set></C:mkcalendar>'
    )
    assert _mkcalendar.deserialize(body) == MkcolRequest(
        resource_types=frozenset({DAV_COLLECTION, CALDAV_CALENDAR}),
        props=DavProps(
            values={
                DISPLAYNAME: DavText(value="Work"),
                COLOR: DavText(value="#FF2968FF"),
                COMPONENTS: DavComponentSet(components=(DavComponent.VTODO,)),
            }
        ),
    )


def test_empty_body():
    assert _mkcalendar.deserialize(b"") == MkcolRequest(resource_types=frozenset({DAV_COLLECTION, CALDAV_CALENDAR}))
    assert _mkcol.deserialize(b" \n") == MkcolRequest(resource_types=frozenset({DAV_COLLECTION}))


def test_mkcol_resourcetype():
    body = (
        b"<D:mkcol " + _NS + b"><D:set><D:prop><D:resourcetype><D:collection/><CR:addressbook/></D:resourcetype>"
        b"<D:displayname>Friends</D:displayname></D:prop></D:set></D:mkcol>"
    )
    assert _mkcol.deserialize(body) == MkcolRequest(
        resource_types=frozenset({DAV_COLLECTION, CARDDAV_ADDRESSBOOK}),
        props=DavProps(values={DISPLAYNAME: DavText(value="Friends")}),
    )


def test_value_refused():
    body = (
        b"<C:mkcalendar " + _NS + b"><D:set><D:prop><D:displayname><D:b/></D:displayname>"
        b'<C:supported-calendar-component-set><C:comp name="VPOLL"/></C:supported-calendar-component-set>'
        b"<A:calendar-color>red</A:calendar-color></D:prop></D:set></C:mkcalendar>"
    )
    request = _mkcalendar.deserialize(body)
    assert request.refused == {
        DISPLAYNAME: err.ERROR_DAV_PROPERTY_VALUE_INVALID,
        COMPONENTS: err.ERROR_DAV_PROPERTY_VALUE_INVALID,
    }
    assert request.props == DavProps(values={COLOR: DavText(value="red")})


@pytest.mark.parametrize(
    "body",
    [
        b"<D:mkcol " + _NS + b"/>",
        b"<C:mkcalendar " + _NS + b"><D:set/></C:mkcalendar>",
        b"not xml",
    ],
)
def test_invalid_body(body):
    with pytest.raises(RequestException) as ex:
        _mkcalendar.deserialize(body)
    assert ex.value.error is err.ERROR_DAV_XML_INVALID
