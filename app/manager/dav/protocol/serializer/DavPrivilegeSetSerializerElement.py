from __future__ import annotations

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.manager.dav.protocol.serializer.DavPrivilegeSerializerElement import DavPrivilegeSerializerElement
from app.utils.serializer.Serializer import Serializer


class DavPrivilegeSetSerializerElement(Serializer[DavPrivilegeSet, list[Element]]):
    """Write the privileges of current-user-privilege-set (RFC 3744 section 5.4), each one by
    DavPrivilegeSerializerElement."""

    def __init__(self) -> None:
        self._privilege_serializer: DavPrivilegeSerializerElement = DavPrivilegeSerializerElement()

    def serialize(self, data: DavPrivilegeSet) -> list[Element]:
        """Return one privilege element per privilege."""
        return [self._privilege_serializer.serialize(privilege) for privilege in data.privileges]
