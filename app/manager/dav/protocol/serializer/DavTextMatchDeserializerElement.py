from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import DAV_MAX_TEXT_MATCH
from app.manager.dav.protocol.model.DavTextMatch import DavTextMatch
from app.manager.dav.protocol.model.enums.DavCollation import DavCollation
from app.manager.dav.protocol.model.enums.DavMatchType import DavMatchType
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer


class DavTextMatchDeserializerElement(Deserializer[Element, DavTextMatch]):
    """Read a text-match of a filter of CardDAV (RFC 6352 section 10.5.4): contains, i;unicode-casemap and a condition
    not negated by default; the "default" collation is i;unicode-casemap (section 8.3)."""

    def deserialize(self, data: Element) -> DavTextMatch:
        """
        Read the text, the type of match, the collation and the negation of a text-match.

        :param data: The text-match element
        :type data: Element
        :raises RequestException: ERROR_DAV_COLLATION_NOT_SUPPORTED for a collation other than i;ascii-casemap,
            i;unicode-casemap and i;octet, ERROR_DAV_XML_INVALID for an unknown match type or negation,
            ERROR_DAV_REQUEST_TOO_LARGE for a text longer than DAV_MAX_TEXT_MATCH characters
        :return: The text-match
        :rtype: DavTextMatch
        """
        collation_name: str = data.get("collation", DavCollation.UNICODE_CASEMAP.value)
        if collation_name == "default":
            collation_name = DavCollation.UNICODE_CASEMAP.value
        try:
            collation: DavCollation = DavCollation(collation_name)
        except ValueError as ex:
            raise RequestException(error=err.ERROR_DAV_COLLATION_NOT_SUPPORTED) from ex
        negate: str = data.get("negate-condition", "no")
        try:
            match_type: DavMatchType = DavMatchType(data.get("match-type", DavMatchType.CONTAINS.value))
        except ValueError as ex:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID) from ex
        if negate not in ("yes", "no"):
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        if len(data.text or "") > DAV_MAX_TEXT_MATCH:
            raise RequestException(error=err.ERROR_DAV_REQUEST_TOO_LARGE)
        return DavTextMatch(text=data.text or "", match_type=match_type, collation=collation, negate=negate == "yes")
