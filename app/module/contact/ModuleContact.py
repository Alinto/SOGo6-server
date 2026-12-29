from __future__ import annotations

from functools import cached_property
from typing import TYPE_CHECKING

from app.manager.storage.ClientStorage import ClientStorage
from app.manager.storage.StorageSource import StorageSource
from app.module.contact.ContactConst import ALLOWED_FILE_MIME_TYPES, DEFAULT_ADDRESSBOOK_NAME
from app.module.contact.acl.ContactAclEngine import ContactAclEngine
from app.factory.share.shareContact import ShareContact
from app.module.contact.jobs.ContactJobKind import ContactJobKind
from app.module.contact.model.AddressBookContent import AddressBookContent
from app.module.contact.model.CardAddressBook import CardAddressBook
from app.module.contact.model.ContactImportResult import ContactImportResult
from app.module.contact.source.ContactSources import ContactSources
from app.module.common_module import get_sogo6_database
from app.utils.db.Condition import Order
from app.utils.module.importManager import import_and_instantiate_manager
from app.module.contact.addressbook.AddressBookProcessor import AddressBookProcessor
from app.module.contact.acl.AddressBookShareProcessor import AddressBookShareProcessor
from app.module.contact.contact.ContactProcessor import ContactProcessor
from app.module.contact.list.ListProcessor import ListProcessor
from app.module.contact.transfer.ContactImportExportProcessor import ContactImportExportProcessor

if TYPE_CHECKING:
    from app.auth.User import User
    from app.config.settings.DomainSettings import UserSourceSettingsObj
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.factory.share.anyone_scope import AnyoneScope
    from app.factory.share.RepositoryAcl import AclEntry
    from app.manager.agent.ClientAgent import ClientAgent
    from app.manager.cache.ClientRedis import ClientRedis
    from app.manager.db.ClientSQL import ClientSQL
    from app.module.contact.model.CardContact import CardContact
    from app.module.contact.model.CardList import CardList
    from app.module.contact.source.ContactSource import ContactSource


