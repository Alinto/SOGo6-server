from __future__ import annotations

from urllib.parse import unquote, urlsplit
from xml.etree.ElementTree import Element

from app.manager.dav.protocol.model.DavHref import DavHref
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer


class DavHrefDeserializerElement(Deserializer[Element, DavHref]):
    """Read an href element of a request (RFC 4918 section 14.7), the counterpart of DavHrefSerializerElement."""

    def deserialize(self, data: Element) -> DavHref:
        """
        Read the path of an href, an absolute path or an absolute URI (RFC 4918 section 8.3), percent-decoded.

        :param data: The href element
        :type data: Element
        :raises RequestException: ERROR_DAV_XML_INVALID for an href that is not a URI, as an IPv6 host not closed
        :return: The href read
        :rtype: DavHref
        """
        try:
            return DavHref(path=unquote(urlsplit((data.text or "").strip()).path))
        except ValueError as ex:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID) from ex
