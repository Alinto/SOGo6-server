from __future__ import annotations

from typing import TYPE_CHECKING

from app.factory.share.shareContact import RIGHT_CREATE, RIGHT_EDIT, RIGHT_ERASE
from app.module.contact.source.ContactSources import ContactSources
from app.utils import errors as err
from app.utils.db.Condition import Order
from app.utils.exceptions import BugException, RequestException
from app.utils.logger.logger import logger_contact
from app.utils.maths.sogo_hash import generate_uuid

if TYPE_CHECKING:
    from app.auth.User import User
    from app.config.settings.DomainSettings import UserSourceSettingsObj
    from app.module.contact.model.CardList import CardList
    from app.module.contact.source.ContactSource import ContactSource
    from app.module.contact.addressbook.AddressBookProcessor import AddressBookProcessor


class ListProcessor:
    """The distribution lists of the address books."""

    def __init__(self, sources: ContactSources, addressbooks: AddressBookProcessor) -> None:
        self._sources: ContactSources = sources
        self._addressbooks: AddressBookProcessor = addressbooks

    def get_all_lists(
        self, user: User, addressbook_key: str, search: str | None = None,
        offset: int = 0, limit: int = 0, sort_by: str | None = None, order: Order = Order.ASC,
        user_sources: dict[str, UserSourceSettingsObj] | None = None, object_names: list[str] | None = None,
    ) -> tuple[list[CardList], int]:
        """Return a page of distribution lists of an address book plus the total count.

        Lists are book-scoped (unlike the transverse contact listing): a list belongs to one book. With object_names,
        only the lists of these names, the total being their number.
        """
        try:
            source: ContactSource = self._addressbooks.get_readable_addressbook(user, addressbook_key, user_sources)
            lists: list[CardList] = source.get_lists(search, offset, limit, sort_by, order, object_names=object_names)
            return lists, len(lists) if object_names is not None else source.count_lists(search)
        except RequestException:
            raise
        except Exception as exc:
            logger_contact.exception("Unexpected error fetching lists (book=%s)", addressbook_key)
            raise RequestException(error=err.ERROR_UNKOWN) from exc

    def search_all_lists(
        self, user: User, search: str | None = None, limit: int = 0,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> list[CardList]:
        """Return the user's distribution lists across their listed books, name-filtered and capped (autocomplete).

        Transverse counterpart of get_all_lists, used by recipient autocompletion so a list surfaces
        as a suggestion alongside contacts. Spans the same books as the transverse get_contacts.
        """
        try:
            return self._sources.search_all_lists(
                user.uid, search=search, limit=limit, user_sources=user_sources,
                listed_shared_keys=self._addressbooks.subscribed_shared_keys(user),
            )
        except RequestException:
            raise
        except Exception as exc:
            logger_contact.exception("Unexpected error searching lists for user %s", user.uid)
            raise RequestException(error=err.ERROR_UNKOWN) from exc

    def get_list(
        self, user: User, addressbook_key: str, key: str,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardList:
        """Return a single list by key within an address book (members populated), or raise LIST_NOT_FOUND."""
        source: ContactSource = self._addressbooks.get_readable_addressbook(user, addressbook_key, user_sources)
        card_list: CardList | None = source.get_list_by_key(key)
        if card_list is None:
            raise RequestException(error=err.ERROR_CONTACT_LIST_NOT_FOUND)
        return card_list

    @staticmethod
    def _validate_members(source: ContactSource, member_keys: list[str]) -> None:
        """Ensure every member key is a non-deleted contact of the list's own address book.

        A distribution list references contacts stored in its address book; a member key that does
        not resolve there (unknown, deleted, or from another book) is rejected.
        """
        for member_key in dict.fromkeys(member_keys):
            if source.get_contact_by_key(member_key) is None:
                raise RequestException(error=err.ERROR_CONTACT_LIST_MEMBER_INVALID)

    def create_list(
        self, user: User, addressbook_key: str, card_list: CardList,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardList:
        """Persist a new distribution list in the address book and return it, with the UID given, else one generated
        here. A UID given names one contact or list of the book: ERROR_CONTACT_LIST_DUPLICATE otherwise."""
        source: ContactSource = self._addressbooks.get_writable_addressbook(
            user, addressbook_key, RIGHT_CREATE, user_sources=user_sources,
        )
        if card_list.uid is not None and (
            source.get_contact_by_uid(card_list.uid) is not None or source.get_list_by_uid(card_list.uid) is not None
        ):
            raise RequestException(error=err.ERROR_CONTACT_LIST_DUPLICATE)
        card_list.validate()
        self._validate_members(source, card_list.members)
        card_list.addressbook_key = source.addressbook.require_key
        card_list.uid = card_list.uid or generate_uuid()
        try:
            return source.insert_list(card_list)
        except RequestException:
            raise
        except Exception as exc:
            logger_contact.exception("Unexpected error creating list in address book %s", addressbook_key)
            raise RequestException(error=err.ERROR_CONTACT_LIST_INSERT_FAILED) from exc

    def update_list(
        self, user: User, addressbook_key: str, key: str, list_update: CardList,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardList:
        """Update an existing list, preserving its identity, and return the persisted result."""
        source: ContactSource = self._addressbooks.get_writable_addressbook(
            user, addressbook_key, RIGHT_EDIT, user_sources=user_sources,
        )
        existing: CardList | None = source.get_list_by_key(key)
        if existing is None:
            raise RequestException(error=err.ERROR_CONTACT_LIST_NOT_FOUND)
        list_update.validate()
        self._validate_members(source, list_update.members)
        # Identity columns are not mutable through an update: a list cannot be moved to another book
        # nor have its uid/key reassigned by the caller.
        list_update.id = existing.id
        list_update.key = existing.key
        list_update.uid = existing.uid
        list_update.addressbook_key = existing.addressbook_key
        try:
            source.update_list(list_update)
        except RequestException:
            raise
        except Exception as exc:
            logger_contact.exception("Unexpected error updating list %s", key)
            raise RequestException(error=err.ERROR_CONTACT_LIST_UPDATE_FAILED) from exc
        refetched: CardList | None = source.get_list_by_key(key)
        if refetched is None:
            raise BugException(f"List key={key} was updated but could not be fetched back")
        return refetched

    def delete_list(
        self, user: User, addressbook_key: str, key: str,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> None:
        """Soft-delete a distribution list by key within an address book and clear its membership."""
        source: ContactSource = self._addressbooks.get_writable_addressbook(
            user, addressbook_key, RIGHT_ERASE, user_sources=user_sources,
        )
        if source.get_list_by_key(key) is None:
            raise RequestException(error=err.ERROR_CONTACT_LIST_NOT_FOUND)
        try:
            source.delete_list(key)
        except RequestException:
            raise
        except Exception as exc:
            logger_contact.exception("Unexpected error deleting list %s", key)
            raise RequestException(error=err.ERROR_UNKOWN) from exc
