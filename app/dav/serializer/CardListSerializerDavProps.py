from typing import Any

from app.dav.DavConst import DAV_VCARD_CONTENT_TYPE
from app.dav.DavTag import DavTag
from app.manager.dav.protocol.DavProtocolConst import DAV_GETCONTENTTYPE, DAV_GETETAG
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavText import DavText
from app.module.contact.model.CardList import CardList
from app.module.contact.serializer.CardListSerializerDict import CardListSerializerDict
from app.utils.serializer.Serializer import Serializer


class CardListSerializerDavProps(Serializer[CardList, DavProps]):
    """Convert a distribution list into the properties of its address object, a vCard group, that do not need its
    vCard, by name."""

    def __init__(self) -> None:
        self._list_serializer: CardListSerializerDict = CardListSerializerDict()

    def serialize(self, data: CardList) -> DavProps:
        """Return the type of the content and the entity tag of the object, computed from the list as stored, its
        members included: the vCard of a group changes with them (see DavTag.resource_tag)."""
        row: dict[str, Any] = self._list_serializer.serialize(data)
        return DavProps(
            values={
                DAV_GETCONTENTTYPE: DavText(value=DAV_VCARD_CONTENT_TYPE),
                DAV_GETETAG: DavText(value=DavTag.resource_tag([row])),
            }
        )
