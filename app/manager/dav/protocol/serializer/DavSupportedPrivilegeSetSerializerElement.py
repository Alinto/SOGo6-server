from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.model.DavSupportedPrivilegeSet import DavSupportedPrivilegeSet
from app.manager.dav.protocol.serializer.DavSupportedPrivilegeSerializerElement import (
    DavSupportedPrivilegeSerializerElement,
)
from app.utils.serializer.Serializer import Serializer


class DavSupportedPrivilegeSetSerializerElement(Serializer[DavSupportedPrivilegeSet, list[Element]]):
    """Write the privileges defined on a resource as the elements of its supported-privilege-set property (RFC 3744
    section 5.3), each one by DavSupportedPrivilegeSerializerElement."""

    def __init__(self) -> None:
        self._privilege_serializer: DavSupportedPrivilegeSerializerElement = DavSupportedPrivilegeSerializerElement()

    def serialize(self, data: DavSupportedPrivilegeSet) -> list[Element]:
        """Return one supported-privilege element per top privilege."""
        return [self._privilege_serializer.serialize(privilege) for privilege in data.privileges]
