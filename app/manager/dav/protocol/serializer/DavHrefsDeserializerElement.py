from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import DAV_HREF, DAV_MAX_HREFS
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavHrefs import DavHrefs
from app.manager.dav.protocol.serializer.DavHrefDeserializerElement import DavHrefDeserializerElement
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer


class DavHrefsDeserializerElement(Deserializer[Element, DavHrefs]):
    """Read the href elements of a request, as the ones of a multiget report, the counterpart of
    DavHrefsSerializerElement. A path named twice is kept once, at its first href: a response names each resource once
    (RFC 4918 section 14.24)."""

    def __init__(self) -> None:
        self._href_deserializer: DavHrefDeserializerElement = DavHrefDeserializerElement()

    def deserialize(self, data: Element) -> DavHrefs:
        """
        Read the paths of the href children of an element, in their order.

        :param data: The element holding the href elements
        :type data: Element
        :raises RequestException: ERROR_DAV_XML_INVALID for an href that is not a URI, ERROR_DAV_REQUEST_TOO_LARGE for
            more than DAV_MAX_HREFS paths
        :return: The hrefs read, none without href element
        :rtype: DavHrefs
        """
        hrefs: dict[DavHref, None] = dict.fromkeys(
            self._href_deserializer.deserialize(child) for child in data if child.tag == DAV_HREF
        )
        if len(hrefs) > DAV_MAX_HREFS:
            raise RequestException(error=err.ERROR_DAV_REQUEST_TOO_LARGE)
        return DavHrefs(hrefs=tuple(hrefs))