class ModuleContact:  # pylint: disable=too-many-public-methods
    """Module for address book and contact operations."""

    def __init__(
        self, process_settings: ProcessSetting,
        cache: ClientRedis | None = None, agent: ClientAgent | None = None,
    ) -> None:
        self._db: ClientSQL = get_sogo6_database(process_settings)
        self._db.connect()
        self._cache: ClientRedis | None = cache
        self._agent: ClientAgent | None = agent
        self._acl: ContactAclEngine = ContactAclEngine(share=ShareContact(self._db))
        self._sources: ContactSources = ContactSources(self._db, acl=self._acl)
        self._file: ClientStorage = import_and_instantiate_manager(
            module_path="app.manager.storage",
            module_and_class_name=f"ClientStorage{process_settings.SOGO_P_STORAGE_TYPE.capitalize()}",
            module_args={
                "process_setting": process_settings,
                "source": StorageSource.CONTACT,
                "db": self._db,
                "allowed_types": ALLOWED_FILE_MIME_TYPES,
            },
        )

    def set_anyone_scope(self, scope: AnyoneScope | None) -> None:
        """
        Give the scope of the user of the request: the "anyone" shares of the owners they can see in the
        address book apply to them (see Share.set_anyone_scope). Without it, "anyone" grants nothing.

        :param scope: The scope of the user of the request
        :type scope: AnyoneScope | None
        """
        self._acl.set_anyone_scope(scope)

    def __del__(self) -> None:
        if hasattr(self, "_db"):
            self._db.close()

    def create_personal_addressbook(self, user_uid: str, name: str = DEFAULT_ADDRESSBOOK_NAME) -> CardAddressBook:
        """See AddressBookProcessor.create_personal_addressbook."""
        return self._addressbooks.create_personal_addressbook(user_uid=user_uid, name=name)

    #
    # Address books
    #
    @staticmethod
    def with_personal_name(user: User, book: CardAddressBook) -> CardAddressBook:
        """See AddressBookProcessor.with_personal_name."""
        return AddressBookProcessor.with_personal_name(user=user, book=book)

    @staticmethod
    def split_personal_update(user: User, book: CardAddressBook, update: dict) -> tuple[dict, dict]:
        """See AddressBookProcessor.split_personal_update."""
        return AddressBookProcessor.split_personal_update(user=user, book=book, update=update)

    def get_all_addressbooks(
        self, user: User, user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> list[CardAddressBook]:
        """See AddressBookProcessor.get_all_addressbooks."""
        return self._addressbooks.get_all_addressbooks(user=user, user_sources=user_sources)

    def get_shared_addressbooks(self, user: User, owner_uid: str | None = None) -> list[CardAddressBook]:
        """See AddressBookProcessor.get_shared_addressbooks."""
        return self._addressbooks.get_shared_addressbooks(user=user, owner_uid=owner_uid)

    def require_subscribable(self, user: User, key: str) -> CardAddressBook:
        """See AddressBookProcessor.require_subscribable."""
        return self._addressbooks.require_subscribable(user=user, key=key)

    def get_addressbook(
        self, user: User, key: str, user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> ContactSource:
        """See AddressBookProcessor.get_addressbook."""
        return self._addressbooks.get_addressbook(user=user, key=key, user_sources=user_sources)

    def get_displayed_addressbook(
        self, user: User, key: str, user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardAddressBook:
        """See AddressBookProcessor.get_displayed_addressbook."""
        return self._addressbooks.get_displayed_addressbook(user=user, key=key, user_sources=user_sources)

    def get_addressbook_rights(
        self, user: User, key: str, user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> dict[str, bool]:
        """See AddressBookProcessor.get_addressbook_rights."""
        return self._addressbooks.get_addressbook_rights(user=user, key=key, user_sources=user_sources)

    def get_rights_on(self, user: User, book: CardAddressBook) -> dict[str, bool]:
        """See AddressBookProcessor.get_rights_on."""
        return self._addressbooks.get_rights_on(user=user, book=book)

    def create_addressbook(
        self, user: User, book: CardAddressBook, user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardAddressBook:
        """See AddressBookProcessor.create_addressbook."""
        return self._addressbooks.create_addressbook(user=user, book=book, user_sources=user_sources)

    def update_addressbook(
        self, user: User, key: str, updates: dict, user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardAddressBook:
        """See AddressBookProcessor.update_addressbook."""
        return self._addressbooks.update_addressbook(user=user, key=key, updates=updates, user_sources=user_sources)

    def delete_addressbook(
        self, user: User, key: str, hard_delete: bool = False,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> list[str]:
        """See AddressBookProcessor.delete_addressbook."""
        return self._addressbooks.delete_addressbook(
            user=user,
            key=key,
            hard_delete=hard_delete,
            user_sources=user_sources,
        )

    #
    # Address book sharing
    #
    def get_addressbook_share(self, user: User, key: str) -> list[AclEntry]:
        """See AddressBookShareProcessor.get_addressbook_share."""
        return self._addressbook_shares.get_addressbook_share(user=user, key=key)

    def grant_addressbook_share(self, user: User, key: str, target_uids: list[str]) -> list[AclEntry]:
        """See AddressBookShareProcessor.grant_addressbook_share."""
        return self._addressbook_shares.grant_addressbook_share(user=user, key=key, target_uids=target_uids)

    def patch_addressbook_share(self, user: User, key: str, users: list[dict]) -> list[AclEntry]:
        """See AddressBookShareProcessor.patch_addressbook_share."""
        return self._addressbook_shares.patch_addressbook_share(user=user, key=key, users=users)

    def put_addressbook_share(self, user: User, key: str, users: list[dict]) -> list[AclEntry]:
        """See AddressBookShareProcessor.put_addressbook_share."""
        return self._addressbook_shares.put_addressbook_share(user=user, key=key, users=users)

    #
    # Contacts
    #
    def get_contacts(
        self, user: User, addressbook_key: str | None = None, search: str | None = None,
        offset: int = 0, limit: int = 0, sort_by: str | None = None, order: Order = Order.ASC,
        resolve_ab: bool = True, resolve_images: bool = True,
        user_sources: dict[str, UserSourceSettingsObj] | None = None, object_names: list[str] | None = None,
        keep_photo_references: bool = False,
    ) -> tuple[list[CardContact], int]:
        """See ContactProcessor.get_contacts."""
        return self._contacts.get_contacts(
            user=user,
            addressbook_key=addressbook_key,
            search=search,
            offset=offset,
            limit=limit,
            sort_by=sort_by,
            order=order,
            resolve_ab=resolve_ab,
            resolve_images=resolve_images,
            user_sources=user_sources,
            object_names=object_names,
            keep_photo_references=keep_photo_references,
        )

    def get_contact(
        self, user: User, addressbook_key: str, key: str,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardContact:
        """See ContactProcessor.get_contact."""
        return self._contacts.get_contact(
            user=user,
            addressbook_key=addressbook_key,
            key=key,
            user_sources=user_sources,
        )

    def create_contact(
        self, user: User, addressbook_key: str, contact: CardContact,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardContact:
        """See ContactProcessor.create_contact."""
        return self._contacts.create_contact(
            user=user,
            addressbook_key=addressbook_key,
            contact=contact,
            user_sources=user_sources,
        )

    def update_contact(
        self, user: User, addressbook_key: str, key: str, contact_update: CardContact,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardContact:
        """See ContactProcessor.update_contact."""
        return self._contacts.update_contact(
            user=user,
            addressbook_key=addressbook_key,
            key=key,
            contact_update=contact_update,
            user_sources=user_sources,
        )

    def delete_contact(
        self, user: User, addressbook_key: str, key: str,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> None:
        """See ContactProcessor.delete_contact."""
        self._contacts.delete_contact(user=user, addressbook_key=addressbook_key, key=key, user_sources=user_sources)

    #
    # Distribution lists
    #
    def get_all_lists(
        self, user: User, addressbook_key: str, search: str | None = None,
        offset: int = 0, limit: int = 0, sort_by: str | None = None, order: Order = Order.ASC,
        user_sources: dict[str, UserSourceSettingsObj] | None = None, object_names: list[str] | None = None,
    ) -> tuple[list[CardList], int]:
        """See ListProcessor.get_all_lists."""
        return self._lists.get_all_lists(
            user=user,
            addressbook_key=addressbook_key,
            search=search,
            offset=offset,
            limit=limit,
            sort_by=sort_by,
            order=order,
            user_sources=user_sources,
            object_names=object_names,
        )

    def search_all_lists(
        self, user: User, search: str | None = None, limit: int = 0,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> list[CardList]:
        """See ListProcessor.search_all_lists."""
        return self._lists.search_all_lists(user=user, search=search, limit=limit, user_sources=user_sources)

    def get_list(
        self, user: User, addressbook_key: str, key: str,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardList:
        """See ListProcessor.get_list."""
        return self._lists.get_list(user=user, addressbook_key=addressbook_key, key=key, user_sources=user_sources)

    def create_list(
        self, user: User, addressbook_key: str, card_list: CardList,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardList:
        """See ListProcessor.create_list."""
        return self._lists.create_list(
            user=user,
            addressbook_key=addressbook_key,
            card_list=card_list,
            user_sources=user_sources,
        )

    def update_list(
        self, user: User, addressbook_key: str, key: str, list_update: CardList,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardList:
        """See ListProcessor.update_list."""
        return self._lists.update_list(
            user=user,
            addressbook_key=addressbook_key,
            key=key,
            list_update=list_update,
            user_sources=user_sources,
        )

    def delete_list(
        self, user: User, addressbook_key: str, key: str,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> None:
        """See ListProcessor.delete_list."""
        self._lists.delete_list(user=user, addressbook_key=addressbook_key, key=key, user_sources=user_sources)

    #
    # Async import / export (enqueue)
    #
    def enqueue_import(
        self, user: User, kind: ContactJobKind, addressbook_key: str | None, document: str, fmt: str,
    ) -> str:
        """See ContactImportExportProcessor.enqueue_import."""
        return self._import_export.enqueue_import(
            user=user,
            kind=kind,
            addressbook_key=addressbook_key,
            document=document,
            fmt=fmt,
        )

    def enqueue_export(
        self, user: User, kind: ContactJobKind, addressbook_key: str, item_key: str | None, fmt: str,
    ) -> str:
        """See ContactImportExportProcessor.enqueue_export."""
        return self._import_export.enqueue_export(
            user=user,
            kind=kind,
            addressbook_key=addressbook_key,
            item_key=item_key,
            fmt=fmt,
        )

    #
    # Export
    #
    def get_list_for_export(
        self, user: User, addressbook_key: str, key: str,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardList:
        """See ContactImportExportProcessor.get_list_for_export."""
        return self._import_export.get_list_for_export(
            user=user,
            addressbook_key=addressbook_key,
            key=key,
            user_sources=user_sources,
        )

    def get_addressbook_content(
        self, user: User, key: str, user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> AddressBookContent:
        """See ContactImportExportProcessor.get_addressbook_content."""
        return self._import_export.get_addressbook_content(user=user, key=key, user_sources=user_sources)

    def import_addressbook(
        self, user: User, content: AddressBookContent, name: str,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> tuple[CardAddressBook, ContactImportResult]:
        """See ContactImportExportProcessor.import_addressbook."""
        return self._import_export.import_addressbook(
            user=user,
            content=content,
            name=name,
            user_sources=user_sources,
        )

    def import_contact(
        self, user: User, key: str, contacts: list[CardContact],
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> ContactImportResult:
        """See ContactImportExportProcessor.import_contact."""
        return self._import_export.import_contact(user=user, key=key, contacts=contacts, user_sources=user_sources)

    def import_list(
        self, user: User, key: str, lists: list[CardList],
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> ContactImportResult:
        """See ContactImportExportProcessor.import_list."""
        return self._import_export.import_list(user=user, key=key, lists=lists, user_sources=user_sources)

    def clean(self) -> int:
        """See ContactProcessor.clean."""
        return self._contacts.clean()

    # Each processor is built at its first use, on the attributes the module has then, and kept for its life

    @cached_property
    def _addressbooks(self) -> AddressBookProcessor:
        """Return the processor of the address books."""
        return AddressBookProcessor(sources=self._sources, acl=self._acl)

    @cached_property
    def _addressbook_shares(self) -> AddressBookShareProcessor:
        """Return the processor of the shares of the address books."""
        return AddressBookShareProcessor(acl=self._acl, addressbooks=self._addressbooks)

    @cached_property
    def _contacts(self) -> ContactProcessor:
        """Return the processor of the contacts."""
        return ContactProcessor(sources=self._sources, file=self._file, addressbooks=self._addressbooks)

    @cached_property
    def _lists(self) -> ListProcessor:
        """Return the processor of the distribution lists."""
        return ListProcessor(sources=self._sources, addressbooks=self._addressbooks)

    @cached_property
    def _import_export(self) -> ContactImportExportProcessor:
        """Return the processor of the import and the export."""
        return ContactImportExportProcessor(
            agent=self._agent, file=self._file, addressbooks=self._addressbooks, contacts=self._contacts,
        )
