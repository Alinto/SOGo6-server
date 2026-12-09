"""Unit tests for ExpandPropertyRequestDeserializerElement."""

from xml.etree.ElementTree import fromstring

import pytest

from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.ExpandProperty import ExpandProperty
from app.manager.dav.protocol.serializer.ExpandPropertyRequestDeserializerElement import (
    ExpandPropertyRequestDeserializerElement,
)
from app.utils import errors as err
from app.utils.exceptions import RequestException

CALDAV = "urn:ietf:params:xml:ns:caldav"


def _deserialize(properties):
    body = '<D:expand-property xmlns:D="DAV:">' + properties + "</D:expand-property>"
    return ExpandPropertyRequestDeserializerElement().deserialize(fromstring(body))


# ========== Tests for deserialize ==========


def test_properties_nested():
    report = _deserialize(
        '<D:property name="current-user-principal"><D:property name="displayname"/>'
        f'<D:property name="calendar-home-set" namespace="{CALDAV}"/></D:property>'
        '<D:property name="displayname"/><D:unknown/>'
    )
    assert report.properties == (
        ExpandProperty(
            name=DavName(namespace="DAV:", name="current-user-principal"),
            properties=(
                ExpandProperty(name=DavName(namespace="DAV:", name="displayname")),
                ExpandProperty(name=DavName(namespace=CALDAV, name="calendar-home-set")),
            ),
        ),
        ExpandProperty(name=DavName(namespace="DAV:", name="displayname")),
    )


def test_three_levels():
    level = '<D:property name="a">{}</D:property>'
    report = _deserialize(level.format(level.format(level.format(""))))
    assert report.properties[0].properties[0].properties[0] == ExpandProperty(name=DavName(namespace="DAV:", name="a"))


def test_property_asked_again_read_once():
    report = _deserialize(
        '<D:property name="displayname"/><D:property name="displayname"><D:property name="owner"/></D:property>'
    )
    assert report.properties == (ExpandProperty(name=DavName(namespace="DAV:", name="displayname")),)


@pytest.mark.parametrize(
    "properties",
    [
        "<D:property/>",
        '<D:property name=""/>',
        '<D:property name="a"><D:property name="b"><D:property name="c"><D:property name="d"/></D:property>'
        "</D:property></D:property>",
    ],
)
def test_properties_invalid(properties):
    with pytest.raises(RequestException) as ex:
        _deserialize(properties)
    assert ex.value.error is err.ERROR_DAV_XML_INVALID
