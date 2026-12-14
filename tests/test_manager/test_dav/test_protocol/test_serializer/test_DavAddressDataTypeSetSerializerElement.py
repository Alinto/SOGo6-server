"""Unit tests for the serializers of the supported-address-data and supported-collation-set properties."""

from app.manager.dav.protocol.model.DavAddressDataTypeSet import DavAddressDataTypeSet
from app.manager.dav.protocol.model.DavCollationSet import DavCollationSet
from app.manager.dav.protocol.model.enums.DavCollation import DavCollation
from app.manager.dav.protocol.serializer.DavAddressDataTypeSetSerializerElement import (
    DavAddressDataTypeSetSerializerElement,
)
from app.manager.dav.protocol.serializer.DavCollationSetSerializerElement import DavCollationSetSerializerElement


def test_address_data_types():
    elements = DavAddressDataTypeSetSerializerElement().serialize(DavAddressDataTypeSet(versions=("3.0", "4.0")))
    assert [(element.get("content-type"), element.get("version")) for element in elements] == [
        ("text/vcard", "3.0"),
        ("text/vcard", "4.0"),
    ]
    assert elements[0].tag == "{urn:ietf:params:xml:ns:carddav}address-data-type"


def test_collations():
    elements = DavCollationSetSerializerElement().serialize(
        DavCollationSet(collations=(DavCollation.ASCII_CASEMAP, DavCollation.UNICODE_CASEMAP))
    )
    assert [(element.tag, element.text) for element in elements] == [
        ("{urn:ietf:params:xml:ns:carddav}supported-collation", "i;ascii-casemap"),
        ("{urn:ietf:params:xml:ns:carddav}supported-collation", "i;unicode-casemap"),
    ]
