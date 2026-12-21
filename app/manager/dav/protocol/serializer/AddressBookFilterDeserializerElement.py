from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import (
    CARDDAV_IS_NOT_DEFINED,
    CARDDAV_PARAM_FILTER,
    CARDDAV_PROP_FILTER,
    CARDDAV_TEXT_MATCH,
    DAV_MAX_FILTERS,
    NS_CARDDAV,
)
from app.manager.dav.protocol.model.AddressBookFilter import AddressBookFilter
from app.manager.dav.protocol.model.AddressBookParamFilter import AddressBookParamFilter
from app.manager.dav.protocol.model.AddressBookPropFilter import AddressBookPropFilter
from app.manager.dav.protocol.model.DavTextMatch import DavTextMatch
from app.manager.dav.protocol.model.enums.DavFilterTest import DavFilterTest
from app.manager.dav.protocol.serializer.DavTextMatchDeserializerElement import DavTextMatchDeserializerElement
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer


class AddressBookFilterDeserializerElement(Deserializer[Element, AddressBookFilter]):
    """Read the filter of a report addressbook-query (RFC 6352 section 10.5): its prop filters, their text matches and
    their param filters. Every condition of CardDAV is served, on any property and any parameter. The elements out of
    CardDAV are ignored (RFC 4918 section 17); an element of CardDAV the RFC does not place there is refused."""

    def __init__(self) -> None:
        self._text_match_deserializer: DavTextMatchDeserializerElement = DavTextMatchDeserializerElement()

    def deserialize(self, data: Element) -> AddressBookFilter:
        """
        Read the test of the filter and its prop filters.

        :param data: The filter element
        :type data: Element
        :raises RequestException: ERROR_DAV_XML_INVALID for an unknown test, a condition misplaced or without name,
            is-not-defined with other conditions, or the errors of a text-match, ERROR_DAV_REQUEST_TOO_LARGE for more
            than DAV_MAX_FILTERS conditions
        :return: The filter
        :rtype: AddressBookFilter
        """
        # The filter element is one of CardDAV
        conditions: int = sum(1 for element in data.iter() if element.tag.startswith(f"{{{NS_CARDDAV}}}")) - 1
        if conditions > DAV_MAX_FILTERS:
            raise RequestException(error=err.ERROR_DAV_REQUEST_TOO_LARGE)
        prop_filters: list[AddressBookPropFilter] = [
            self._prop_filter(condition) for condition in self._conditions(data, (CARDDAV_PROP_FILTER,))
        ]
        return AddressBookFilter(test=self._test(data), prop_filters=tuple(prop_filters))

    def _prop_filter(self, data: Element) -> AddressBookPropFilter:
        """Read a prop-filter: is-not-defined alone, or its text matches and its param filters."""
        conditions: list[Element] = self._conditions(
            data, (CARDDAV_IS_NOT_DEFINED, CARDDAV_TEXT_MATCH, CARDDAV_PARAM_FILTER)
        )
        is_not_defined: bool = self._is_not_defined(conditions)
        text_matches: list[DavTextMatch] = [
            self._text_match_deserializer.deserialize(condition)
            for condition in conditions
            if condition.tag == CARDDAV_TEXT_MATCH
        ]
        param_filters: list[AddressBookParamFilter] = [
            self._param_filter(condition) for condition in conditions if condition.tag == CARDDAV_PARAM_FILTER
        ]
        return AddressBookPropFilter(
            name=self._name(data),
            test=self._test(data),
            is_not_defined=is_not_defined,
            text_matches=tuple(text_matches),
            param_filters=tuple(param_filters),
        )

    def _param_filter(self, data: Element) -> AddressBookParamFilter:
        """Read a param-filter: is-not-defined, a text-match or nothing."""
        conditions: list[Element] = self._conditions(data, (CARDDAV_IS_NOT_DEFINED, CARDDAV_TEXT_MATCH))
        if len(conditions) > 1:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        return AddressBookParamFilter(
            name=self._name(data),
            is_not_defined=self._is_not_defined(conditions),
            text_match=(
                self._text_match_deserializer.deserialize(conditions[0])
                if conditions and conditions[0].tag == CARDDAV_TEXT_MATCH
                else None
            ),
        )

    @staticmethod
    def _conditions(data: Element, tags: tuple[str, ...]) -> list[Element]:
        """Return the conditions of CardDAV of an element of the filter, each one of the tags allowed there."""
        conditions: list[Element] = [child for child in data if child.tag.startswith(f"{{{NS_CARDDAV}}}")]
        if any(condition.tag not in tags for condition in conditions):
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        return conditions

    @staticmethod
    def _is_not_defined(conditions: list[Element]) -> bool:
        """Return whether the conditions are is-not-defined, which stands alone."""
        if not any(condition.tag == CARDDAV_IS_NOT_DEFINED for condition in conditions):
            return False
        if len(conditions) > 1:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        return True

    @staticmethod
    def _name(data: Element) -> str:
        """Return the name of the property or the parameter a condition filters, in upper case as vCard names are
        read."""
        name: str = (data.get("name") or "").strip()
        if not name:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        return name.upper()

    @staticmethod
    def _test(data: Element) -> DavFilterTest:
        """Return how the conditions of an element combine, anyof by default."""
        try:
            return DavFilterTest(data.get("test", DavFilterTest.ANYOF.value))
        except ValueError as ex:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID) from ex
