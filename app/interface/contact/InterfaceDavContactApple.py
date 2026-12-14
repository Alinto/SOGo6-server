from __future__ import annotations

from typing import TYPE_CHECKING

from app.interface.contact.InterfaceDavContact import InterfaceDavContact
from app.module.contact.serializer.AddressBookContentDeserializerVcardApple import (
    AddressBookContentDeserializerVcardApple,
)
from app.module.contact.serializer.CardContactSerializerVcard3Apple import CardContactSerializerVcard3Apple

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavProps import DavProps
    from app.module.contact.serializer.AddressBookContentDeserializerVcard import AddressBookContentDeserializerVcard
    from app.module.contact.serializer.CardContactSerializerVcard3 import CardContactSerializerVcard3


class InterfaceDavContactApple(InterfaceDavContact):
    """Address books of the user of a request of Contacts of iOS: the directories are left out of its home, as SOGo 5
    left them, the client searching them through the directory gateway of the principal instead of listing them, but
    the one the alias of the login names, an account standing for it. A directory stays reachable by its name. The
    vCards are read and written as Apple Contacts writes them, a date without year and the messaging service of an
    address included."""

    def get_all_addressbooks(self) -> dict[str, DavProps]:
        """Return the address books of the home but the directories, unless the alias of the login names one (see
        InterfaceDavContact.get_all_addressbooks)."""
        directories: set[str] = set(self.get_all_directories()) - {self._addressbook_alias}
        return {name: props for name, props in super().get_all_addressbooks().items() if name not in directories}

    def _contact_vcard3_serializer_class(self) -> type[CardContactSerializerVcard3]:
        """Apple Contacts reads a date without year and the messaging service of an address in its own parameters."""
        return CardContactSerializerVcard3Apple

    def _vcard_deserializer_class(self) -> type[AddressBookContentDeserializerVcard]:
        """Apple Contacts writes a date without year and the messaging service of an address in its own parameters."""
        return AddressBookContentDeserializerVcardApple
