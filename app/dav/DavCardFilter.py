from __future__ import annotations

from typing import TYPE_CHECKING

from app.manager.dav.protocol.model.enums.DavFilterTest import DavFilterTest
from app.module.contact.format.vcard.FormatEngineVcard import FormatEngineVcard

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.AddressBookFilter import AddressBookFilter
    from app.manager.dav.protocol.model.AddressBookParamFilter import AddressBookParamFilter
    from app.manager.dav.protocol.model.AddressBookPropFilter import AddressBookPropFilter
    from app.manager.dav.protocol.model.DavTextMatch import DavTextMatch
    from app.module.contact.format.ContentLine import ContentLine


class DavCardFilter:
    """Evaluate the filter of an addressbook-query on the vCard of an address object (RFC 6352 section 10.5).

    A property is matched by its name and, when the filter names one, its group ("item1.TEL"), case ignored. A text is
    matched against the value of the property as written, unescaped, or the value of a parameter, with the collation
    of the text-match: i;ascii-casemap folds the ASCII letters only, i;unicode-casemap every letter and the accents
    written apart (RFC 5051, approached by the NFKD form folded), i;octet compares the values as they are.
    """

    def matches(self, vcard: str, addressbook_filter: AddressBookFilter) -> bool:
        """Return whether the vCard meets the filter: any or all of its prop filters, every vCard without one."""
        lines: list[ContentLine] = [
            line for item in FormatEngineVcard.split_items(vcard) for line in FormatEngineVcard.parse_item(item)
        ]
        results: list[bool] = [
            self._prop_matches(lines, prop_filter) for prop_filter in addressbook_filter.prop_filters
        ]
        if not results:
            return True
        return addressbook_filter.test.combine(results)

    def search_text(self, addressbook_filter: AddressBookFilter) -> str | None:
        """Return the text every object the filter selects holds, which a directory searches its source for: the text
        of its text matches when they all look for the same one without negation, else None. A prop filter met by any
        of its param filters selects objects without the text."""
        texts: set[str] = set()
        for prop_filter in addressbook_filter.prop_filters:
            if prop_filter.is_not_defined or not prop_filter.text_matches:
                return None
            if prop_filter.param_filters and prop_filter.test is DavFilterTest.ANYOF:
                return None
            for text_match in prop_filter.text_matches:
                if text_match.negate:
                    return None
                texts.add(text_match.text)
        return texts.pop() if len(texts) == 1 else None

    def _prop_matches(self, lines: list[ContentLine], prop_filter: AddressBookPropFilter) -> bool:
        """Return whether a property of the vCard meets a prop-filter, or none is named so with is-not-defined."""
        group, _, name = prop_filter.name.rpartition(".")
        named: list[ContentLine] = [
            line for line in lines if line.name == name and (not group or (line.group or "").upper() == group)
        ]
        if prop_filter.is_not_defined:
            return not named
        for line in named:
            results: list[bool] = [
                self._text_matches(FormatEngineVcard.unescape_text(line.value), text_match)
                for text_match in prop_filter.text_matches
            ]
            results += [self._param_matches(line, param_filter) for param_filter in prop_filter.param_filters]
            if not results or prop_filter.test.combine(results):
                return True
        return False

    def _param_matches(self, line: ContentLine, param_filter: AddressBookParamFilter) -> bool:
        """Return whether a property meets a param-filter: the parameter present, with a value matching its text-match
        when it has one, or absent with is-not-defined."""
        values: list[str] = line.param_values(param_filter.name)
        if param_filter.is_not_defined:
            return not values
        if param_filter.text_match is None:
            return bool(values)
        return any(self._text_matches(value, param_filter.text_match) for value in values)

    def _text_matches(self, value: str, text_match: DavTextMatch) -> bool:
        """Return whether a value meets a text-match, negated when it asks it."""
        found: bool = text_match.match_type.matches(
            value=text_match.collation.fold(value), text=text_match.collation.fold(text_match.text)
        )
        return found != text_match.negate
