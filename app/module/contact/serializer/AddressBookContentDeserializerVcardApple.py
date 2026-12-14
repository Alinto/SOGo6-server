from __future__ import annotations

from app.module.contact.serializer.AddressBookContentDeserializerVcard import AddressBookContentDeserializerVcard
from app.module.contact.serializer.CardContactsDeserializerVcardApple import CardContactsDeserializerVcardApple


class AddressBookContentDeserializerVcardApple(AddressBookContentDeserializerVcard):
    """Parse the cards Apple Contacts, of macOS and iOS, writes into a book's content: its contacts by
    CardContactsDeserializerVcardApple."""

    def __init__(self) -> None:
        super().__init__()
        self._contacts_deserializer = CardContactsDeserializerVcardApple()
