from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import DAV_NAMESPACE, DAV_PROPERTY
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.ExpandProperty import ExpandProperty
from app.manager.dav.protocol.model.ExpandPropertyRequest import ExpandPropertyRequest
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer


class ExpandPropertyRequestDeserializerElement(Deserializer[Element, ExpandPropertyRequest]):
    """Read the element of a report expand-property (RFC 3253 section 3.8): the properties asked, each one with the
    properties asked of the resources its hrefs name. Unknown elements are ignored (RFC 4918 section 17).
    """

    # Levels of properties read at most: each one resolves the hrefs of the level above
    _MAX_LEVELS: int = 3

    def deserialize(self, data: Element) -> ExpandPropertyRequest:
        """
        Read the properties asked.

        :param data: The expand-property element
        :type data: Element
        :raises RequestException: ERROR_DAV_XML_INVALID for a property without name, or nested more than _MAX_LEVELS
            deep
        :return: The report asked
        :rtype: ExpandPropertyRequest
        """
        return ExpandPropertyRequest(properties=ExpandPropertyRequestDeserializerElement._properties(data, level=1))

    @staticmethod
    def _properties(parent: Element, level: int) -> tuple[ExpandProperty, ...]:
        """Return the properties asked in an element, each one with the ones it holds. A property asked again in the
        same element is read once, from its first occurrence: a body repeating a property does not repeat the
        resources read for its hrefs."""
        children: list[Element] = parent.findall(DAV_PROPERTY)
        if children and level > ExpandPropertyRequestDeserializerElement._MAX_LEVELS:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        properties: dict[DavName, ExpandProperty] = {}
        for child in children:
            name: str | None = child.get("name")
            if not name:
                raise RequestException(error=err.ERROR_DAV_XML_INVALID)
            property_name: DavName = DavName(namespace=child.get("namespace", DAV_NAMESPACE), name=name)
            if property_name not in properties:
                properties[property_name] = ExpandProperty(
                    name=property_name,
                    properties=ExpandPropertyRequestDeserializerElement._properties(child, level=level + 1),
                )
        return tuple(properties.values())
