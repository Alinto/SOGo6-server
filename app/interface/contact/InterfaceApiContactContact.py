from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from app.config.settings.DomainSettings import (
    CalendarContactSettings,
    CalendarContactSettingsObj,
    UserModuleSettings,
    UserModuleSettingsObj,
)
from app.factory.share.RepositoryAcl import AclEntry
from app.factory.share.shareContact import FULL_MODIFY_RIGHTS, ShareContact
from app.interface.share.AnyoneChecker import AnyoneChecker
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.module.contact.ModuleContact import ModuleContact
from app.module.contact.jobs.ContactJobKind import ContactJobKind
from app.module.contact.model.CardAddressBook import CardAddressBook
from app.module.contact.model.enums.CardSourceType import CardSourceType
from app.module.contact.model.enums.ContactExportFormat import ContactExportFormat
from app.module.contact.serializer.CardAddressBookSerializerDict import CardAddressBookSerializerDict
from app.module.contact.serializer.CardAddressBooksSerializerList import CardAddressBooksSerializerList
from app.module.contact.serializer.CardContactAutocompleteSerializerList import CardContactAutocompleteSerializerList
from app.module.contact.serializer.CardListAutocompleteSerializerList import CardListAutocompleteSerializerList
from app.module.contact.serializer.CardContactDeserializerDict import CardContactDeserializerDict
from app.module.contact.serializer.CardListDeserializerDict import CardListDeserializerDict
from app.module.contact.serializer.CardListSerializerDict import CardListSerializerDict
from app.module.contact.serializer.CardListsSerializerList import CardListsSerializerList
from app.module.contact.serializer.CardContactSerializerDict import CardContactSerializerDict
from app.module.contact.serializer.CardContactsSerializerList import CardContactsSerializerList
from app.module.contact.serializer.CardGABAutocompleteSerializerList import CardGABAutocompleteSerializerList
from app.module.user.ModuleUserProfile import ModuleUserProfile
from app.service import sogo_agent, sogo_cache
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.db.Condition import Order
from app.utils.errors import (
    ERROR_CONTACT_EXPORT_FORMAT_UNSUPPORTED,
    ERROR_CONTACT_JSON_PARSE_FAILED,
    ERROR_SHARE_TARGET_USER_NOT_FOUND,
)
from app.utils.exceptions import RequestException
from app.auth.User import User
from app.utils.logger.logger import logger_api
from app.utils import constants as cs

if TYPE_CHECKING:
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.module.contact.model.CardContact import CardContact
    from app.module.contact.model.CardList import CardList
    from app.module.contact.model.ContactImportResult import ContactImportResult
    from collections.abc import Callable

    from app.utils.api.paginate_sort_filter import CollectionPaginateArgs, CustomPaginateResponse

#Most resources a resource search returns, all user sources together
RESOURCE_SEARCH_MAX = 1000


