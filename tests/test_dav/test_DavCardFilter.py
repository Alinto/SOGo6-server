"""Unit tests for DavCardFilter - the filter of an addressbook-query on a vCard."""

import pytest

from app.dav.DavCardFilter import DavCardFilter
from app.manager.dav.protocol.model.AddressBookFilter import AddressBookFilter
from app.manager.dav.protocol.model.AddressBookParamFilter import AddressBookParamFilter
from app.manager.dav.protocol.model.AddressBookPropFilter import AddressBookPropFilter
from app.manager.dav.protocol.model.DavTextMatch import DavTextMatch
from app.manager.dav.protocol.model.enums.DavCollation import DavCollation
from app.manager.dav.protocol.model.enums.DavFilterTest import DavFilterTest
from app.manager.dav.protocol.model.enums.DavMatchType import DavMatchType

VCARD = (
    "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Hélène Dupont\r\nN:Dupont;Hélène;;;\r\nNICKNAME:Lena\r\n"
    "item1.EMAIL;TYPE=INTERNET,WORK:helene@acme.com\r\nitem1.X-ABLabel:Office\r\nTEL;TYPE=CELL:+33 6 12 34 56 78\r\n"
    "UID:u1\r\nEND:VCARD\r\n"
)


def _text(text, match_type=DavMatchType.CONTAINS, collation=DavCollation.UNICODE_CASEMAP, negate=False):
    return DavTextMatch(text=text, match_type=match_type, collation=collation, negate=negate)


def _matches(*prop_filters, test=DavFilterTest.ANYOF):
    return DavCardFilter().matches(VCARD, AddressBookFilter(test=test, prop_filters=prop_filters))


# ========== Tests for matches ==========


def test_without_prop_filter_every_vcard():
    assert _matches()


@pytest.mark.parametrize(
    "text_match, expected",
    [
        (_text("HÉLÈNE"), True),
        (_text("helene"), False),
        (_text("Hélène Dupont", DavMatchType.EQUALS), True),
        (_text("Hélène", DavMatchType.EQUALS), False),
        (_text("hél", DavMatchType.STARTS_WITH), True),
        (_text("pont", DavMatchType.ENDS_WITH), True),
        (_text("hélène", collation=DavCollation.OCTET), False),
        (_text("HéLèNE", collation=DavCollation.ASCII_CASEMAP), True),
        (_text("HÉLÈNE", collation=DavCollation.ASCII_CASEMAP), False),
        (_text("Martin", negate=True), True),
    ],
)
def test_text_match_and_collations(text_match, expected):
    assert _matches(AddressBookPropFilter(name="FN", text_matches=(text_match,))) is expected


@pytest.mark.parametrize("name, expected", [("EMAIL", True), ("ITEM1.EMAIL", True), ("ITEM2.EMAIL", False)])
def test_property_named_with_or_without_its_group(name, expected):
    assert _matches(AddressBookPropFilter(name=name, text_matches=(_text("acme"),))) is expected


def test_is_not_defined_and_existence():
    assert _matches(AddressBookPropFilter(name="NOTE", is_not_defined=True))
    assert not _matches(AddressBookPropFilter(name="NICKNAME", is_not_defined=True))
    assert _matches(AddressBookPropFilter(name="NICKNAME"))


def test_param_filters():
    assert _matches(
        AddressBookPropFilter(
            name="TEL",
            param_filters=(AddressBookParamFilter(name="TYPE", text_match=_text("cell", DavMatchType.EQUALS)),),
        )
    )
    assert _matches(
        AddressBookPropFilter(name="TEL", param_filters=(AddressBookParamFilter(name="PREF", is_not_defined=True),))
    )
    assert not _matches(AddressBookPropFilter(name="TEL", param_filters=(AddressBookParamFilter(name="PREF"),)))


def test_anyof_and_allof():
    fn = AddressBookPropFilter(name="FN", text_matches=(_text("dupont"),))
    nickname = AddressBookPropFilter(name="NICKNAME", text_matches=(_text("bob"),))
    assert _matches(fn, nickname)
    assert not _matches(fn, nickname, test=DavFilterTest.ALLOF)
    both = AddressBookPropFilter(name="FN", test=DavFilterTest.ALLOF, text_matches=(_text("hél"), _text("bob")))
    assert not _matches(both)


# ========== Tests for search_text ==========


@pytest.mark.parametrize(
    "prop_filters, text",
    [
        (
            (
                AddressBookPropFilter(name="FN", text_matches=(_text("dupont"),)),
                AddressBookPropFilter(name="EMAIL", text_matches=(_text("dupont"),)),
            ),
            "dupont",
        ),
        (
            (
                AddressBookPropFilter(name="FN", text_matches=(_text("a"),)),
                AddressBookPropFilter(name="EMAIL", text_matches=(_text("b"),)),
            ),
            None,
        ),
        ((AddressBookPropFilter(name="FN", text_matches=(_text("a", negate=True),)),), None),
        ((AddressBookPropFilter(name="NOTE", is_not_defined=True),), None),
        (
            (
                AddressBookPropFilter(
                    name="TEL", text_matches=(_text("06"),), param_filters=(AddressBookParamFilter(name="TYPE"),)
                ),
            ),
            None,
        ),
        ((), None),
    ],
)
def test_search_text(prop_filters, text):
    assert DavCardFilter().search_text(AddressBookFilter(prop_filters=prop_filters)) == text
