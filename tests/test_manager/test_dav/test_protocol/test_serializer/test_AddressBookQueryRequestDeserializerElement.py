"""Unit tests for AddressBookQueryRequestDeserializerElement and the filter it reads."""

from xml.etree.ElementTree import fromstring

import pytest

from app.manager.dav.protocol.model.AddressBookFilter import AddressBookFilter
from app.manager.dav.protocol.model.AddressBookParamFilter import AddressBookParamFilter
from app.manager.dav.protocol.model.AddressBookPropFilter import AddressBookPropFilter
from app.manager.dav.protocol.model.AddressBookQueryRequest import AddressBookQueryRequest
from app.manager.dav.protocol.model.AddressDataRequest import AddressDataRequest
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavTextMatch import DavTextMatch
from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest
from app.manager.dav.protocol.model.enums.DavCollation import DavCollation
from app.manager.dav.protocol.model.enums.DavFilterTest import DavFilterTest
from app.manager.dav.protocol.model.enums.DavMatchType import DavMatchType
from app.manager.dav.protocol.model.enums.PropfindKind import PropfindKind
from app.manager.dav.protocol.serializer.AddressBookQueryRequestDeserializerElement import (
    AddressBookQueryRequestDeserializerElement,
)
from app.utils import errors as err
from app.utils.exceptions import RequestException

ADDRESS_DATA = DavName(namespace="urn:ietf:params:xml:ns:carddav", name="address-data")
GETETAG = DavName(namespace="DAV:", name="getetag")


def _query(filter_xml, extra=b""):
    return AddressBookQueryRequestDeserializerElement().deserialize(
        fromstring(
            b'<C:addressbook-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:carddav">'
            b"<D:prop><D:getetag/><C:address-data><C:prop name='FN'/></C:address-data></D:prop>"
            + filter_xml
            + extra
            + b"</C:addressbook-query>"
        )
    )


# ========== Tests for deserialize ==========


def test_rfc_example_equals():
    """RFC 6352 section 8.6.3."""
    query = _query(
        b"<C:filter><C:prop-filter name='NICKNAME'>"
        b"<C:text-match collation='i;unicode-casemap' match-type='equals'>me</C:text-match>"
        b"</C:prop-filter></C:filter>"
    )
    assert query == AddressBookQueryRequest(
        propfind=PropfindRequest(kind=PropfindKind.PROP, props=(GETETAG, ADDRESS_DATA)),
        addressbook_filter=AddressBookFilter(
            prop_filters=(
                AddressBookPropFilter(
                    name="NICKNAME",
                    text_matches=(
                        DavTextMatch(text="me", match_type=DavMatchType.EQUALS, collation=DavCollation.UNICODE_CASEMAP),
                    ),
                ),
            )
        ),
    )


def test_rfc_example_anyof_with_limit():
    """RFC 6352 section 8.6.4: contains by default, two prop filters, two results at most."""
    query = _query(
        b"<C:filter test='anyof'>"
        b"<C:prop-filter name='FN'><C:text-match>daboo</C:text-match></C:prop-filter>"
        b"<C:prop-filter name='EMAIL'><C:text-match>daboo</C:text-match></C:prop-filter>"
        b"</C:filter>",
        b"<C:limit><C:nresults>2</C:nresults></C:limit>",
    )
    contains = DavTextMatch(text="daboo", match_type=DavMatchType.CONTAINS, collation=DavCollation.UNICODE_CASEMAP)
    assert (query.addressbook_filter, query.limit) == (
        AddressBookFilter(
            test=DavFilterTest.ANYOF,
            prop_filters=(
                AddressBookPropFilter(name="FN", text_matches=(contains,)),
                AddressBookPropFilter(name="EMAIL", text_matches=(contains,)),
            ),
        ),
        2,
    )


def test_param_filters_and_is_not_defined():
    query = _query(
        b"<C:filter test='allof'>"
        b"<C:prop-filter name='item1.tel' test='allof'>"
        b"<C:text-match negate-condition='yes' match-type='starts-with' collation='i;octet'>+33</C:text-match>"
        b"<C:param-filter name='type'><C:text-match match-type='equals'>cell</C:text-match></C:param-filter>"
        b"<C:param-filter name='PREF'><C:is-not-defined/></C:param-filter>"
        b"<C:param-filter name='X-SERVICE'/>"
        b"</C:prop-filter>"
        b"<C:prop-filter name='NOTE'><C:is-not-defined/></C:prop-filter>"
        b"</C:filter>"
    )
    assert query.addressbook_filter == AddressBookFilter(
        test=DavFilterTest.ALLOF,
        prop_filters=(
            AddressBookPropFilter(
                name="ITEM1.TEL",
                test=DavFilterTest.ALLOF,
                text_matches=(
                    DavTextMatch(
                        text="+33", match_type=DavMatchType.STARTS_WITH, collation=DavCollation.OCTET, negate=True
                    ),
                ),
                param_filters=(
                    AddressBookParamFilter(
                        name="TYPE",
                        text_match=DavTextMatch(
                            text="cell", match_type=DavMatchType.EQUALS, collation=DavCollation.UNICODE_CASEMAP
                        ),
                    ),
                    AddressBookParamFilter(name="PREF", is_not_defined=True),
                    AddressBookParamFilter(name="X-SERVICE"),
                ),
            ),
            AddressBookPropFilter(name="NOTE", is_not_defined=True),
        ),
    )


