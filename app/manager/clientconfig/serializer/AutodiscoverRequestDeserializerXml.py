from __future__ import annotations

from typing import TYPE_CHECKING

from app.manager.clientconfig.model.AutodiscoverRequest import AutodiscoverRequest
from app.utils.serializer.Deserializer import Deserializer
from app.utils.xml.SafeXml import SafeXml

if TYPE_CHECKING:
    from xml.etree.ElementTree import Element


class AutodiscoverRequestDeserializerXml(Deserializer[bytes, AutodiscoverRequest]):
    """Parse the body of an Autodiscover POX request: the address the client asks the servers of, and the schema of
    the answer it accepts, whatever their namespace. A document type declaration is refused (see SafeXml)."""

    def deserialize(self, data: bytes) -> AutodiscoverRequest:
        """Return the request.

        :raises ValueError: for a body that is not well-formed XML, that declares a document type, or without address
        """
        root: Element = SafeXml.parse(data)
        address: str = self._text(root, "EMailAddress")
        if not address:
            raise ValueError("no address in the Autodiscover request")
        return AutodiscoverRequest(address=address, response_schema=self._text(root, "AcceptableResponseSchema"))

    @staticmethod
    def _text(root: Element, name: str) -> str:
        """Return the text of the first element of a local name, empty without one."""
        for element in root.iter():
            if element.tag.rsplit("}", 1)[-1] == name:
                return (element.text or "").strip()
        return ""
