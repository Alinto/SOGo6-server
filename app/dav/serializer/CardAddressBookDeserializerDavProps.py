import dataclasses

from app.manager.dav.protocol.DavPropertyException import DavPropertyException
from app.manager.dav.protocol.DavProtocolConst import CARDDAV_ADDRESSBOOK_DESCRIPTION, DAV_DISPLAYNAME
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavText import DavText
from app.module.contact.model.CardAddressBook import CardAddressBook
from app.utils import errors as err
from app.utils.serializer.Deserializer import Deserializer


class CardAddressBookDeserializerDavProps(Deserializer[DavProps, CardAddressBook]):
    """Apply to an address book the properties a PROPPATCH sets and removes, the counterpart of
    CardAddressBookSerializerDavProps: its name and its description (RFC 6352 section 6.2.1). All of them or none (RFC
    4918 section 9.2). The xml:lang of a description is not kept."""

    # Length of a name at most, as the REST API allows it
    _NAME_MAX_CHARS: int = 255

    def deserialize(self, data: DavProps) -> CardAddressBook:
        """Return a new address book with the properties set, its other fields keeping the defaults of the model."""
        return self.deserialize_with_update(CardAddressBook(user_uid="", name=""), data)

    def deserialize_with_update(self, origin: CardAddressBook, update: DavProps | CardAddressBook) -> CardAddressBook:
        """
        Return a copy of the address book with the properties set and removed, or the address book given whole.

        :param origin: The address book, left unchanged
        :type origin: CardAddressBook
        :param update: The properties a PROPPATCH sets and removes, or an address book replacing the origin
        :type update: DavProps | CardAddressBook
        :raises DavPropertyException: naming each property refused: ERROR_DAV_PROPERTY_NOT_WRITABLE for another
            property and for the removal of the name, which is required; ERROR_DAV_PROPERTY_VALUE_INVALID for an empty
            name, one longer than the REST API allows, or a value that is not a text
        :return: The address book updated
        :rtype: CardAddressBook
        """
        if isinstance(update, CardAddressBook):
            return update
        updated: CardAddressBook = dataclasses.replace(origin)
        refused: dict[DavName, err.E] = {}
        for name, value in update.values.items():
            text: str | None = value.value.strip() if isinstance(value, DavText) else None
            if name == DAV_DISPLAYNAME and text and len(text) <= CardAddressBookDeserializerDavProps._NAME_MAX_CHARS:
                updated.name = text
            elif name == CARDDAV_ADDRESSBOOK_DESCRIPTION and text is not None:
                updated.description = text or None
            elif name in (DAV_DISPLAYNAME, CARDDAV_ADDRESSBOOK_DESCRIPTION):
                refused[name] = err.ERROR_DAV_PROPERTY_VALUE_INVALID
            else:
                refused[name] = err.ERROR_DAV_PROPERTY_NOT_WRITABLE
        for name in update.removed:
            if name == CARDDAV_ADDRESSBOOK_DESCRIPTION:
                updated.description = None
            else:
                refused[name] = err.ERROR_DAV_PROPERTY_NOT_WRITABLE
        if refused:
            raise DavPropertyException(refused=refused)
        return updated
