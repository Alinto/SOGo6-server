from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from app.config.settings.DomainSettings import CalendarContactSettings, CalendarContactSettingsObj
from app.factory.share.shareContact import RIGHT_VIEW
from app.interface.share.AnyoneChecker import AnyoneChecker
from app.manager.cache.CacheLock import CacheLock
from app.manager.dav.DavLayout import DavLayout
from app.manager.dav.protocol.DavPropertyException import DavPropertyException
from app.manager.dav.protocol.DavProtocolConst import DAV_CURRENT_USER_PRIVILEGE_SET, DAV_DISPLAYNAME
from app.manager.dav.protocol.model.DavProps import DavProps
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.module.contact.ContactConst import (
    CONTACT_LOCK_PREFIX,
    CONTACT_OBJECT_EXTENSION,
    DIRECTORY_LISTING_LIMIT,
    DIRECTORY_REVISION_SECONDS,
)
from app.module.contact.ModuleContact import ModuleContact
from app.module.contact.format.vcard.VcardConst import VCARD_VERSION_3, VCARD_VERSION_4
from app.module.contact.model.CardAddressBook import CardAddressBook
from app.module.contact.model.CardContact import CardContact
from app.module.contact.model.CardList import CardList
from app.module.contact.model.enums.CardSourceType import CardSourceType
from app.module.contact.serializer.AddressBookContentDeserializerVcard import AddressBookContentDeserializerVcard
from app.module.contact.serializer.CardContactDeserializerDict import CardContactDeserializerDict
from app.module.contact.serializer.CardContactSerializerVcard import CardContactSerializerVcard
from app.module.contact.serializer.CardContactSerializerVcard3 import CardContactSerializerVcard3
from app.module.contact.serializer.CardContactSerializerVcard4 import CardContactSerializerVcard4
from app.module.contact.serializer.CardListSerializerVcard import CardListSerializerVcard
from app.module.contact.serializer.CardListSerializerVcard3 import CardListSerializerVcard3
from app.module.contact.serializer.CardListSerializerVcard4 import CardListSerializerVcard4
from app.module.user.ModuleUserProfile import ModuleUserProfile
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.exceptions import BugException, RequestException
from app.utils.logger.logger import logger_dav

if TYPE_CHECKING:
    from collections.abc import Iterable

    from app.auth.User import User
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.manager.cache.ClientRedis import ClientRedis
    from app.manager.dav.protocol.model.DavName import DavName
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue
    from app.module.contact.model.AddressBookContent import AddressBookContent
    from app.utils.serializer.Deserializer import Deserializer
    from app.utils.serializer.Serializer import Serializer


