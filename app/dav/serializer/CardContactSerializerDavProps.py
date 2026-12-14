from typing import Any

from app.dav.DavConst import DAV_VCARD_CONTENT_TYPE
from app.dav.DavTag import DavTag
from app.manager.dav.protocol.DavProtocolConst import DAV_GETCONTENTTYPE, DAV_GETETAG
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavText import DavText
from app.module.contact.model.CardContact import CardContact
from app.module.contact.serializer.CardContactSerializerDict import CardContactSerializerDict
from app.utils.serializer.Serializer import Serializer


class CardContactSerializerDavProps(Serializer[CardContact, DavProps]):
    """Convert a contact into the properties of its address object that do not need its vCard, by name."""

    def __init__(self) -> None:
        self._contact_serializer: CardContactSerializerDict = CardContactSerializerDict()

    def serialize(self, data: CardContact) -> DavProps:
        """Return the type of the content and the entity tag of the object, computed from the contact as stored (see
        DavTag.resource_tag), its photos by their reference in the store, which changes with their content."""
        row: dict[str, Any] = self._contact_serializer.serialize(data)
        return DavProps(
            values={
                DAV_GETCONTENTTYPE: DavText(value=DAV_VCARD_CONTENT_TYPE),
                DAV_GETETAG: DavText(value=DavTag.resource_tag([row])),
            }
        )