def test_empty_filter_and_address_data_asked():
    query = AddressBookQueryRequestDeserializerElement().deserialize(
        fromstring(
            b'<C:addressbook-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:carddav">'
            b"<D:prop><C:address-data content-type='text/vcard' version='4.0'/></D:prop><C:filter/>"
            b"</C:addressbook-query>"
        )
    )
    assert (query.addressbook_filter, query.address_data, query.limit) == (
        AddressBookFilter(),
        AddressDataRequest(media_type="text/vcard", version="4.0"),
        None,
    )


@pytest.mark.parametrize(
    "filter_xml, error",
    [
        (b"", err.ERROR_DAV_XML_INVALID),
        (b"<C:filter/><C:filter/>", err.ERROR_DAV_XML_INVALID),
        (b"<C:filter test='some'/>", err.ERROR_DAV_XML_INVALID),
        (b"<C:filter><C:prop-filter/></C:filter>", err.ERROR_DAV_XML_INVALID),
        (
            b"<C:filter><C:prop-filter name='FN'><C:is-not-defined/><C:text-match>a</C:text-match></C:prop-filter>"
            b"</C:filter>",
            err.ERROR_DAV_XML_INVALID,
        ),
        (b"<C:filter><C:param-filter name='TYPE'/></C:filter>", err.ERROR_DAV_XML_INVALID),
        (
            b"<C:filter><C:prop-filter name='FN'><C:text-match match-type='like'>a</C:text-match></C:prop-filter>"
            b"</C:filter>",
            err.ERROR_DAV_XML_INVALID,
        ),
        (
            b"<C:filter><C:prop-filter name='FN'><C:text-match negate-condition='maybe'>a</C:text-match>"
            b"</C:prop-filter></C:filter>",
            err.ERROR_DAV_XML_INVALID,
        ),
        (
            b"<C:filter><C:prop-filter name='FN'><C:text-match collation='i;basic'>a</C:text-match></C:prop-filter>"
            b"</C:filter>",
            err.ERROR_DAV_COLLATION_NOT_SUPPORTED,
        ),
    ],
)
def test_refused(filter_xml, error):
    with pytest.raises(RequestException) as exc_info:
        _query(filter_xml)
    assert exc_info.value.error == error


@pytest.mark.parametrize("nresults", ["-1", "²", "1.5", "1" * 11])
def test_limit_not_digits_refused(nresults):
    with pytest.raises(RequestException) as exc_info:
        _query(b"<C:filter/>", f"<C:limit><C:nresults>{nresults}</C:nresults></C:limit>".encode())
    assert exc_info.value.error == err.ERROR_DAV_XML_INVALID


def test_default_collation_and_elements_out_of_carddav_ignored():
    query = _query(
        b"<C:filter xmlns:X='urn:x'><X:other/><C:prop-filter name='FN'>"
        b"<C:text-match collation='default'>a</C:text-match></C:prop-filter></C:filter>"
    )
    assert query.addressbook_filter.prop_filters[0].text_matches[0].collation == DavCollation.UNICODE_CASEMAP


def test_too_many_conditions_refused():
    # Each condition is evaluated on each card of the address book: their number is bounded, as the hrefs
    conditions = b"<C:prop-filter name='FN'><C:text-match>a</C:text-match></C:prop-filter>" * 60
    with pytest.raises(RequestException) as raised:
        _query(b"<C:filter>" + conditions + b"</C:filter>")
    assert raised.value.error == err.ERROR_DAV_REQUEST_TOO_LARGE


def test_too_long_text_refused():
    # Each text is folded for each property of each card: its length is bounded
    with pytest.raises(RequestException) as raised:
        _query(b"<C:filter><C:prop-filter name='FN'><C:text-match>" + b"a" * 5000 + b"</C:text-match></C:prop-filter>"
               b"</C:filter>")
    assert raised.value.error == err.ERROR_DAV_REQUEST_TOO_LARGE
