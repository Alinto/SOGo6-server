"""Unit tests for AddressBookMultigetRequestDeserializerElement."""

from xml.etree.ElementTree import fromstring

import pytest

from app.manager.dav.protocol.model.AddressBookMultigetRequest import AddressBookMultigetRequest
from app.manager.dav.protocol.model.AddressDataRequest import AddressDataRequest
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest
from app.manager.dav.protocol.model.enums.PropfindKind import PropfindKind
from app.manager.dav.protocol.serializer.AddressBookMultigetRequestDeserializerElement import (
    AddressBookMultigetRequestDeserializerElement,
)
from app.utils import errors as err
from app.utils.exceptions import RequestException


def _deserialize(body):
    return AddressBookMultigetRequestDeserializerElement().deserialize(fromstring(body))


# ========== Tests for deserialize ==========


def test_rfc_example():
    """RFC 6352 section 8.7.1: vCard 3.0 by default, the prop elements of address-data not read."""
    body = (
        b'<C:addressbook-multiget xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:carddav">'
        b"<D:prop><D:getetag/><C:address-data><C:prop name='VERSION'/><C:prop name='UID'/></C:address-data></D:prop>"
        b"<D:href>/home/bernard/addressbook/vcf102.vcf</D:href>"
        b"<D:href>/home/bernard/addressbook/vcf1.vcf</D:href>"
        b"</C:addressbook-multiget>"
    )
    assert _deserialize(body) == AddressBookMultigetRequest(
        propfind=PropfindRequest(
            kind=PropfindKind.PROP,
            props=(
                DavName(namespace="DAV:", name="getetag"),
                DavName(namespace="urn:ietf:params:xml:ns:carddav", name="address-data"),
            ),
        ),
        hrefs=(
            DavHref(path="/home/bernard/addressbook/vcf102.vcf"),
            DavHref(path="/home/bernard/addressbook/vcf1.vcf"),
        ),
        address_data=AddressDataRequest(media_type="text/vcard", version="3.0"),
    )


def test_version_asked():
    body = (
        b'<C:addressbook-multiget xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:carddav">'
        b"<D:prop><C:address-data content-type='TEXT/VCARD' version=' 4.0 '/></D:prop>"
        b"<D:href>/dav/a/Contacts/personal/u.vcf</D:href></C:addressbook-multiget>"
    )
    assert _deserialize(body).address_data == AddressDataRequest(media_type="text/vcard", version="4.0")


def test_without_href_refused():
    with pytest.raises(RequestException) as exc_info:
        _deserialize(
            b'<C:addressbook-multiget xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:carddav">'
            b"<D:prop><D:getetag/></D:prop></C:addressbook-multiget>"
        )
    assert exc_info.value.error == err.ERROR_DAV_XML_INVALID
