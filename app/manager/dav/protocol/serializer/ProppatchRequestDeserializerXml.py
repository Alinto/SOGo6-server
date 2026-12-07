from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavProtocolConst import DAV_PROP, DAV_PROPERTYUPDATE, DAV_REMOVE, DAV_SET
from app.manager.dav.protocol.DavXmlParser import DavXmlParser
from app.manager.dav.protocol.model.DavPropertyUpdate import DavPropertyUpdate
from app.manager.dav.protocol.model.ProppatchRequest import ProppatchRequest
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer


class ProppatchRequestDeserializerXml(Deserializer[bytes, ProppatchRequest]):
    """Read the body of a PROPPATCH request (RFC 4918 section 9.2).

    A body declaring a document type is refused. Unknown elements are ignored, as WebDAV requires for its
    extensions (RFC 4918 section 17).
    """

    def deserialize(self, data: bytes) -> ProppatchRequest:
        """
        Read the instructions of a PROPPATCH request, in the order of its body.

        :param data: The request body
        :type data: bytes
        :raises RequestException: ERROR_DAV_XML_INVALID when the body is not a propertyupdate element holding at least
            one property to set or remove, each set and remove holding a prop element
        :return: The instructions
        :rtype: ProppatchRequest
        """
        root: Element = DavXmlParser.parse(data)
        if root.tag != DAV_PROPERTYUPDATE:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        updates: list[DavPropertyUpdate] = []
        for instruction in root:
            if instruction.tag not in (DAV_SET, DAV_REMOVE):
                continue
            prop: Element | None = instruction.find(DAV_PROP)
            if prop is None:
                raise RequestException(error=err.ERROR_DAV_XML_INVALID)
            remove: bool = instruction.tag == DAV_REMOVE
            for element in prop:
                updates.append(
                    DavPropertyUpdate(
                        name=element.tag,
                        remove=remove,
                        text="" if remove else element.text or "",
                        elements=() if remove else tuple(child.tag for child in element),
                    )
                )
        if not updates:
            raise RequestException(error=err.ERROR_DAV_XML_INVALID)
        return ProppatchRequest(updates=tuple(updates))
