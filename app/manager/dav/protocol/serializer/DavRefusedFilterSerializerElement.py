from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.model.DavRefusedFilter import DavRefusedFilter
from app.utils.serializer.Serializer import Serializer


class DavRefusedFilterSerializerElement(Serializer[DavRefusedFilter, Element]):
    """Write the filter a report refuses in the condition of its error (RFC 4791 section 7.8): the empty filter
    element, named by its name attribute."""

    def serialize(self, data: DavRefusedFilter) -> Element:
        """Return the filter element, as comp-filter or prop-filter, with its name."""
        return Element(data.element.clark, attrib={"name": data.name})