class InterfaceDavContact:  # pylint: disable=too-many-instance-attributes
    """Address books of the user of a DAV request and their contacts, as the properties of their resources.

    A contact here is an address object (RFC 6352 section 5.1): a contact, or a distribution list served as a vCard
    group. Its name in the path is the name the contacts module keeps (CardContact.object_name, CardList.object_name):
    the one its client gave it when creating it, or its UID followed by ".vcf". The directories of the domain, the user
    sources shown as address books (US_IS_ADDRESSBOOK), are served as address books read only, named by their
    identifier as SOGo 5 named them, their contacts read by ModuleUserSource as the REST API reads them. The interface
    lives for one request: what it reads is kept until the end of the request.
    """

    def __init__(
        self,
        process_setting: ProcessSetting,
        user: User,
        user_domain_settings: dict,
        cache: ClientRedis,
        addressbook_serializer: Serializer[CardAddressBook, DavProps],
        addressbook_deserializer: Deserializer[DavProps, CardAddressBook],
        contact_serializer: Serializer[CardContact, DavProps],
        list_serializer: Serializer[CardList, DavProps],
        default_addressbook_name: str,
        addressbook_alias: str | None = None,
    ) -> None:
        """The choices of the DAV server are given by DavResourceResolver, so that the interface does not depend on
        it. ``user_domain_settings`` are the settings of the user and its domain, as for the REST API.
        ``addressbook_serializer`` converts an address book into the properties of its collection
        (CardAddressBookSerializerDavProps), ``addressbook_deserializer`` applies to it the properties a PROPPATCH sets
        and removes (CardAddressBookDeserializerDavProps), ``contact_serializer`` and ``list_serializer`` a contact and
        a list into the properties of their resources (CardContactSerializerDavProps, CardListSerializerDavProps),
        ``default_addressbook_name`` is the name of the default address book in the paths. ``addressbook_alias`` is
        the alias of the login of the request, "<login>!<alias>": the home lists only the address book of that name,
        for the clients reading a single address book per account (Contacts of macOS). The client of a vendor that
        departs from the RFCs is served by its subclass, which DavResourceResolver builds (see
        InterfaceDavContactApple, InterfaceDavContactMacos).
        """
        self.user: User = user
        self.module: ModuleContact = ModuleContact(process_setting, cache=cache)
        self._cache: ClientRedis = cache
        self._serves: bool = CalendarContactSettingsObj(
            user_domain_settings[CalendarContactSettings.subparent]
        ).SOGO_D_CARDAV_ENABLED
        self._addressbook_serializer: Serializer[CardAddressBook, DavProps] = addressbook_serializer
        self._addressbook_deserializer: Deserializer[DavProps, CardAddressBook] = addressbook_deserializer
        self._user_module: ModuleUserProfile = ModuleUserProfile(process_setting, user_domain_settings)
        self._user_sources: ModuleUserSource = ModuleUserSource.init_from_domain_settings(user_domain_settings)
        # "anyone" shares apply to the user of the request when they can see the owner (checked per owner, cached)
        self.module.set_anyone_scope(
            AnyoneChecker(process_setting, user_domain_settings, user, self._user_sources, "contact", cache).scope()
        )
        self._directory_deserializer: CardContactDeserializerDict = CardContactDeserializerDict()
        self._contact_serializer: Serializer[CardContact, DavProps] = contact_serializer
        self._list_serializer: Serializer[CardList, DavProps] = list_serializer
        self._default_addressbook_name: str = default_addressbook_name
        self._addressbook_alias: str | None = addressbook_alias
        self._contact_vcard_serializers: dict[str, CardContactSerializerVcard] = {
            VCARD_VERSION_3: self._contact_vcard3_serializer_class()(),
            VCARD_VERSION_4: CardContactSerializerVcard4(),
        }
        self._list_vcard_serializers: dict[str, CardListSerializerVcard] = {
            VCARD_VERSION_3: CardListSerializerVcard3(),
            VCARD_VERSION_4: CardListSerializerVcard4(),
        }
        self._vcard_deserializer: AddressBookContentDeserializerVcard = self._vcard_deserializer_class()()
        # The address books of the home (see get_all_addressbooks), then the ones shared with the user it does not
        # list, each read once and only when needed, with the rights of the user
        self._listed_addressbooks: list[CardAddressBook] | None = None
        self._directories: list[CardAddressBook] | None = None
        self._unlisted_addressbooks: list[CardAddressBook] | None = None
        # Contact or list found, by name of its address book and its name in the path
        self._contacts_by_name: dict[tuple[str, str], CardContact | CardList] = {}
        # All the contacts of an address book, by its name, read once for the members of its lists
        self._addressbook_contacts: dict[str, list[CardContact]] = {}
        # Photos of a contact found, by name of its address book and its name in the path, read only for its vCard
        self._photos: dict[tuple[str, str], list[str]] = {}

    def serves(self) -> bool:
        """Return whether the domain of the user serves CardDAV (SOGO_D_CARDAV_ENABLED): otherwise its home of address
        books is not found, nor announced by its principal. The login to the DAV server still needs CalDAV served
        (SOGO_D_CALDAV_ENABLED, read by DavAuthenticator)."""
        return self._serves

    def get_all_addressbooks(self) -> dict[str, DavProps]:
        """Return the properties of the address books of the home, by name in the path: the ones the user owns, then
        the ones shared with the user and subscribed to, under the name the user gave them (see
        ModuleContact.get_all_addressbooks and _addressbook_name). With the alias of a login, the address book of that
        name alone."""
        return {
            self._addressbook_name(book): self._addressbook_serializer.serialize(book)
            for book in self._listed() + self._listed_directories()
            if self._addressbook_alias is None or self._addressbook_name(book) == self._addressbook_alias
        }

    def get_addressbook_home(self) -> DavProps:
        """Return the properties of the home of the address books that depend on the user: the privileges of the
        address book the account stands for, its default one or the one of the alias of its login, none without it.
        Contacts of macOS reads them on the home when the account is added, and creates contacts in the account only
        when they allow it."""
        try:
            book: CardAddressBook = self._require_addressbook(self._addressbook_alias or self._default_addressbook_name)
        except RequestException as ex:
            if ex.error != err.ERROR_DAV_RESOURCE_NOT_FOUND:
                raise
            return DavProps(values={})
        privileges: DavPropValue | None = self._addressbook_serializer.serialize(book).values.get(
            DAV_CURRENT_USER_PRIVILEGE_SET
        )
        return DavProps(values={} if privileges is None else {DAV_CURRENT_USER_PRIVILEGE_SET: privileges})

    def get_all_directories(self) -> list[str]:
        """Return the names in the path of the directories of the domain, which the principal names as its directory
        gateway."""
        return [self._addressbook_name(book) for book in self._listed_directories()]

    def get_addressbook(self, name: str) -> DavProps:
        """Return the properties of an address book from its name in the path (see _require_addressbook)."""
        return self._addressbook_serializer.serialize(self._require_addressbook(name))

    def update_addressbook(self, addressbook_name: str, props: DavProps) -> None:
        """Write the properties of an address book, the ones a PROPPATCH sets and removes: all of them, or none when one
        is refused (see ``addressbook_deserializer``). On an address book shared with the user and subscribed to, only
        its name changes, the name the user gives it for itself, kept with its subscription as by the REST API
        (InterfaceApiContactAddressBook.update_addressbook): another property is its owner's, refused.

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown address book, ERROR_CONTACT_ACCESS_DENIED
            for a shared address book not subscribed to, or the error of the writing
        :raises DavPropertyException: naming each property refused, before anything is written
        """
        book: CardAddressBook = self._writable_addressbook(addressbook_name)
        updated: CardAddressBook = self._addressbook_deserializer.deserialize_with_update(book, props)
        if book.user_uid == self.user.uid:
            self.module.update_addressbook(
                user=self.user,
                key=book.require_key,
                updates={"name": updated.name, "description": updated.description},
            )
            return
        if book.subscribed is False:
            raise RequestException(error=err.ERROR_CONTACT_ACCESS_DENIED)
        refused: dict[DavName, err.E] = {
            name: err.ERROR_DAV_PROPERTY_NOT_WRITABLE
            for name in [*props.values, *props.removed]
            if name != DAV_DISPLAYNAME
        }
        if refused:
            raise DavPropertyException(refused=refused)
        if updated.name != book.name:
            self._user_module.update_folder_personal_settings(
                uid=self.user.uid,
                resource="ADDRESSBOOKS",
                folder_id=book.require_key,
                settings={"name": updated.name},
                owner_key="SUBS",
            )

    def create_addressbook(self, name: str, props: DavProps) -> None:
        """Create an address book of the user under a name, kept as its key, with the properties an extended MKCOL
        sets, all of them or none (see ``addressbook_deserializer``): named as its key without them, added to the
        folders of the user, as by the REST API (InterfaceApiContactAddressBook.create_addressbook). An account signed
        in with an alias stands for that address book alone: none is created through it.

        :raises RequestException: ERROR_CONTACT_ACCESS_DENIED for an account signed in with an alias,
            ERROR_CONTACT_ADDRESSBOOK_DUPLICATE for a key another address book has, or the error of the creation
        :raises DavPropertyException: naming each property refused, before anything is created
        """
        if self._addressbook_alias is not None:
            raise RequestException(error=err.ERROR_CONTACT_ACCESS_DENIED)
        book: CardAddressBook = self._addressbook_deserializer.deserialize_with_update(
            CardAddressBook(user_uid=self.user.uid, name=name, key=name, source_type=CardSourceType.LOCAL), props
        )
        created: CardAddressBook = self.module.create_addressbook(user=self.user, book=book)
        self._user_module.add_folder_key(uid=self.user.uid, folder_type="ADDRESSBOOKS", key=created.require_key)

    def delete_addressbook(self, addressbook_name: str) -> None:
        """Delete an address book of the user and its contacts and lists, the users it was shared with unsubscribed
        from it, as by the REST API (InterfaceApiContactAddressBook.delete_addressbook). A directory is read only; the
        contacts module refuses the default address book and an address book shared with the user.

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown address book, ERROR_CONTACT_ACCESS_DENIED
            for a directory or an address book shared with the user, ERROR_CONTACT_DEFAULT_NOT_DELETABLE for the
            default address book
        """
        key: str = self._writable_addressbook(addressbook_name).require_key
        shared_uids: list[str] = self.module.delete_addressbook(user=self.user, key=key)
        self._remove_folder_subs_keys(uids=shared_uids, key=key)

    def get_all_contacts(
        self, addressbook_name: str, object_names: list[str] | None = None, search: str | None = None
    ) -> dict[str, DavProps]:
        """
        Return the properties of the contacts and the lists of an address book, by name in the path. The photos of a
        contact are read by their reference in the store only, which changes with their content: its entity tag
        follows them without loading them (see get_contact_vcard).

        :param addressbook_name: The name of the address book in the path
        :type addressbook_name: str
        :param object_names: The names of the contacts asked, or None for all the contacts of the address book. An
            unknown name is left out
        :type object_names: list[str] | None
        :param search: A text every contact asked holds, read by a directory to select them in its source; an address
            book reads all its contacts
        :type search: str | None
        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown address book
        :return: The properties of the contacts, by name
        :rtype: dict[str, DavProps]
        """
        book: CardAddressBook = self._require_addressbook(addressbook_name)
        names: list[str] | None = None if object_names is None else sorted(set(object_names))
        contacts: list[CardContact]
        lists: list[CardList] = []
        if self._is_directory(book):
            contacts = self._directory_contacts(book=book, object_names=names, search=search)
        else:
            contacts = self.module.get_contacts(
                user=self.user,
                addressbook_key=book.require_key,
                resolve_ab=False,
                object_names=names,
                resolve_images=False,
                keep_photo_references=True,
            )[0]
            lists = self.module.get_all_lists(user=self.user, addressbook_key=book.require_key, object_names=names)[0]
            if names is None:
                self._addressbook_contacts[addressbook_name] = contacts
        found: dict[str, DavProps] = {}
        for contact in contacts:
            self._contacts_by_name[(addressbook_name, contact.require_object_name)] = contact
            found[contact.require_object_name] = self._contact_serializer.serialize(contact)
        for card_list in lists:
            self._contacts_by_name[(addressbook_name, card_list.require_object_name)] = card_list
            found[card_list.require_object_name] = self._list_serializer.serialize(card_list)
        return found

    def get_contact(self, addressbook_name: str, object_name: str) -> DavProps | None:
        """Return the properties of a contact of an address book, from the names of the address book and of the
        contact in the path, or None for an unknown contact (see get_all_contacts)."""
        return self.get_all_contacts(addressbook_name=addressbook_name, object_names=[object_name]).get(object_name)

    def get_contact_vcard(self, addressbook_name: str, object_name: str, version: str) -> str:
        """Return a contact found by get_all_contacts or get_contact in the request as a vCard of a version, 3.0 or
        4.0: a list as a group whose members are the contacts of its address book it holds, the contacts of the
        address book read once in the request; a contact with its photos (see _contact_with_photos)."""
        if version not in self._contact_vcard_serializers:
            raise BugException(f"Contact {object_name} of {addressbook_name} asked in vCard {version}")
        found: CardContact | CardList = self._found_contact(addressbook_name=addressbook_name, object_name=object_name)
        if isinstance(found, CardList):
            contacts: dict[str, CardContact] = {
                contact.require_key: contact for contact in self._all_contacts_of(addressbook_name)
            }
            members: list[CardContact] = [contacts[key] for key in found.members if key in contacts]
            return self._list_vcard_serializers[version].serialize(replace(found, member_contacts=members))
        return self._contact_vcard_serializers[version].serialize(
            self._contact_with_photos(addressbook_name=addressbook_name, contact=found)
        )

    def create_contact(self, addressbook_name: str, object_name: str, body: str) -> None:
        """
        Create a contact, or a list from a vCard group, in an address book from the vCard its client writes under a new
        name (RFC 6352 section 6.3.2), as the REST API creates them (ModuleContact.create_contact and create_list).

        :param addressbook_name: The name of the address book in the path
        :type addressbook_name: str
        :param object_name: The name the client gives the contact, kept to serve it under
        :type object_name: str
        :param body: The vCard received
        :type body: str
        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown address book,
            ERROR_DAV_ADDRESS_DATA_INVALID for a body that is not one vCard, or the errors of the creation,
            ERROR_CONTACT_DUPLICATE and ERROR_CONTACT_LIST_DUPLICATE for a UID the address book holds included
        """
        book: CardAddressBook = self._writable_addressbook(addressbook_name)
        written: CardContact | CardList = self._read_vcard(addressbook_name=addressbook_name, body=body)
        written.object_name = object_name
        self._write(book=book, written=written)

    def lock_contact(self, addressbook_name: str, object_name: str) -> CacheLock:
        """Return the lock of a contact or a list found in the request, by its key (see CONTACT_LOCK_PREFIX), held
        while a client reads it again, checks its entity tag and writes it."""
        found: CardContact | CardList = self._found_contact(addressbook_name=addressbook_name, object_name=object_name)
        return CacheLock(self._cache, CONTACT_LOCK_PREFIX + found.require_key)

    def update_contact(self, addressbook_name: str, object_name: str, body: str) -> None:
        """
        Replace a contact or a list found by get_contact in the request by the vCard its client writes, its name and
        its UID kept (ModuleContact.update_contact and update_list).

        :raises RequestException: ERROR_DAV_ADDRESS_DATA_INVALID for a body that is not one vCard, or that turns a
            contact into a list or a list into a contact, ERROR_CONTACT_DUPLICATE and ERROR_CONTACT_LIST_DUPLICATE for
            another UID (RFC 6352 section 6.3.2.1, as a calendar object), or the errors of the writing
        """
        book: CardAddressBook = self._writable_addressbook(addressbook_name)
        stored: CardContact | CardList = self._found_contact(addressbook_name=addressbook_name, object_name=object_name)
        written: CardContact | CardList = self._read_vcard(addressbook_name=addressbook_name, body=body)
        if isinstance(written, CardList) != isinstance(stored, CardList):
            raise RequestException(error=err.ERROR_DAV_ADDRESS_DATA_INVALID)
        if written.uid is not None and written.uid != stored.uid:
            raise RequestException(
                error=err.ERROR_CONTACT_LIST_DUPLICATE if isinstance(written, CardList) else err.ERROR_CONTACT_DUPLICATE
            )
        self._write(book=book, written=written, stored_key=stored.require_key)

    def delete_contact(self, addressbook_name: str, object_name: str) -> None:
        """Delete a contact or a list found by get_contact in the request (ModuleContact.delete_contact and
        delete_list)."""
        book: CardAddressBook = self._writable_addressbook(addressbook_name)
        stored: CardContact | CardList = self._found_contact(addressbook_name=addressbook_name, object_name=object_name)
        if isinstance(stored, CardList):
            self.module.delete_list(user=self.user, addressbook_key=book.require_key, key=stored.require_key)
        else:
            self.module.delete_contact(user=self.user, addressbook_key=book.require_key, key=stored.require_key)

    def _contact_vcard3_serializer_class(self) -> type[CardContactSerializerVcard3]:
        """Return the class that writes the contacts in vCard 3.0, the one of RFC 2426. The subclass of a vendor whose
        client reads them otherwise overrides this."""
        return CardContactSerializerVcard3

    def _vcard_deserializer_class(self) -> type[AddressBookContentDeserializerVcard]:
        """Return the class that reads the vCards the client writes, the one of the RFCs. The subclass of a vendor whose
        client writes them otherwise overrides this."""
        return AddressBookContentDeserializerVcard

    def _write(self, book: CardAddressBook, written: CardContact | CardList, stored_key: str | None = None) -> None:
        """Create a contact or a list in an address book, or replace the one of ``stored_key``, as the REST API writes
        them. A photo larger than a file of the server is refused as the address object.

        :raises RequestException: ERROR_DAV_ADDRESS_OBJECT_TOO_LARGE for a photo too large, or the errors of the
            writing
        """
        try:
            if stored_key is None:
                if isinstance(written, CardList):
                    self.module.create_list(user=self.user, addressbook_key=book.require_key, card_list=written)
                else:
                    self.module.create_contact(user=self.user, addressbook_key=book.require_key, contact=written)
            elif isinstance(written, CardList):
                self.module.update_list(
                    user=self.user, addressbook_key=book.require_key, key=stored_key, list_update=written
                )
            else:
                self.module.update_contact(
                    user=self.user, addressbook_key=book.require_key, key=stored_key, contact_update=written
                )
        except RequestException as ex:
            if ex.error != err.ERROR_FILE_TOO_LARGE:
                raise
            raise RequestException(error=err.ERROR_DAV_ADDRESS_OBJECT_TOO_LARGE) from ex

    def _read_vcard(self, addressbook_name: str, body: str) -> CardContact | CardList:
        """Return the contact, or the list of a vCard group, of a body holding one vCard (RFC 6352 section 5.1). The
        members of a group are the contacts of the address book its MEMBER name by UID: another member, as a mailto:
        address or a contact of another address book, cannot be kept (see CardList).

        :raises RequestException: ERROR_DAV_ADDRESS_DATA_INVALID for a body holding no vCard or several ones
        """
        content: AddressBookContent = self._vcard_deserializer.deserialize(body)
        if len(content.contacts) + len(content.lists) != 1:
            raise RequestException(error=err.ERROR_DAV_ADDRESS_DATA_INVALID)
        if content.contacts:
            return content.contacts[0]
        card_list: CardList = content.lists[0]
        keys: dict[str | None, str] = {
            contact.uid: contact.require_key for contact in self._all_contacts_of(addressbook_name)
        }
        card_list.members = [keys[uid] for uid in card_list.members if uid in keys]
        return card_list

    def _directory_contacts(
        self, book: CardAddressBook, object_names: list[str] | None, search: str | None
    ) -> list[CardContact]:
        """Return the contacts of a directory: the ones holding the text searched, else the whole directory, as many as
        DIRECTORY_LISTING_LIMIT, when its source lists its entries without a search (US_AUTO_SEARCH, the counterpart of
        listRequiresDot of SOGo 5). The ones named are read by that listing when there are several, and one by one by
        their UID otherwise or when the listing does not hold them, as many as DIRECTORY_LISTING_LIMIT. Each one is
        named after its UID."""
        listed_whole: bool = self._user_sources.all_user_sources[book.require_key].US_AUTO_SEARCH
        found: dict[str, CardContact] = {}
        listing: bool = (
            search is not None or listed_whole if object_names is None else listed_whole and len(object_names) > 1
        )
        if listing:
            entries: list[dict] = self._user_sources.search_for_one_us(
                us_uid=book.require_key,
                search=(search or "") if object_names is None else "",
                user=self.user,
                limit=DIRECTORY_LISTING_LIMIT,
            )[1]
            found = {contact.require_object_name: contact for contact in map(self._directory_contact, entries)}
        if object_names is None:
            return list(found.values())
        for name in [name for name in object_names if name not in found][:DIRECTORY_LISTING_LIMIT]:
            entry: dict = self._user_sources.search_for_one_user_in_one_us(
                user=self.user, us_uid=book.require_key, user_uid=name.removesuffix(CONTACT_OBJECT_EXTENSION)
            )
            if entry:
                found[name] = self._directory_contact(entry)
        return [found[name] for name in object_names if name in found]

    def _contact_with_photos(self, addressbook_name: str, contact: CardContact) -> CardContact:
        """Return a contact found in the request with its photos, which get_all_contacts reads by their reference: read
        at the first vCard of its address book served, with the ones of every contact found there, in one read. A
        contact without photo, or of a directory, is served as found."""
        if not contact.photos or self._is_directory(self._require_addressbook(addressbook_name)):
            return contact
        name: tuple[str, str] = (addressbook_name, contact.require_object_name)
        if name not in self._photos:
            names: list[str] = sorted(
                object_name
                for (book_name, object_name), found in self._contacts_by_name.items()
                if book_name == addressbook_name
                and isinstance(found, CardContact)
                and found.photos
                and (book_name, object_name) not in self._photos
            )
            read: list[CardContact] = self.module.get_contacts(
                user=self.user,
                addressbook_key=self._require_addressbook(addressbook_name).require_key,
                resolve_ab=False,
                object_names=names,
            )[0]
            for photographed in read:
                self._photos[(addressbook_name, photographed.require_object_name)] = photographed.photos
        # A contact deleted since it was found keeps no photo: its references are never served
        return replace(contact, photos=self._photos.get(name, []))

    def _directory_contact(self, entry: dict) -> CardContact:
        """Return the contact of an entry of a directory, named after its UID."""
        contact: CardContact = self._directory_deserializer.deserialize(entry)
        contact.apply_defaults()
        contact.object_name = contact.require_uid + CONTACT_OBJECT_EXTENSION
        return contact

    def _all_contacts_of(self, addressbook_name: str) -> list[CardContact]:
        """Return all the contacts of an address book of the request, read once, without their photos when the listing
        of the address book has not read them."""
        if addressbook_name not in self._addressbook_contacts:
            book: CardAddressBook = self._require_addressbook(addressbook_name)
            self._addressbook_contacts[addressbook_name] = self.module.get_contacts(
                user=self.user, addressbook_key=book.require_key, resolve_ab=False, resolve_images=False
            )[0]
        return self._addressbook_contacts[addressbook_name]

    def _writable_addressbook(self, name: str) -> CardAddressBook:
        """Return an address book named in a path whose objects or properties are written: a directory is read only.

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown address book, ERROR_CONTACT_ACCESS_DENIED
            for a directory
        """
        book: CardAddressBook = self._require_addressbook(name)
        if self._is_directory(book):
            raise RequestException(error=err.ERROR_CONTACT_ACCESS_DENIED)
        return book

    def _remove_folder_subs_keys(self, uids: Iterable[str], key: str) -> None:
        """Unsubscribe the given users from an address book they lost access to (folders.ADDRESSBOOKS.SUBS).

        Best-effort: the share is already gone, and a subscription without its share grants nothing.
        The "anyone" pseudo-user has no folders, and a user who never logged in has no profile yet.
        """
        for uid in uids:
            if uid == cs.ANYONE_TO_USER:
                continue
            try:
                self._user_module.remove_folder_key(uid=uid, folder_type="ADDRESSBOOKS", key=key, owner_key="SUBS")
            except RequestException as ex:
                logger_dav.warning("Could not unsubscribe user %s from address book %s: %s", uid, key, ex)

    def _is_directory(self, book: CardAddressBook) -> bool:
        """Return whether an address book is a directory of the domain (see _listed_directories)."""
        return book in self._listed_directories()

    def _found_contact(self, addressbook_name: str, object_name: str) -> CardContact | CardList:
        """Return a contact or a list found by get_all_contacts or get_contact in the request.

        :raises BugException: for a contact the request has not found: its path is resolved before it is written
        """
        found: CardContact | CardList | None = self._contacts_by_name.get((addressbook_name, object_name))
        if found is None:
            raise BugException(f"Contact {object_name} of {addressbook_name} written before being found")
        return found

    def _require_addressbook(self, name: str) -> CardAddressBook:
        """Return the address book named in a path: one of the home by its name, or one the user owns by its key,
        else one shared with the user by its name, not subscribed to and found while the user sees it
        (ModuleContact.get_shared_addressbooks): the rights give the access, the subscription only the listing. The
        name is case-sensitive. The address books shared with the user and not listed are read only for a name the
        home does not have.

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown address book
        """
        for book in self._listed() + self._listed_directories():
            if name == self._addressbook_name(book) or (book.user_uid == self.user.uid and name == book.key):
                return book
        if self._unlisted_addressbooks is None:
            self._unlisted_addressbooks = [
                book for book in self.module.get_shared_addressbooks(self.user) if not book.subscribed
            ]
        for book in self._unlisted_addressbooks:
            if name == self._addressbook_name(book):
                return book
        raise RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND)

    def _listed(self) -> list[CardAddressBook]:
        """Return the address books of the home, read once, each with the rights of the user."""
        if self._listed_addressbooks is None:
            self._listed_addressbooks = [
                replace(book, rights=self.module.get_rights_on(self.user, book))
                for book in self.module.get_all_addressbooks(self.user)
            ]
        return self._listed_addressbooks

    def _listed_directories(self) -> list[CardAddressBook]:
        """Return the directories of the domain as address books, read once: read only, their revision changing every
        DIRECTORY_REVISION_SECONDS, a directory keeping none."""
        if self._directories is None:
            ctag: int = int(datetime.now(timezone.utc).timestamp()) // DIRECTORY_REVISION_SECONDS
            self._directories = [
                CardAddressBook(
                    user_uid="",
                    name=source["name"],
                    key=source["key"],
                    description=source["description"] or None,
                    ctag=ctag,
                    rights={RIGHT_VIEW: True},
                )
                for source in self._user_sources.list_user_sources()
            ]
        return self._directories

    def _addressbook_name(self, book: CardAddressBook) -> str:
        """Return the name of an address book in its path: the default name for the default address book, its key
        otherwise. The name of an address book shared with the user starts with its owner, as SOGo 5 names a
        subscribed folder: a client set up on SOGo 5 finds its subscriptions again. A directory is named by its key,
        the identifier of its source."""
        return DavLayout.addressbook_name(
            key=book.require_key,
            is_default=book.is_default,
            owner_uid=book.user_uid,
            user_uid=self.user.uid,
            is_directory=self._is_directory(book),
            default_name=self._default_addressbook_name,
        )
