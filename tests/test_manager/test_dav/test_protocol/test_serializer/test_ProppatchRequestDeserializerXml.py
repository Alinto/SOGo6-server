"""Unit tests for ProppatchRequestDeserializerXml."""

import pytest

from app.manager.dav.protocol.model.DavPropertyUpdate import DavPropertyUpdate
from app.manager.dav.protocol.model.ProppatchRequest import ProppatchRequest
from app.manager.dav.protocol.serializer.ProppatchRequestDeserializerXml import ProppatchRequestDeserializerXml
from app.utils import errors as err
from app.utils.exceptions import RequestException

COLOR = "{http://apple.com/ns/ical/}calendar-color"
TRANSP = "{urn:ietf:params:xml:ns:caldav}schedule-calendar-transp"

_deserializer = ProppatchRequestDeserializerXml()

# ========== Tests for deserialize ==========


def test_set_and_remove_in_document_order():
    body = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<D:propertyupdate xmlns:D="DAV:" xmlns:A="http://apple.com/ns/ical/">'
        b"<D:set><D:prop><D:displayname>Work</D:displayname><A:calendar-color>#FF2968FF</A:calendar-color></D:prop>"
        b"</D:set>"
        b"<D:remove><D:prop><A:calendar-color/></D:prop></D:remove>"
        b"</D:propertyupdate>"
    )
    assert _deserializer.deserialize(body) == ProppatchRequest(
        updates=(
            DavPropertyUpdate(name="{DAV:}displayname", text="Work"),
            DavPropertyUpdate(name=COLOR, text="#FF2968FF"),
            DavPropertyUpdate(name=COLOR, remove=True),
        )
    )


def test_value_with_elements():
    body = (
        b'<propertyupdate xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">'
        b"<set><prop><C:schedule-calendar-transp><C:transparent/></C:schedule-calendar-transp></prop></set>"
        b"</propertyupdate>"
    )
    assert _deserializer.deserialize(body) == ProppatchRequest(
        updates=(DavPropertyUpdate(name=TRANSP, elements=("{urn:ietf:params:xml:ns:caldav}transparent",)),)
    )


def test_cdata_value():
    body = (
        b'<propertyupdate xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"><set><prop>'
        b"<C:calendar-timezone><![CDATA[BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n]]></C:calendar-timezone>"
        b"</prop></set></propertyupdate>"
    )
    assert _deserializer.deserialize(body).updates == (
        DavPropertyUpdate(
            name="{urn:ietf:params:xml:ns:caldav}calendar-timezone", text="BEGIN:VCALENDAR\nEND:VCALENDAR\n"
        ),
    )


def test_unknown_elements_ignored():
    body = (
        b'<propertyupdate xmlns="DAV:" xmlns:X="urn:example"><X:unknown/>'
        b"<set><prop><displayname>Work</displayname></prop></set></propertyupdate>"
    )
    assert _deserializer.deserialize(body).updates == (DavPropertyUpdate(name="{DAV:}displayname", text="Work"),)


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b'<propertyupdate xmlns="DAV:"><set>',
        b'<propfind xmlns="DAV:"><prop><displayname/></prop></propfind>',
        b'<propertyupdate xmlns="DAV:"/>',
        b'<propertyupdate xmlns="DAV:"><set/></propertyupdate>',
        b'<propertyupdate xmlns="DAV:"><remove><prop/></remove></propertyupdate>',
        b"<propertyupdate><set><prop><displayname>Work</displayname></prop></set></propertyupdate>",
        b'<!DOCTYPE propertyupdate [<!ENTITY a "aaaa">]>'
        b'<propertyupdate xmlns="DAV:"><set><prop><displayname>&a;</displayname></prop></set></propertyupdate>',
    ],
)
def test_invalid_body(body):
    with pytest.raises(RequestException) as ex:
        _deserializer.deserialize(body)
    assert ex.value.error is err.ERROR_DAV_XML_INVALID
