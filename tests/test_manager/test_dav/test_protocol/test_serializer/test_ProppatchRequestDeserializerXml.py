"""Unit tests for ProppatchRequestDeserializerXml."""

import pytest

from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavScheduleTransp import DavScheduleTransp
from app.manager.dav.protocol.model.DavText import DavText
from app.manager.dav.protocol.model.ProppatchRequest import ProppatchRequest
from app.manager.dav.protocol.serializer.ProppatchRequestDeserializerXml import ProppatchRequestDeserializerXml
from app.utils import errors as err
from app.utils.exceptions import RequestException

DISPLAYNAME = DavName(namespace="DAV:", name="displayname")
COLOR = DavName(namespace="http://apple.com/ns/ical/", name="calendar-color")
DESCRIPTION = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="calendar-description")
TRANSP = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="schedule-calendar-transp")

_deserializer = ProppatchRequestDeserializerXml()


def _body(instructions):
    return (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<D:propertyupdate xmlns:D="DAV:" xmlns:A="http://apple.com/ns/ical/" '
        b'xmlns:C="urn:ietf:params:xml:ns:caldav">' + instructions + b"</D:propertyupdate>"
    )


# ========== Tests for deserialize ==========


def test_set_and_remove():
    body = _body(
        b"<D:set><D:prop><D:displayname>Work</D:displayname><A:calendar-color>#FF2968FF</A:calendar-color></D:prop>"
        b"</D:set><D:remove><D:prop><C:calendar-description/></D:prop></D:remove>"
    )
    assert _deserializer.deserialize(body) == ProppatchRequest(
        props=DavProps(
            values={DISPLAYNAME: DavText(value="Work"), COLOR: DavText(value="#FF2968FF")},
            removed=frozenset({DESCRIPTION}),
        )
    )


def test_last_instruction_wins():
    body = _body(
        b"<D:set><D:prop><A:calendar-color>#FF2968</A:calendar-color></D:prop></D:set>"
        b"<D:remove><D:prop><A:calendar-color/><D:displayname/></D:prop></D:remove>"
        b"<D:set><D:prop><D:displayname>Work</D:displayname></D:prop></D:set>"
    )
    assert _deserializer.deserialize(body).props == DavProps(
        values={DISPLAYNAME: DavText(value="Work")}, removed=frozenset({COLOR})
    )


def test_value_read_in_its_type():
    body = _body(
        b"<D:set><D:prop><C:schedule-calendar-transp><C:transparent/></C:schedule-calendar-transp></D:prop></D:set>"
    )
    assert _deserializer.deserialize(body).props.values == {TRANSP: DavScheduleTransp(opaque=False)}


@pytest.mark.parametrize(
    "value",
    [
        # A transparency neither opaque nor transparent, and a text holding elements
        b"<C:schedule-calendar-transp/>",
        b"<D:displayname>Work<D:href>/a</D:href></D:displayname>",
    ],
)
def test_value_not_readable_refused(value):
    body = _body(b"<D:set><D:prop>" + value + b"<A:calendar-color>#FF2968</A:calendar-color></D:prop></D:set>")
    proppatch = _deserializer.deserialize(body)
    assert list(proppatch.refused.values()) == [err.ERROR_DAV_PROPERTY_VALUE_INVALID]
    # The property refused is neither set nor removed
    assert proppatch.props == DavProps(values={COLOR: DavText(value="#FF2968")})


def test_value_refused_not_taken_again():
    # The body is refused: a valid value of the property afterwards does not make it written
    body = _body(
        b"<D:set><D:prop><C:schedule-calendar-transp/></D:prop></D:set>"
        b"<D:set><D:prop><C:schedule-calendar-transp><C:opaque/></C:schedule-calendar-transp></D:prop></D:set>"
    )
    proppatch = _deserializer.deserialize(body)
    assert proppatch.refused == {TRANSP: err.ERROR_DAV_PROPERTY_VALUE_INVALID}
    assert proppatch.props == DavProps()


def test_value_refused_not_removed_afterwards():
    body = _body(
        b"<D:set><D:prop><C:schedule-calendar-transp/></D:prop></D:set>"
        b"<D:remove><D:prop><C:schedule-calendar-transp/></D:prop></D:remove>"
    )
    proppatch = _deserializer.deserialize(body)
    assert proppatch.refused == {TRANSP: err.ERROR_DAV_PROPERTY_VALUE_INVALID}
    assert proppatch.props == DavProps()


def test_cdata_value():
    body = _body(
        b"<D:set><D:prop><C:calendar-timezone><![CDATA[BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n]]></C:calendar-timezone>"
        b"</D:prop></D:set>"
    )
    assert _deserializer.deserialize(body).props.values == {
        DavName(namespace="urn:ietf:params:xml:ns:caldav", name="calendar-timezone"): DavText(
            value="BEGIN:VCALENDAR\nEND:VCALENDAR\n"
        )
    }


def test_unknown_elements_ignored():
    body = (
        b'<propertyupdate xmlns="DAV:" xmlns:X="urn:example"><X:unknown/>'
        b"<set><prop><displayname>Work</displayname></prop></set></propertyupdate>"
    )
    assert _deserializer.deserialize(body).props == DavProps(values={DISPLAYNAME: DavText(value="Work")})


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
