from __future__ import annotations

from app.module.contact.format.vcard import VcardConst as vc
from app.module.contact.serializer.CardContactDeserializerVcard3Apple import CardContactDeserializerVcard3Apple
from app.module.contact.serializer.CardContactsDeserializerVcard import CardContactsDeserializerVcard


class CardContactsDeserializerVcardApple(CardContactsDeserializerVcard):
    """Parse the cards of Apple Contacts, of macOS and iOS, into a list of CardContact: its vCards 3.0 by
    CardContactDeserializerVcard3Apple."""

    def __init__(self) -> None:
        super().__init__()
        self._by_version[vc.VCARD_VERSION_3] = CardContactDeserializerVcard3Apple()
