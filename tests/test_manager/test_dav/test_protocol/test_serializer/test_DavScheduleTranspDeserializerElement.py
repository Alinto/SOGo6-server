"""Unit tests for DavScheduleTranspDeserializerElement."""

from xml.etree.ElementTree import fromstring

import pytest

from app.manager.dav.protocol.model.DavScheduleTransp import DavScheduleTransp
from app.manager.dav.protocol.serializer.DavScheduleTranspDeserializerElement import (
    DavScheduleTranspDeserializerElement,
)
from app.utils import errors as err
from app.utils.exceptions import RequestException

_deserializer = DavScheduleTranspDeserializerElement()


def _transp(children):
    return fromstring(
        '<C:schedule-calendar-transp xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:D="DAV:">'
        + children
        + "</C:schedule-calendar-transp>"
    )


# ========== Tests for deserialize ==========


@pytest.mark.parametrize("children, opaque", [("<C:opaque/>", True), (" <C:transparent/> ", False)])
def test_deserialize(children, opaque):
    assert _deserializer.deserialize(_transp(children)) == DavScheduleTransp(opaque=opaque)


@pytest.mark.parametrize("children", ["", "opaque", "<C:opaque/><C:transparent/>", "<D:opaque/>"])
def test_value_refused(children):
    with pytest.raises(RequestException) as ex:
        _deserializer.deserialize(_transp(children))
    assert ex.value.error is err.ERROR_DAV_PROPERTY_VALUE_INVALID