class InterfaceApiContactContact:  # pylint: disable=too-many-instance-attributes,too-many-public-methods
    """Interface for all contact operations (address books and contacts)."""

    def __init__(self, process_setting: ProcessSetting, user_domain_settings: dict, user: User) -> None:
        self.user: User = user
        self._process_setting: ProcessSetting = process_setting
        self._user_domain_settings: dict = user_domain_settings
        self.settings: CalendarContactSettingsObj = CalendarContactSettingsObj(
            user_domain_settings[CalendarContactSettings.subparent]
        )
        self._user_module_settings: UserModuleSettingsObj = UserModuleSettingsObj(
            user_domain_settings[UserModuleSettings.subparent]
        )
        self.module: ModuleContact = ModuleContact(process_setting, cache=sogo_cache(), agent=sogo_agent())
        self._user_module: ModuleUserProfile = ModuleUserProfile(process_setting, user_domain_settings)
        self._user_source_module: ModuleUserSource = ModuleUserSource.init_from_domain_settings(user_domain_settings)
        # "anyone" shares apply to the user of the request when they can see the owner (checked per owner, cached)
        self.module.set_anyone_scope(AnyoneChecker(process_setting, user_domain_settings, user, self._user_source_module,
                                                   "contact", sogo_cache()).scope())
        self._share_targets: dict[str, User] = {}
        self._addressbook_serializer: CardAddressBookSerializerDict = CardAddressBookSerializerDict()
        self._addressbooks_serializer: CardAddressBooksSerializerList = CardAddressBooksSerializerList()
        self._contact_serializer: CardContactSerializerDict = CardContactSerializerDict()
        self._contacts_serializer: CardContactsSerializerList = CardContactsSerializerList()
        self._contact_deserializer: CardContactDeserializerDict = CardContactDeserializerDict()
        self._autocomplete_serializer: CardContactAutocompleteSerializerList = CardContactAutocompleteSerializerList()
        self._list_autocomplete_serializer: CardListAutocompleteSerializerList = CardListAutocompleteSerializerList()
        self._gab_autocomplete_serializer: CardGABAutocompleteSerializerList = CardGABAutocompleteSerializerList()
        self._list_serializer: CardListSerializerDict = CardListSerializerDict()
        self._lists_serializer: CardListsSerializerList = CardListsSerializerList()
        self._list_deserializer: CardListDeserializerDict = CardListDeserializerDict()

    #
    # Address books
    #
    def get_all_addressbooks(self) -> tuple[dict[str, Any], int]:
        """List the address books of the current user.

        Owned books plus the shared ones the user subscribed to (folders.ADDRESSBOOKS.SUBS), then the
        directory books. Shared books not subscribed to are only listed by GET /shared-addressbooks/{account_id}.
        """
        try:
            #Get user's address book
            books: list[CardAddressBook] = self.module.get_all_addressbooks(self.user)
            serialized: list[dict[str, Any]] = self._addressbooks_serializer.serialize(books)

            #Get user source address book
            gab = self._user_source_module.list_user_sources()
            serialized.extend(gab)

            return create_api_base_response({"addressbooks": serialized, "total_count": len(serialized)})
        except RequestException as ex:
            logger_api.error("get_all_addressbooks failed for user %s: %s", self.user.uid, ex)
            return create_api_base_response(None, ex.error)

    def get_addressbook(self, key: str) -> tuple[dict[str, Any], int]:
        """Get a single address book by its key."""
        try:
            #Check if this is a user source:
            gab = self._user_source_module.get_user_source_by_uid(key)
            if gab:
                return create_api_base_response(gab)
            #Check of personnal books
            book: CardAddressBook = self.module.get_displayed_addressbook(self.user, key)
            return create_api_base_response(self._addressbook_serializer.serialize(book))
        except RequestException as ex:
            logger_api.error("get_addressbook failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def create_addressbook(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Create a new local address book."""
        try:
            book: CardAddressBook = CardAddressBook(
                user_uid=self.user.uid,
                name=body["name"],
                description=body.get("description"),
                source_type=CardSourceType.LOCAL,
            )
            created: CardAddressBook = self.module.create_addressbook(self.user, book)
            
            # Add the addressbook key to the user's folders
            if created.key:
                self._user_module.add_folder_key(self.user.uid, "ADDRESSBOOKS", created.key)
            
            return create_api_base_response(self._addressbook_serializer.serialize(created), code=201)
        except RequestException as ex:
            logger_api.error("create_addressbook failed for user %s: %s", self.user.uid, ex)
            return create_api_base_response(None, ex.error)

    def update_addressbook(self, key: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Apply partial updates to an address book (mutable fields only).

        Only the owner changes the book row. On a book shared with the user, ``name`` is the user's
        own name for it: ModuleUserProfile stores it in folders.ADDRESSBOOKS.SUBS, the book row (seen
        by its owner and the other subscribers) is not renamed, and the other fields are ignored
        (see ModuleContact.split_personal_update).
        """
        try:
            book: CardAddressBook = self.module.get_addressbook(self.user, key).addressbook
            owner_update, personal = self.module.split_personal_update(self.user, book, body)
            if owner_update:
                book = self.module.update_addressbook(self.user, key, owner_update)
            if personal:
                self.user.profile.folders = self._user_module.update_folder_personal_settings(
                    self.user.uid, "ADDRESSBOOKS", key, personal, owner_key="SUBS",
                )
            return create_api_base_response(self._addressbook_serializer.serialize(self.module.with_personal_name(self.user, book)))
        except RequestException as ex:
            logger_api.error("update_addressbook failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def delete_addressbook(self, key: str) -> tuple[dict[str, Any], int]:
        """Delete an address book and all its contacts."""
        try:
            shared_uids: list[str] = self.module.delete_addressbook(self.user, key)
            self._remove_folder_subs_keys(shared_uids, key)
            return create_api_base_response(None)
        except RequestException as ex:
            logger_api.error("delete_addressbook failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    #
    # Shared address books - subscriptions
    #
    def get_shared_addressbook_users(self, collection_param: CollectionPaginateArgs, search: str | None = None) -> CustomPaginateResponse:
        """List the users sharing at least one address book with the user by name.

        The users sharing with "anyone" are not listed (it would take one check per owner): their books are
        listed per owner (get_shared_addressbooks_of).

        Each user is ``{"mail", "username"}``: ``username`` is the owner's complete name (US_FIELD_CN)
        resolved through the user sources - which is why the search and the pagination happen here and
        not in ModuleContact: the architecture rule forbids the contact module calling the user source module.
        ``search`` keeps the users whose mail or username contains it (case-insensitive).
        The list is sorted (username, mail) so the pages are stable; the total count goes to
        the X-Pagination header.

        :return: A tuple (total_count, API response dict, status code).
        """
        try:
            owners: set[str] = {book.user_uid for book in self.module.get_shared_addressbooks(self.user)}
            users: list[dict[str, str]] = [{"mail": owner, "username": self._owner_username(owner)} for owner in owners]
            if search:
                needle: str = search.strip().casefold()
                users = [u for u in users if needle in u["mail"].casefold() or needle in u["username"].casefold()]
            users.sort(key=lambda u: (u["username"].casefold(), u["mail"].casefold()))
            page: list[dict[str, str]] = users[collection_param.first_item:collection_param.last_item + 1]
            return len(users), *create_api_base_response({"users": page})
        except RequestException as ex:
            logger_api.error("get_shared_addressbook_users failed for user %s: %s", self.user.uid, ex)
            return 0, *create_api_base_response(None, ex.error)

    def search_resources(self, collection_param: CollectionPaginateArgs, search: str) -> CustomPaginateResponse:
        """Search the resources (rooms, equipment...) the user can invite to an event.

        Only the user sources of the domain with US_HAS_RESOURCE are searched, on their US_RESOURCE_SEARCH
        fields; users are never returned (the address book search is unchanged). search is required (checked by the
        API schema): no request reads every resource of the directory. Each resource carries its
        name, address and description (US_RESOURCE_EXTRA_INFO). Sorted by name, paginated: the total count
        goes to the X-Pagination header.

        :return: A tuple (total_count, API response dict, status code).
        """
        try:
            # Every user source is read up to the cap, so the results can be sorted and counted together
            resources: list[dict] = self._user_source_module.search_resources(search.strip(), self.user,
                                                                              limit=RESOURCE_SEARCH_MAX)
            resources.sort(key=lambda r: (str(r["name"]).casefold(), str(r["email"]).casefold()))
            page: list[dict] = resources[collection_param.first_item:collection_param.last_item + 1]
            return len(resources), *create_api_base_response({"resources": page})
        except RequestException as ex:
            logger_api.error("search_resources failed for user %s: %s", self.user.uid, ex)
            return 0, *create_api_base_response(None, ex.error)

    def get_shared_addressbooks_of(self, account_id: str) -> tuple[dict[str, Any], int]:
        """List every address book account_id shares with the user, with rights and subscription state.

        Each address book gets ``username``, the owner's complete name (US_FIELD_CN). account_id is the owner's uid as
        found in the address book (exact). The books shared with "anyone" are listed when they reach the user (one
        check of the owner, see Share.get_shared_by); an owner sharing nothing with the user gives an empty list.
        The list is sorted by address book name.
        """
        try:
            books: list[CardAddressBook] = self.module.get_shared_addressbooks(self.user, account_id)
            serialized: list[dict[str, Any]] = self._addressbooks_serializer.serialize(books)
            for book_dict in serialized:
                book_dict["username"] = self._owner_username(book_dict["owner"])
            serialized.sort(key=lambda b: (b["name"] or "").casefold())
            return create_api_base_response({"addressbooks": serialized})
        except RequestException as ex:
            logger_api.error("get_shared_addressbooks_of failed for user %s account %s: %s", self.user.uid, account_id, ex)
            return create_api_base_response(None, ex.error)

    def _owner_username(self, owner_uid: str) -> str:
        """Return the owner's complete name (US_FIELD_CN) from the user sources, "" when no source knows them."""
        owner: User = self._resolve_share_target(owner_uid)
        return owner.cn if owner.user_class == cs.USER_CLASS_USER else ""

    def set_addressbook_subscription(self, key: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Subscribe to, or unsubscribe from, a shared address book according to ``body["subscribe"]``.

        ModuleContact checks the right, ModuleUserProfile owns folders.ADDRESSBOOKS.SUBS.
        Subscribing requires can_view and stores ``{"display": true, "name": <book name>}``; an existing
        subscription keeps its display toggle and the user's own name.
        Unsubscribing has no access check, so a subscription whose share was revoked can still be cleaned up.
        Neither touches the ACL: a subscription grants nothing.

        :return: API envelope with the address book, its rights and ``subscribed: true`` on subscribe,
            or ``{"key", "subscribed": false}`` on unsubscribe (the book may no longer be visible).
        """
        try:
            if not body["subscribe"]:
                self._user_module.remove_folder_key(self.user.uid, "ADDRESSBOOKS", key, owner_key="SUBS")
                return create_api_base_response({"key": key, "subscribed": False})
            book: CardAddressBook = self.module.require_subscribable(self.user, key)
            self._user_module.add_folder_key(self.user.uid, "ADDRESSBOOKS", key, owner_key="SUBS", keep_existing=True,
                                             value={"display": True, "name": book.name})
            return create_api_base_response(self._addressbook_serializer.serialize(self.module.with_personal_name(self.user, book)))
        except RequestException as ex:
            logger_api.error("set_addressbook_subscription failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    #
    # Address book sharing
    #
    def get_addressbook_share(self, key: str) -> tuple[dict[str, Any], int]:
        """Get all user permissions for an address book.

        :param key: Address book key.
        :return: API envelope with list of users and their permission levels.
        """
        try:
            entries: list[AclEntry] = self.module.get_addressbook_share(self.user, key)
            return create_api_base_response(self._serialize_share_entries(entries))
        except RequestException as ex:
            logger_api.error("get_addressbook_share failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def patch_addressbook_share(self, key: str, body: list[dict[str, Any]]) -> tuple[dict[str, Any], int]:
        """Partially update user permissions for an address book.

        Only the users specified in the request body are modified.
        Other existing permissions remain unchanged.

        :param key: Address book key.
        :param body: List of users (uid and rights) to update.
        :return: API envelope with updated user permissions.
        """
        try:
            users: list[dict[str, Any]] = [self._share_user(entry) for entry in body]
            entries: list[AclEntry] = self.module.patch_addressbook_share(self.user, key, users)
            self._grant_folder_subs_keys(users, key)
            return create_api_base_response(self._serialize_share_entries(entries))
        except RequestException as ex:
            logger_api.error("patch_addressbook_share failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def put_addressbook_share(self, key: str, body: list[dict[str, Any]]) -> tuple[dict[str, Any], int]:
        """Replace all user permissions for an address book.

        All existing permissions are replaced by the users specified in the request body.

        :param key: Address book key.
        :param body: List of users (uid and rights) that becomes the full set of shares.
        :return: API envelope with new user permissions.
        """
        try:
            previous_uids: set[str] = {entry.to_user for entry in self.module.get_addressbook_share(self.user, key)}
            users: list[dict[str, Any]] = [self._share_user(entry) for entry in body]
            entries: list[AclEntry] = self.module.put_addressbook_share(self.user, key, users)
            new_uids: set[str] = {u["uid"] for u in users}
            self._grant_folder_subs_keys(users, key)
            self._remove_folder_subs_keys(previous_uids - new_uids, key)
            return create_api_base_response(self._serialize_share_entries(entries))
        except RequestException as ex:
            logger_api.error("put_addressbook_share failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def post_addressbook_share(self, key: str, body: list[dict[str, Any]]) -> tuple[dict[str, Any], int]:
        """Grant full permissions to one or several users.

        :param key: Address book key.
        :param body: List of users (UIDs) to grant full permissions to.
        :return: API envelope with updated user permissions.
        """
        try:
            users: list[dict[str, Any]] = [self._share_user(entry, FULL_MODIFY_RIGHTS) for entry in body]
            entries: list[AclEntry] = self.module.grant_addressbook_share(self.user, key, [u["uid"] for u in users])
            self._grant_folder_subs_keys(users, key)
            return create_api_base_response(self._serialize_share_entries(entries))
        except RequestException as ex:
            logger_api.error("post_addressbook_share failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def _share_user(self, entry: dict[str, Any], rights: dict[str, Any] | None = None) -> dict[str, Any]:
        """Build the ``{"uid", "rights", "subscribe"}`` share entry from a request body item.

        ``rights`` overrides the body's rights (POST always grants full rights, whatever is sent).
        """
        return {
            "uid": self._resolve_to_user(entry),
            "rights": rights if rights is not None else entry["rights"],
            "subscribe": bool(entry.get("subscribe", False)),
        }

    def _resolve_to_user(self, entry: dict[str, Any]) -> str:
        """Resolve the ACL to_user for a share entry.

        A "anyone" user_class always collapses to the SOGo pseudo-user "<default>". Any other uid
        is looked up in the user sources right away (raising ERROR_SHARE_TARGET_USER_NOT_FOUND when
        no source knows it), so the serialization of the response reuses the result.
        """
        if entry.get("user_class") == cs.USER_CLASS_ANY:
            return cs.ANYONE_TO_USER
        target: User = self._resolve_share_target(entry["uid"])
        if target.user_class != cs.USER_CLASS_USER:
            # Reject before any sogo6_acl write: an unknown uid must never be granted rights.
            raise RequestException(error=ERROR_SHARE_TARGET_USER_NOT_FOUND)
        return target.uid

    def _resolve_share_target(self, to_user: str) -> User:
        """Look up an ACL to_user in the user sources, memoized for the whole request.

        The returned User carries its user_class: USER when a user source knows it, ANON otherwise.
        """
        target: User | None = self._share_targets.get(to_user)
        if target is None:
            target = User(uid=to_user)
            self._user_source_module.get_contact_info_for_user(self.user, target)
            # source_id is only set by the user source when the uid was found.
            target.user_class = cs.USER_CLASS_USER if target.source_id else cs.USER_CLASS_ANON
            self._share_targets[to_user] = target
        return target

    def _grant_folder_subs_keys(self, users: Iterable[dict[str, Any]], key: str) -> None:
        """Subscribe the share targets the owner asked to subscribe (``"subscribe": true``).

        A share only offers the address book: the recipient subscribes on their own through
        PUT /shared-addressbooks/{key} ({"subscribe": 1}). The owner may still force it
        per user, as SOGo's "subscribe user" does - but never for the "anyone" pseudo-user (it has no
        folders, and subscribing a whole domain is not the owner's call), nor for rights without can_view.
        The subscription starts with the book's current name, which each subscriber may then rename;
        an existing subscription is left untouched so its display toggle and personal name are kept.
        """
        targets: list[str] = [
            user["uid"] for user in users
            if user["subscribe"] and user["uid"] != cs.ANYONE_TO_USER and ShareContact.grants_view(user["rights"])
        ]
        if not targets:
            return
        name: str = self.module.get_addressbook(self.user, key).addressbook.name
        for target_uid in targets:
            self._user_module.add_folder_key(target_uid, "ADDRESSBOOKS", key, owner_key="SUBS", keep_existing=True,
                                             value={"display": True, "name": name})

    def _remove_folder_subs_keys(self, uids: Iterable[str], key: str) -> None:
        """Unsubscribe the given users from an address book they lost access to (folders.ADDRESSBOOKS.SUBS).

        Best-effort: the share is already gone, and a subscription without its share grants nothing.
        The "anyone" pseudo-user has no folders, and a user who never logged in has no profile yet.
        """
        for uid in uids:
            if uid == cs.ANYONE_TO_USER:
                continue
            try:
                self._user_module.remove_folder_key(uid, "ADDRESSBOOKS", key, owner_key="SUBS")
            except RequestException as ex:
                logger_api.warning("Could not unsubscribe user %s from address book %s: %s", uid, key, ex)

    def _serialize_share_entries(self, entries: list[AclEntry]) -> list[dict[str, Any]]:
        """Resolve each ACL entry's to_user into the API's ContactShareUserSchema shape.

        A to_user not known by any user source is still returned (user_class ANON) so the caller
        can see the raw grant instead of silently losing it.
        """
        result: list[dict[str, Any]] = []
        for entry in entries:
            if entry.to_user == cs.ANYONE_TO_USER:
                result.append({"c_email": "", "uid": "", "user_class": cs.USER_CLASS_ANY, "rights": entry.rights})
                continue
            target: User = self._resolve_share_target(entry.to_user)
            result.append({
                "c_email": target.uid, #TODO provisoire pour l'UI, target.mail if not target.anonymous else "", #TODO : return empty string for unknown users?
                "uid": entry.to_user,
                "user_class": target.user_class,
                "rights": entry.rights,
            })
        return result

    #
    # Contacts
    #
    def get_contacts(
        self, key: str | None, collection_param: CollectionPaginateArgs, search: str | None = None,
        categories: list[str] | None = None,
    ) -> CustomPaginateResponse:
        """List contacts, optionally scoped to one address book, with search, labels, sort and pagination.

        Pagination, sort field and sort direction come from collection_param; the total count is
        surfaced through the X-Pagination header (built by the pagination decorator) rather than the
        response body. ``search`` is a separate full-text query argument.

        When scoped to one address book, the response also carries ``rights``: what the current user
        may do on that book (see ModuleContact.get_addressbook_rights).

        :param key: Address book key, or None to span all the user's books.
        :param collection_param: Parsed pagination and sort arguments from the request.
        :param search: Optional full-text query.
        :param categories: Optional labels: a contact is kept when it carries at least one of them.
            A directory (global) address book has no label, so nothing matches.
        :return: A tuple (total_count, API response dict, status code).
        """
        try:
            #Check if the key is a user source
            gab = self._user_source_module.get_user_source_by_uid(key)
            if gab:
                if categories is not None:
                    return 0, *create_api_base_response({"contacts": []})
                total, results = self._user_source_module.search_for_one_us(key, "", self.user, collection_param.page_size, collection_param.first_item)
                return total, *create_api_base_response({"contacts": results})

            order: Order = Order.DESC if collection_param.sort_order == "desc" else Order.ASC
            contacts, total = self.module.get_contacts(
                self.user,
                addressbook_key=key,
                search=search,
                offset=collection_param.first_item,
                limit=collection_param.page_size,
                sort_by=collection_param.sort_by,
                order=order,
                categories=categories,
            )
            serialized: list[dict[str, Any]] = self._contacts_serializer.serialize(contacts)
            data: dict[str, Any] = {"contacts": serialized}
            if key is not None:
                data["rights"] = self.module.get_addressbook_rights(self.user, key)
            return total, *create_api_base_response(data)
        except RequestException as ex:
            logger_api.error("get_contacts failed for user %s book %s: %s", self.user.uid, key, ex)
            return 0, *create_api_base_response(None, ex.error)

    def autocomplete(self, query: str, entry_type: str | None = None) -> tuple[dict[str, Any], int]:
        """Return lightweight recipient suggestions (contacts one per email, plus distribution lists).

        Below the domain's autocompletion minimum length the result is an empty list rather than an
        error (standard autocomplete behaviour). The search spans all the user's address books (and
        the directory once ContactSourceDirectory is wired); contacts, lists and global address books are each capped at
        the domain's SOGO_D_AUTOCOMPLETION_LIMIT. A list surfaces as a suggestion carrying its member_count instead
        of an email address.

        :param query: Partial name or email typed by the user.
        :param entry_type: None for everything, "user" to leave the directory resources out, "resource" for the
            directory resources only (see _resource_suggestions).
        :return: API envelope with a ``suggestions`` list, plus HTTP status code.
        """
        try:
            if len(query.strip()) < self._user_module_settings.SOGO_D_AUTOCOMPLETION_MIN_LEN:
                return create_api_base_response({"suggestions": []})

            limit: int = self._user_module_settings.SOGO_D_AUTOCOMPLETION_LIMIT
            if entry_type == "resource":
                return create_api_base_response({"suggestions": self._resource_suggestions(query, limit)})

            #Personnal AddressBooks (owned + subscribed shared ones)
            contacts, _ = self.module.get_contacts(self.user, search=query, limit=limit, resolve_images=False)
            lists = self.module.search_all_lists(self.user, search=query, limit=limit)

            #Global AddressBooks
            module_us = ModuleUserSource.init_from_domain_settings(self._user_domain_settings)
            gab = module_us.search_for_all_us(search=query, user=self.user, limit=limit,
                                              exclude_resources=entry_type == "user")
            
            suggestions: list[dict[str, Any]] = (
                self._gab_autocomplete_serializer.serialize(gab)
                + self._autocomplete_serializer.serialize(contacts)
                + self._list_autocomplete_serializer.serialize(lists)
            )
            return create_api_base_response({"suggestions": suggestions})
        except RequestException as ex:
            logger_api.error("autocomplete failed for user %s: %s", self.user.uid, ex)
            return create_api_base_response(None, ex.error)

    def gab_autocomplete(self, query: str, entry_type: str | None = None) -> tuple[dict[str, Any], int]:
        """Return lightweight suggestions from the directory only (the user sources), for sharing and subscribing.

        Below the domain's autocompletion minimum length the result is an empty list rather than an
        error (standard autocomplete behaviour). Capped at the domain's SOGO_D_AUTOCOMPLETION_LIMIT.

        :param query: Partial name or email typed by the user.
        :param entry_type: None for everything, "user" to leave the resources out, "resource" for the resources
            only (see _resource_suggestions).
        :return: API envelope with a ``suggestions`` list, plus HTTP status code.
        """
        try:
            if len(query.strip()) < self._user_module_settings.SOGO_D_AUTOCOMPLETION_MIN_LEN:
                return create_api_base_response({"suggestions": []})

            limit: int = self._user_module_settings.SOGO_D_AUTOCOMPLETION_LIMIT
            if entry_type == "resource":
                return create_api_base_response({"suggestions": self._resource_suggestions(query, limit)})

            #Global AddressBooks
            module_us = ModuleUserSource.init_from_domain_settings(self._user_domain_settings)
            gab = module_us.search_for_all_us(search=query, user=self.user, limit=limit,
                                              exclude_resources=entry_type == "user")

            suggestions: list[dict[str, Any]] = (
                self._gab_autocomplete_serializer.serialize(gab)
            )
            return create_api_base_response({"suggestions": suggestions})
        except RequestException as ex:
            logger_api.error("autocomplete failed for user %s: %s", self.user.uid, ex)
            return create_api_base_response(None, ex.error)

    def _resource_suggestions(self, query: str, limit: int) -> list[dict[str, Any]]:
        """Suggestions of the directory resources (rooms, equipment...) for type=resource: the search of
        GET /shared-addressbooks/resources (US_RESOURCE_SEARCH fields, address book visibility), sorted by name,
        each with its ``resource`` details. No personal contacts, no lists.

        :param query: Partial name or email typed by the user.
        :param limit: Maximum number of suggestions.
        :return: The suggestions.
        """
        resources: list[dict] = self._user_source_module.search_resources(query.strip(), self.user, limit=limit)
        resources.sort(key=lambda r: (str(r["name"]).casefold(), str(r["email"]).casefold()))
        return self._gab_autocomplete_serializer.serialize_resources(resources)

    def get_contact(self, addressbook_key: str, key: str) -> tuple[dict[str, Any], int]:
        """Get a single contact by key within an address book."""
        try:
            #Check if the key is a user source
            gab = self._user_source_module.get_user_source_by_uid(addressbook_key)
            if gab:
                ret = self._user_source_module.search_for_one_user_in_one_us(self.user, addressbook_key, key)
                return create_api_base_response(ret)
            contact: CardContact = self.module.get_contact(self.user, addressbook_key, key)
            return create_api_base_response(self._contact_serializer.serialize(contact))
        except RequestException as ex:
            logger_api.error("get_contact failed for user %s contact %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def create_contact(self, addressbook_key: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Create a new contact in the given address book."""
        try:
            contact: CardContact = self._contact_deserializer.deserialize(body)
            created: CardContact = self.module.create_contact(self.user, addressbook_key, contact)
            return create_api_base_response(self._contact_serializer.serialize(created), code=201)
        except RequestException as ex:
            logger_api.error("create_contact failed for user %s book %s: %s", self.user.uid, addressbook_key, ex)
            return create_api_base_response(None, ex.error)
        except (ValueError, KeyError) as exc:
            logger_api.error("Failed to parse contact body for user %s book %s: %s", self.user.uid, addressbook_key, exc)
            return create_api_base_response(None, ERROR_CONTACT_JSON_PARSE_FAILED)

    def patch_contact(self, addressbook_key: str, key: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Apply partial updates to a contact within an address book."""
        try:
            existing: CardContact = self.module.get_contact(self.user, addressbook_key, key)
            contact_update: CardContact = self._contact_deserializer.deserialize_with_update(existing, body)
            updated: CardContact = self.module.update_contact(self.user, addressbook_key, key, contact_update)
            return create_api_base_response(self._contact_serializer.serialize(updated))
        except RequestException as ex:
            logger_api.error("patch_contact failed for user %s contact %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)
        except (ValueError, KeyError) as exc:
            logger_api.error("Failed to parse patch body for user %s contact %s: %s", self.user.uid, key, exc)
            return create_api_base_response(None, ERROR_CONTACT_JSON_PARSE_FAILED)

    def delete_contact(self, addressbook_key: str, key: str) -> tuple[dict[str, Any], int]:
        """Delete a contact within an address book."""
        try:
            self.module.delete_contact(self.user, addressbook_key, key)
            return create_api_base_response(None)
        except RequestException as ex:
            logger_api.error("delete_contact failed for user %s contact %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    #
    # Distribution lists
    #
    def get_lists(
        self, addressbook_key: str, collection_param: CollectionPaginateArgs, search: str | None = None,
    ) -> CustomPaginateResponse:
        """List the distribution lists of an address book, with search, sort and pagination.

        Lists are book-scoped (unlike the transverse contact listing). Pagination and sort come from
        collection_param; the total count is surfaced through the X-Pagination header.

        :param addressbook_key: Address book key holding the lists.
        :param collection_param: Parsed pagination and sort arguments from the request.
        :param search: Optional name filter.
        :return: A tuple (total_count, API response dict, status code).
        """
        try:
            gab = self._user_source_module.get_user_source_by_uid(addressbook_key)
            if gab:
                return 0, *create_api_base_response({"contacts": []})
            order: Order = Order.DESC if collection_param.sort_order == "desc" else Order.ASC
            lists, total = self.module.get_all_lists(
                self.user,
                addressbook_key,
                search=search,
                offset=collection_param.first_item,
                limit=collection_param.page_size,
                sort_by=collection_param.sort_by,
                order=order,
            )
            serialized: list[dict[str, Any]] = self._lists_serializer.serialize(lists)
            return total, *create_api_base_response({"lists": serialized})
        except RequestException as ex:
            logger_api.error("get_lists failed for user %s book %s: %s", self.user.uid, addressbook_key, ex)
            return 0, *create_api_base_response(None, ex.error)

    def get_list(self, addressbook_key: str, key: str) -> tuple[dict[str, Any], int]:
        """Get a single distribution list by key within an address book."""
        try:
            card_list: CardList = self.module.get_list(self.user, addressbook_key, key)
            return create_api_base_response(self._list_serializer.serialize(card_list))
        except RequestException as ex:
            logger_api.error("get_list failed for user %s list %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def create_list(self, addressbook_key: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Create a new distribution list in the given address book."""
        try:
            card_list: CardList = self._list_deserializer.deserialize(body)
            created: CardList = self.module.create_list(self.user, addressbook_key, card_list)
            return create_api_base_response(self._list_serializer.serialize(created), code=201)
        except RequestException as ex:
            logger_api.error("create_list failed for user %s book %s: %s", self.user.uid, addressbook_key, ex)
            return create_api_base_response(None, ex.error)
        except (ValueError, KeyError) as exc:
            logger_api.error("Failed to parse list body for user %s book %s: %s", self.user.uid, addressbook_key, exc)
            return create_api_base_response(None, ERROR_CONTACT_JSON_PARSE_FAILED)

    def patch_list(self, addressbook_key: str, key: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Apply partial updates to a distribution list within an address book."""
        try:
            existing: CardList = self.module.get_list(self.user, addressbook_key, key)
            list_update: CardList = self._list_deserializer.deserialize_with_update(existing, body)
            updated: CardList = self.module.update_list(self.user, addressbook_key, key, list_update)
            return create_api_base_response(self._list_serializer.serialize(updated))
        except RequestException as ex:
            logger_api.error("patch_list failed for user %s list %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)
        except (ValueError, KeyError) as exc:
            logger_api.error("Failed to parse patch body for user %s list %s: %s", self.user.uid, key, exc)
            return create_api_base_response(None, ERROR_CONTACT_JSON_PARSE_FAILED)

    def delete_list(self, addressbook_key: str, key: str) -> tuple[dict[str, Any], int]:
        """Delete a distribution list within an address book."""
        try:
            self.module.delete_list(self.user, addressbook_key, key)
            return create_api_base_response(None)
        except RequestException as ex:
            logger_api.error("delete_list failed for user %s list %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    #
    # Import / export (async: enqueue an Agent job, return 202 {job_id})
    #
    def import_addressbook(self, document: str, fmt: str) -> tuple[dict[str, Any], int]:
        """Enqueue an import of a document as a NEW address book and return its ``job_id`` (202).

        The caller polls ``GET /jobs/<job_id>`` until SUCCESS; the import counters plus the created
        book key/name are then in the job result.

        :param document: The decoded upload content.
        :param fmt: Source format ('json' / 'vcard3' / 'vcard4' / 'ldif'), validated by the route schema.
        """
        return self._enqueue_import(ContactJobKind.ADDRESSBOOK, None, document, fmt)

    def import_contact(self, key: str, document: str, fmt: str) -> tuple[dict[str, Any], int]:
        """Enqueue an import of contacts into an existing book and return its ``job_id`` (202)."""
        return self._enqueue_import(ContactJobKind.CONTACT, key, document, fmt)

    def import_list(self, key: str, document: str, fmt: str) -> tuple[dict[str, Any], int]:
        """Enqueue an import of distribution lists into an existing book and return its ``job_id`` (202)."""
        return self._enqueue_import(ContactJobKind.LIST, key, document, fmt)

    def _enqueue_import(
        self, kind: ContactJobKind, addressbook_key: str | None, document: str, fmt: str,
    ) -> tuple[dict[str, Any], int]:
        """Offload the document and enqueue an import job; shared by the three import endpoints."""
        try:
            job_id: str = self.module.enqueue_import(
                self.user, kind, addressbook_key, document, fmt,
            )
            return create_api_base_response({"job_id": job_id}, code=202)
        except RequestException as ex:
            logger_api.error("enqueue_import (%s) failed for user %s: %s", kind, self.user.uid, ex)
            return create_api_base_response(None, ex.error)

    #
    # Export (async)
    #
    def export_addressbook(self, key: str, accept: str) -> tuple[dict[str, Any], int]:
        """Enqueue an export of a whole address book and return its ``job_id`` (202).

        The serialization is negotiated from the Accept header at enqueue time (the worker has no
        HTTP context); the caller fetches the document from ``GET /jobs/<job_id>/result``.
        """
        return self._enqueue_export(ContactJobKind.ADDRESSBOOK, key, None, accept)

    def export_contact(self, addressbook_key: str, key: str, accept: str) -> tuple[dict[str, Any], int]:
        """Enqueue an export of a single contact and return its ``job_id`` (202)."""
        return self._enqueue_export(ContactJobKind.CONTACT, addressbook_key, key, accept)

    def export_list(self, addressbook_key: str, key: str, accept: str) -> tuple[dict[str, Any], int]:
        """Enqueue an export of a single distribution list and return its ``job_id`` (202)."""
        return self._enqueue_export(ContactJobKind.LIST, addressbook_key, key, accept)

    def _enqueue_export(
        self, kind: ContactJobKind, addressbook_key: str, item_key: str | None, accept: str,
    ) -> tuple[dict[str, Any], int]:
        """Resolve the export format from Accept and enqueue an export job; shared by the three endpoints."""
        try:
            export_format: ContactExportFormat | None = self._negotiate_export_format(accept)
            if export_format is None:
                return create_api_base_response(None, ERROR_CONTACT_EXPORT_FORMAT_UNSUPPORTED)
            job_id: str = self.module.enqueue_export(
                self.user, kind, addressbook_key, item_key, export_format.name,
            )
            return create_api_base_response({"job_id": job_id}, code=202)
        except RequestException as ex:
            logger_api.error("enqueue_export (%s) failed for user %s key %s: %s",
                             kind, self.user.uid, addressbook_key, ex)
            return create_api_base_response(None, ex.error)

    @staticmethod
    def _negotiate_export_format(accept: str) -> ContactExportFormat | None:
        """Resolve the export format from an Accept header value.

        Empty or wildcard accepts default to vCard 3.0 - the only dialect Apple / Google / Outlook all
        import reliably (vCard 4.0 imports blank in Apple Contacts). application/json selects JSON,
        text/ldif selects LDIF; a text/vcard accept yields 4.0 only when it carries version=4, else 3.0.
        Any other explicit type yields None so the caller answers 406.
        """
        value: str = accept.lower()
        if not value or "*/*" in value:
            return ContactExportFormat.VCARD3
        if "application/json" in value:
            return ContactExportFormat.JSON
        if "text/ldif" in value:
            return ContactExportFormat.LDIF
        if "text/vcard" in value or "text/x-vcard" in value:
            return ContactExportFormat.VCARD4 if "version=4" in value else ContactExportFormat.VCARD3
        return None
