from __future__ import annotations  # pylint: disable=duplicate-code

from typing import TYPE_CHECKING

from flask import g, request
from flask.views import MethodView
from flask.typing import ResponseReturnValue
from flask_smorest import Blueprint

from app.config.settings.DomainSettings import UserModuleSettings
from app.interface.contact.InterfaceApiContactBase import InterfaceApiContactBase
from app.interface.contact.InterfaceApiContactAddressBook import InterfaceApiContactAddressBook
from app.interface.contact.InterfaceApiContactAutocomplete import InterfaceApiContactAutocomplete
from app.interface.contact.InterfaceApiContactContact import InterfaceApiContactContact
from app.interface.contact.InterfaceApiContactExportImport import InterfaceApiContactExportImport
from app.interface.contact.InterfaceApiContactList import InterfaceApiContactList
from app.module.contact.ContactConst import IMPORT_MAX_BYTES
from app.module.contact.source.ContactSourceDb import LIST_SORTABLE_COLUMNS, SORTABLE_COLUMNS
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.api.paginate_sort_filter import collection_paginate, CustomPaginateResponse
from app.utils.api.module_access import is_module_disabled
from app.utils.api.share import is_export_forbidden, is_export_request, is_share_any_auth_forbidden
from app.utils.api.view_attribute import view_interface_class
from app.utils.errors import (
    ERROR_MODULE_DISABLED,
    ERROR_CONTACT_EXPORT_DISABLED,
    ERROR_CONTACT_IMPORT_NO_FILE,
    ERROR_CONTACT_IMPORT_TOO_LARGE,
    ERROR_CONTACT_SHARING_DISABLED,
    ERROR_SHARE_ANY_AUTH_DISABLED,
)
from app.utils.logger.logger import logger_api
from .schemas.addressbook import (
    AddressBookCreateSchema,
    AddressBookUpdateSchema,
    AddressBookListResponseSchema,
    AddressBookResponseSchema,
    ContactImportQueryArgsSchema,
    ContactImportUploadSchema,
    ContactJobResponseSchema,
    ContactSharePatchSchema,
    ContactSharePutSchema,
    ContactSharePostSchema,
    ContactShareResponseSchema,
    SharedAddressBookListResponseSchema,
    SharedAddressBookResponseSchema,
    SharedAddressBookSubscribeSchema,
    SharedAddressBookUserListResponseSchema,
    ResourceListResponseSchema,
)
from .schemas.contact import (
    ContactCreateSchema,
    ContactPatchSchema,
    ContactListResponseSchema,
    ContactResponseSchema,
    ContactSearchQueryArgsSchema,
    ContactAutocompleteQueryArgsSchema,
    ContactAutocompleteResponseSchema,
    SharedAddressBookQueryArgsSchema,
    ResourceSearchQueryArgsSchema,
)
from .schemas.list import (
    ListCreateSchema,
    ListPatchSchema,
    ListCollectionResponseSchema,
    ListResponseSchema,
    ListSearchQueryArgsSchema,
)

if TYPE_CHECKING:
    from werkzeug.datastructures import FileStorage
    from app.utils.api.paginate_sort_filter import CollectionPaginateArgs

# collection_paginate types sort_value_set as a mutable set; SORTABLE_COLUMNS stays the immutable
# source of truth in the source layer and is exposed here as a plain set for the decorator.
_SORT_VALUES: set[str] = set(SORTABLE_COLUMNS)
_LIST_SORT_VALUES: set[str] = set(LIST_SORTABLE_COLUMNS)

# OpenAPI for the export routes: the export runs asynchronously (202 + job_id), but the serialization
# is still content-negotiated from the Accept header at enqueue time - declared here so Swagger shows it.
# The serialized document is fetched from GET /jobs/<job_id>/result once the job succeeds.
_EXPORT_OPENAPI: dict = {
    "parameters": [{
        "in": "header", "name": "Accept", "required": False,
        "description": "Export serialization: 'text/vcard; version=3.0' (default, widest client support), "
                       "'text/vcard; version=4.0', 'text/ldif' or 'application/json'. An unsupported type returns 406.",
        "schema": {"type": "string", "enum": [
            "text/vcard; version=4.0", "text/vcard; version=3.0", "text/ldif", "application/json"]},
    }],
    "responses": {"406": {"description": "The requested export format is not supported (ERROR_CONTACT_EXPORT_FORMAT_UNSUPPORTED)."}},
}

blp = Blueprint("Contact", __name__, url_prefix="")


@blp.before_request
def init_contact_config() -> ResponseReturnValue | None:  # pylint: disable=missing-function-docstring
    if is_module_disabled("contact"):
        return create_api_base_response(None, ERROR_MODULE_DISABLED)

    if request.path.endswith("/share"):
        user_domain_settings: dict = g.user_domain_settings
        user_module_settings: dict = user_domain_settings.get(UserModuleSettings.subparent, {})
        if "contact" in user_module_settings.get("SOGO_D_FOLDER_DISABLE_SHARING", []):
            logger_api.debug("Access denied for %s: contact sharing is disabled", request.path)
            return create_api_base_response(None, ERROR_CONTACT_SHARING_DISABLED)

    if is_export_request() and is_export_forbidden("contact"):
        logger_api.debug("Access denied for %s: address book export is disabled", request.path)
        return create_api_base_response(None, ERROR_CONTACT_EXPORT_DISABLED)

    # The view names the interface of its sub-domain
    g.inter = view_interface_class(InterfaceApiContactBase)(
        process_setting=g.process_settings,
        user_domain_settings=g.user_domain_settings,
        user=g.user,
    )
    return None


@blp.route("/addressbooks")
class ApiAddressBookList(MethodView):
    """API to list and create address books."""
    interface_class: type[InterfaceApiContactBase] = InterfaceApiContactAddressBook

    @blp.response(200, AddressBookListResponseSchema)
    def get(self) -> ResponseReturnValue:
        """List all address books for the current user."""
        logger_api.debug("GET /addressbooks user=%s", g.user.uid)
        interface: InterfaceApiContactAddressBook = g.inter
        return interface.get_all_addressbooks()

    @blp.arguments(AddressBookCreateSchema)
    @blp.response(201, AddressBookResponseSchema)
    def post(self, body: dict) -> ResponseReturnValue:
        """Create a new address book."""
        logger_api.debug("POST /addressbooks user=%s body=%s", g.user.uid, body)
        interface: InterfaceApiContactAddressBook = g.inter
        return interface.create_addressbook(body)


@blp.route("/addressbooks/<string:key>")
class ApiAddressBookDetail(MethodView):
    """API to retrieve, update and delete a single address book."""
    interface_class: type[InterfaceApiContactBase] = InterfaceApiContactAddressBook

    @blp.response(200, AddressBookResponseSchema)
    def get(self, key: str) -> ResponseReturnValue:
        """Get an address book by its key."""
        logger_api.debug("GET /addressbooks/%s user=%s", key, g.user.uid)
        interface: InterfaceApiContactAddressBook = g.inter
        return interface.get_addressbook(key)

    @blp.arguments(AddressBookUpdateSchema)
    @blp.response(200, AddressBookResponseSchema)
    def patch(self, body: dict, key: str) -> ResponseReturnValue:
        """Update an address book."""
        logger_api.debug("PATCH /addressbooks/%s user=%s body=%s", key, g.user.uid, body)
        interface: InterfaceApiContactAddressBook = g.inter
        return interface.update_addressbook(key, body)

    @blp.response(200, AddressBookResponseSchema)
    def delete(self, key: str) -> ResponseReturnValue:
        """Delete an address book and all its contacts."""
        logger_api.debug("DELETE /addressbooks/%s user=%s", key, g.user.uid)
        interface: InterfaceApiContactAddressBook = g.inter
        return interface.delete_addressbook(key)


@blp.route("/addressbooks/<string:key>/share")
class ApiAddressBookShare(MethodView):
    """API to manage address book sharing and user permissions."""
    interface_class: type[InterfaceApiContactBase] = InterfaceApiContactAddressBook

    @blp.response(200, ContactShareResponseSchema, example=ContactShareResponseSchema.example())
    def get(self, key: str) -> ResponseReturnValue:
        """Get all user permissions for an address book."""
        logger_api.debug("GET /addressbooks/%s/share user=%s", key, g.user.uid)
        interface: InterfaceApiContactAddressBook = g.inter
        return interface.get_addressbook_share(key)

    @blp.arguments(ContactSharePatchSchema(many=True), example=ContactSharePatchSchema.example())  # type: ignore [arg-type]
    @blp.response(200, ContactShareResponseSchema, example=ContactShareResponseSchema.example())
    def patch(self, body: list[dict], key: str) -> ResponseReturnValue:
        """Partially update user permissions for an address book.

        Only the users specified in the request body are modified.
        Other existing permissions remain unchanged.
        """
        logger_api.debug("PATCH /addressbooks/%s/share user=%s body=%s", key, g.user.uid, body)
        if is_share_any_auth_forbidden("contact", body):
            return create_api_base_response(None, ERROR_SHARE_ANY_AUTH_DISABLED)
        interface: InterfaceApiContactAddressBook = g.inter
        return interface.patch_addressbook_share(key, body)

    @blp.arguments(ContactSharePutSchema(many=True), example=ContactSharePutSchema.example())  # type: ignore [arg-type]
    @blp.response(200, ContactShareResponseSchema, example=ContactShareResponseSchema.example())
    def put(self, body: list[dict], key: str) -> ResponseReturnValue:
        """Replace all user permissions for an address book.

        All existing permissions are replaced by the users specified in the request body.
        """
        logger_api.debug("PUT /addressbooks/%s/share user=%s body=%s", key, g.user.uid, body)
        if is_share_any_auth_forbidden("contact", body):
            return create_api_base_response(None, ERROR_SHARE_ANY_AUTH_DISABLED)
        interface: InterfaceApiContactAddressBook = g.inter
        return interface.put_addressbook_share(key, body)

    @blp.arguments(ContactSharePostSchema(many=True), example=ContactSharePostSchema.example())  # type: ignore [arg-type]
    @blp.response(200, ContactShareResponseSchema, example=ContactShareResponseSchema.example())
    def post(self, body: list[dict], key: str) -> ResponseReturnValue:
        """Grant full permissions to one or several users."""
        logger_api.debug("POST /addressbooks/%s/share user=%s body=%s", key, g.user.uid, body)
        if is_share_any_auth_forbidden("contact", body):
            return create_api_base_response(None, ERROR_SHARE_ANY_AUTH_DISABLED)
        interface: InterfaceApiContactAddressBook = g.inter
        return interface.post_addressbook_share(key, body)


@blp.route("/shared-addressbooks/users")
class ApiSharedAddressBookUserList(MethodView):
    """API to discover the users sharing address books with the current user.

    Sharing an address book only offers it: it shows in GET /addressbooks (and in the transverse
    contact search and autocompletion) once the recipient subscribes.
    """
    interface_class: type[InterfaceApiContactBase] = InterfaceApiContactAddressBook

    @blp.response(200, SharedAddressBookUserListResponseSchema)
    @blp.arguments(SharedAddressBookQueryArgsSchema, location="query", arg_name="query_args")
    @collection_paginate(blp, can_sort=False, can_filter=False)
    def get(self, query_args: dict, collection_param: CollectionPaginateArgs) -> CustomPaginateResponse:
        """List the users sharing at least one address book with the user by name.

        The users sharing with "anyone" only are not listed: find the person in the address book, then list
        their folders with GET on the owner (below).

        Each user carries ``mail`` and ``username``: the owner's complete name from the user source.

        Query parameters:
        - ``search``: optional, case-insensitive substring matched against ``mail`` or ``username``
          (minimum 2 non-whitespace characters, otherwise 422).
        - ``page`` (default 1) / ``page_size`` (default 20, max 100): pagination.

        Users are ordered by ``username``, then ``mail``. The total number of matching users is
        returned in the ``X-Pagination`` response header, not in the body.
        """
        logger_api.debug("GET /shared-addressbooks/users user=%s args=%s params=%s", g.user.uid, query_args, collection_param)
        interface: InterfaceApiContactAddressBook = g.inter
        return interface.get_shared_addressbook_users(collection_param, search=query_args.get("search"))


@blp.route("/shared-addressbooks/resources")
class ApiResourceSearch(MethodView):
    """API to search the resources (rooms, equipment...) that can be invited to an event."""

    interface_class: type[InterfaceApiContactBase] = InterfaceApiContactAutocomplete

    @blp.response(200, ResourceListResponseSchema)
    @blp.arguments(ResourceSearchQueryArgsSchema, location="query", arg_name="query_args")
    @collection_paginate(blp, can_sort=False, can_filter=False)
    def get(self, query_args: dict, collection_param: CollectionPaginateArgs) -> CustomPaginateResponse:
        """Search the resources of the user sources of the domain (US_HAS_RESOURCE), never the users.

        The address book search (GET /contacts/autocomplete...) is unchanged; this one feeds the resource
        field of the event form, shown when ``ui.HAS_RESOURCES`` of GET /profile is true. The fields searched
        are the user source's US_RESOURCE_SEARCH (uid, name and address when not set). Each resource carries
        ``name``, ``email`` (to invite), ``description`` (US_RESOURCE_EXTRA_INFO), ``kind`` and ``max_bookings``.

        Query parameters:
        - ``search``: required, case-insensitive substring (minimum 2 non-whitespace characters, otherwise 422).
          There is no listing of every resource (an administrator lists them with GET /calendar/resources of the admin API).
        - ``page`` (default 1) / ``page_size`` (default 20, max 100): pagination.

        Resources are ordered by ``name``, then ``email``. The total number of matching resources is
        returned in the ``X-Pagination`` response header, not in the body.
        """
        logger_api.debug("GET /shared-addressbooks/resources user=%s args=%s params=%s", g.user.uid, query_args, collection_param)
        interface: InterfaceApiContactAutocomplete = g.inter
        return interface.search_resources(collection_param, search=query_args["search"])


@blp.route("/shared-addressbooks/<string:key>")
class ApiSharedAddressBookSubscribe(MethodView):
    """API to list the address books a user shares with the current user, and to subscribe to or unsubscribe from one.

    The path parameter is the owner's mail on GET, the address book key on PUT.
    """
    interface_class: type[InterfaceApiContactBase] = InterfaceApiContactAddressBook

    @blp.response(200, SharedAddressBookListResponseSchema)
    def get(self, key: str) -> ResponseReturnValue:
        """List the address books the user ``key`` (owner's uid as the directory gives it, matched exactly) shares with the user, and whether they subscribed.

        Shared by name, or with "anyone" when the user finds the owner in the address book and the owner's domain
        allows sharing with anyone (SOGO_D_FOLDER_DISABLE_SHARING, SOGO_D_FOLDER_DISABLE_SHARING_ANY_AUTH).

        Each address book carries ``username``: the owner's complete name from the user source.
        Address books are ordered by ``name``; the list is not paginated.
        """
        logger_api.debug("GET /shared-addressbooks/%s user=%s", key, g.user.uid)
        interface: InterfaceApiContactAddressBook = g.inter
        return interface.get_shared_addressbooks_of(key)

    @blp.arguments(SharedAddressBookSubscribeSchema, example=SharedAddressBookSubscribeSchema.example())
    @blp.response(200, SharedAddressBookResponseSchema)
    def put(self, body: dict, key: str) -> ResponseReturnValue:
        """Subscribe to (``subscribe: 1``) or unsubscribe from (``subscribe: 0``) a shared address book.

        Subscribing requires can_view on the address book. Unsubscribing leaves the owner's share
        untouched. Both are idempotent.
        """
        logger_api.debug("PUT /shared-addressbooks/%s user=%s body=%s", key, g.user.uid, body)
        interface: InterfaceApiContactAddressBook = g.inter
        return interface.set_addressbook_subscription(key, body)


@blp.route("/addressbooks/<string:key>/contacts")
class ApiAddressBookContactList(MethodView):
    """API to list (paginated) and create contacts within one address book."""
    interface_class: type[InterfaceApiContactBase] = InterfaceApiContactContact

    @blp.response(200, ContactListResponseSchema)
    @blp.arguments(ContactSearchQueryArgsSchema, location="query", arg_name="query_args")
    @collection_paginate(blp, sort_value_set=_SORT_VALUES, can_filter=False)
    def get(self, query_args: dict, collection_param: CollectionPaginateArgs, key: str) -> CustomPaginateResponse:
        """List the contacts of an address book, with search, sort and pagination."""
        logger_api.debug("GET /addressbooks/%s/contacts user=%s params=%s", key, g.user.uid, collection_param)
        interface: InterfaceApiContactContact = g.inter
        return interface.get_contacts(key, collection_param, search=query_args.get("search"))

    @blp.arguments(ContactCreateSchema)
    @blp.response(201, ContactResponseSchema)
    def post(self, body: dict, key: str) -> ResponseReturnValue:
        """Create a new contact in the address book."""
        logger_api.debug("POST /addressbooks/%s/contacts user=%s", key, g.user.uid)
        interface: InterfaceApiContactContact = g.inter
        return interface.create_contact(key, body)


@blp.route("/contacts")
class ApiContactList(MethodView):
    """API to list (paginated) contacts across all the user's address books."""
    interface_class: type[InterfaceApiContactBase] = InterfaceApiContactContact

    @blp.response(200, ContactListResponseSchema)
    @blp.arguments(ContactSearchQueryArgsSchema, location="query", arg_name="query_args")
    @collection_paginate(blp, sort_value_set=_SORT_VALUES, can_filter=False)
    def get(self, query_args: dict, collection_param: CollectionPaginateArgs) -> CustomPaginateResponse:
        """List contacts across every address book, with search, sort and pagination.

        Returns the contacts of all the address books the current user can access (owned and shared),
        each one carrying its ``addressbook_key``. To restrict the list to a single address book, use
        ``GET /addressbooks/{key}/contacts``.

        Query parameters:
        - ``search``: optional full-text query (minimum 2 non-whitespace characters, otherwise 422).
        - ``sort_by``: ``display_name`` (default), ``last_name``, ``first_name``, ``organization``,
          ``created_at`` or ``updated_at``. An unknown value falls back to ``display_name``.
        - ``sort_order``: ``asc`` (default) or ``desc``.
        - ``page`` (default 1) / ``page_size`` (default 20, max 100): pagination.

        The total number of matching contacts is returned in the ``X-Pagination`` response header,
        not in the body. The response body holds the current page under ``data.contacts``.
        """
        logger_api.debug("GET /contacts user=%s params=%s", g.user.uid, collection_param)
        interface: InterfaceApiContactContact = g.inter
        return interface.get_contacts(None, collection_param, search=query_args.get("search"))


@blp.route("/contacts/autocomplete")
class ApiContactAutocomplete(MethodView):
    """Recipient autocompletion: lightweight {name, email} suggestions across the user's contacts."""
    interface_class: type[InterfaceApiContactBase] = InterfaceApiContactAutocomplete

    @blp.response(200, ContactAutocompleteResponseSchema)
    @blp.arguments(ContactAutocompleteQueryArgsSchema, location="query", arg_name="query_args")
    def get(self, query_args: dict) -> ResponseReturnValue:
        """Suggest recipients (contacts and distribution lists) for a partially typed name or email.

        Meant for the recipient field of a mail composer. The search spans all the address books of the
        current user and returns lightweight suggestions, not full contact cards:
        - ``type = "contact"``: one suggestion per email address of a matching contact (``name``,
          ``email``, ``contact_key`` and the ``address_book`` it belongs to).
        - ``type = "list"``: a matching distribution list, with ``list_key``, ``member_count`` and its
          resolved ``members`` (``name`` + ``email``) instead of a single ``email``.

        Contacts and lists are each capped to a fixed number of results. When ``q`` is shorter than the
        domain's minimum autocompletion length (``SOGO_D_AUTOCOMPLETION_MIN_LEN``), the endpoint returns
        an empty ``suggestions`` list rather than an error. The ``q`` parameter is required (422 if missing).

        Optional ``type`` (422 for another value):
        - omitted: everything above, the directory users and resources included;
        - ``user``: the directory resources left out (participants of an event);
        - ``resource``: the directory resources only, as GET /shared-addressbooks/resources finds them (no personal
          contacts, no lists), each with ``resource`` (``description``, ``kind``, ``max_bookings``).
        """
        logger_api.debug("GET /contacts/autocomplete user=%s q=%s type=%s", g.user.uid, query_args.get("q"), query_args.get("type"))
        interface: InterfaceApiContactAutocomplete = g.inter
        return interface.autocomplete(query_args["q"], query_args.get("type"))

@blp.route("/contacts/gab/autocomplete")
class ApiContactGABAutocomplete(MethodView):
    """Recipient autocompletion: lightweight {name, email} suggestions across the user's contacts."""
    interface_class: type[InterfaceApiContactBase] = InterfaceApiContactAutocomplete

    @blp.response(200, ContactAutocompleteResponseSchema)
    @blp.arguments(ContactAutocompleteQueryArgsSchema, location="query", arg_name="query_args")
    def get(self, query_args: dict) -> ResponseReturnValue:
        """Suggest the people and resources of the directory (user sources only) for the ``q`` query string.

        Same suggestions as GET /contacts/autocomplete for the directory, same ``type`` parameter: omitted for
        everything, ``user`` without the resources, ``resource`` for the resources only.
        """
        logger_api.debug("GET /contacts/gab/autocomplete user=%s q=%s type=%s", g.user.uid, query_args.get("q"), query_args.get("type"))
        interface: InterfaceApiContactAutocomplete = g.inter
        return interface.gab_autocomplete(query_args["q"], query_args.get("type"))

@blp.route("/addressbooks/<string:key>/contacts/<string:contact_key>")
class ApiContactDetail(MethodView):
    """API to retrieve, update and delete a single contact within an address book."""
    interface_class: type[InterfaceApiContactBase] = InterfaceApiContactContact

    @blp.response(200, ContactResponseSchema)
    def get(self, key: str, contact_key: str) -> ResponseReturnValue:
        """Get a contact by its key within the address book."""
        logger_api.debug("GET /addressbooks/%s/contacts/%s user=%s", key, contact_key, g.user.uid)
        interface: InterfaceApiContactContact = g.inter
        return interface.get_contact(key, contact_key)

    @blp.arguments(ContactPatchSchema)
    @blp.response(200, ContactResponseSchema)
    def patch(self, body: dict, key: str, contact_key: str) -> ResponseReturnValue:
        """Apply partial updates to a contact."""
        logger_api.debug("PATCH /addressbooks/%s/contacts/%s user=%s", key, contact_key, g.user.uid)
        interface: InterfaceApiContactContact = g.inter
        return interface.patch_contact(key, contact_key, body)

    @blp.response(200, ContactResponseSchema)
    def delete(self, key: str, contact_key: str) -> ResponseReturnValue:
        """Delete a contact."""
        logger_api.debug("DELETE /addressbooks/%s/contacts/%s user=%s", key, contact_key, g.user.uid)
        interface: InterfaceApiContactContact = g.inter
        return interface.delete_contact(key, contact_key)


@blp.route("/addressbooks/<string:key>/lists")
class ApiListCollection(MethodView):
    """API to list (paginated) and create distribution lists within one address book."""
    interface_class: type[InterfaceApiContactBase] = InterfaceApiContactList

    @blp.response(200, ListCollectionResponseSchema)
    @blp.arguments(ListSearchQueryArgsSchema, location="query", arg_name="query_args")
    @collection_paginate(blp, sort_value_set=_LIST_SORT_VALUES, can_filter=False)
    def get(self, query_args: dict, collection_param: CollectionPaginateArgs, key: str) -> CustomPaginateResponse:
        """List the distribution lists of an address book, with search, sort and pagination."""
        logger_api.debug("GET /addressbooks/%s/lists user=%s params=%s", key, g.user.uid, collection_param)
        interface: InterfaceApiContactList = g.inter
        return interface.get_lists(key, collection_param, search=query_args.get("search"))

    @blp.arguments(ListCreateSchema)
    @blp.response(201, ListResponseSchema)
    def post(self, body: dict, key: str) -> ResponseReturnValue:
        """Create a new distribution list in the address book."""
        logger_api.debug("POST /addressbooks/%s/lists user=%s", key, g.user.uid)
        interface: InterfaceApiContactList = g.inter
        return interface.create_list(key, body)


@blp.route("/addressbooks/<string:key>/lists/<string:list_key>")
class ApiListDetail(MethodView):
    """API to retrieve, update and delete a single distribution list within an address book."""
    interface_class: type[InterfaceApiContactBase] = InterfaceApiContactList

    @blp.response(200, ListResponseSchema)
    def get(self, key: str, list_key: str) -> ResponseReturnValue:
        """Get a distribution list by its key within the address book."""
        logger_api.debug("GET /addressbooks/%s/lists/%s user=%s", key, list_key, g.user.uid)
        interface: InterfaceApiContactList = g.inter
        return interface.get_list(key, list_key)

    @blp.arguments(ListPatchSchema)
    @blp.response(200, ListResponseSchema)
    def patch(self, body: dict, key: str, list_key: str) -> ResponseReturnValue:
        """Apply partial updates to a distribution list."""
        logger_api.debug("PATCH /addressbooks/%s/lists/%s user=%s", key, list_key, g.user.uid)
        interface: InterfaceApiContactList = g.inter
        return interface.patch_list(key, list_key, body)

    @blp.response(200, ListResponseSchema)
    def delete(self, key: str, list_key: str) -> ResponseReturnValue:
        """Delete a distribution list."""
        logger_api.debug("DELETE /addressbooks/%s/lists/%s user=%s", key, list_key, g.user.uid)
        interface: InterfaceApiContactList = g.inter
        return interface.delete_list(key, list_key)


#
# Import (grouped together in Swagger, followed by the symmetric export block)
#
def _read_import_upload(files: dict) -> str | tuple[dict, int]:
    """Read and decode the uploaded import ``file`` part.

    Shared by the three import routes: returns the decoded document on success, or an error envelope
    tuple when no file is present or the payload exceeds IMPORT_MAX_BYTES (the caller forwards it).
    """
    upload: FileStorage | None = files.get("file")
    if upload is None:
        return create_api_base_response(None, ERROR_CONTACT_IMPORT_NO_FILE)
    raw: bytes = upload.stream.read()
    if len(raw) > IMPORT_MAX_BYTES:
        return create_api_base_response(None, ERROR_CONTACT_IMPORT_TOO_LARGE)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


@blp.route("/addressbooks/import")
class ApiAddressBookImport(MethodView):
    """API to import a document as a NEW address book (created server-side) holding its contacts and lists."""
    interface_class: type[InterfaceApiContactBase] = InterfaceApiContactExportImport

    accepted_content_types: set[str] = {"multipart/form-data"}

    @blp.arguments(ContactImportUploadSchema, location="files")
    @blp.arguments(ContactImportQueryArgsSchema, location="query", arg_name="query_args")
    @blp.response(202, ContactJobResponseSchema)
    def post(self, files: dict, query_args: dict) -> ResponseReturnValue:
        """Enqueue an import of the uploaded document as a new address book (returns a job_id)."""
        logger_api.debug("POST /addressbooks/import user=%s format=%s", g.user.uid, query_args.get("format"))
        document = _read_import_upload(files)
        if not isinstance(document, str):
            return document
        interface: InterfaceApiContactExportImport = g.inter
        return interface.import_addressbook(document, query_args["format"])


@blp.route("/addressbooks/<string:key>/contacts/import")
class ApiContactImport(MethodView):
    """API to import contacts from a document into an existing address book (upsert by uid)."""
    interface_class: type[InterfaceApiContactBase] = InterfaceApiContactExportImport

    accepted_content_types: set[str] = {"multipart/form-data"}

    @blp.arguments(ContactImportUploadSchema, location="files")
    @blp.arguments(ContactImportQueryArgsSchema, location="query", arg_name="query_args")
    @blp.response(202, ContactJobResponseSchema)
    def post(self, files: dict, query_args: dict, key: str) -> ResponseReturnValue:
        """Enqueue an import of the uploaded contacts into the address book (returns a job_id)."""
        logger_api.debug("POST /addressbooks/%s/contacts/import user=%s format=%s",
                         key, g.user.uid, query_args.get("format"))
        document = _read_import_upload(files)
        if not isinstance(document, str):
            return document
        interface: InterfaceApiContactExportImport = g.inter
        return interface.import_contact(key, document, query_args["format"])


@blp.route("/addressbooks/<string:key>/lists/import")
class ApiListImport(MethodView):
    """API to import distribution lists from a document into an existing address book (upsert by uid)."""
    interface_class: type[InterfaceApiContactBase] = InterfaceApiContactExportImport

    accepted_content_types: set[str] = {"multipart/form-data"}

    @blp.arguments(ContactImportUploadSchema, location="files")
    @blp.arguments(ContactImportQueryArgsSchema, location="query", arg_name="query_args")
    @blp.response(202, ContactJobResponseSchema)
    def post(self, files: dict, query_args: dict, key: str) -> ResponseReturnValue:
        """Enqueue an import of the uploaded distribution lists into the address book (returns a job_id)."""
        logger_api.debug("POST /addressbooks/%s/lists/import user=%s format=%s",
                         key, g.user.uid, query_args.get("format"))
        document = _read_import_upload(files)
        if not isinstance(document, str):
            return document
        interface: InterfaceApiContactExportImport = g.inter
        return interface.import_list(key, document, query_args["format"])


#
# Export (mirrors the import block above)
#
@blp.route("/addressbooks/<string:key>/export")
class ApiAddressBookExport(MethodView):
    """API to export a whole address book (contacts and lists) as vCard, LDIF or JSON."""
    interface_class: type[InterfaceApiContactBase] = InterfaceApiContactExportImport

    @blp.doc(**_EXPORT_OPENAPI)
    @blp.response(202, ContactJobResponseSchema)
    def get(self, key: str) -> ResponseReturnValue:
        """Enqueue a whole-book export; the serialization is negotiated from the Accept header (returns a job_id)."""
        logger_api.debug("GET /addressbooks/%s/export user=%s accept=%s",
                         key, g.user.uid, request.headers.get("Accept"))
        interface: InterfaceApiContactExportImport = g.inter
        return interface.export_addressbook(key, request.headers.get("Accept", ""))


@blp.route("/addressbooks/<string:key>/contacts/<string:contact_key>/export")
class ApiContactExport(MethodView):
    """API to export a single contact as vCard, LDIF or JSON."""
    interface_class: type[InterfaceApiContactBase] = InterfaceApiContactExportImport

    @blp.doc(**_EXPORT_OPENAPI)
    @blp.response(202, ContactJobResponseSchema)
    def get(self, key: str, contact_key: str) -> ResponseReturnValue:
        """Enqueue a single-contact export; the serialization is negotiated from the Accept header (returns a job_id)."""
        logger_api.debug("GET /addressbooks/%s/contacts/%s/export user=%s",
                         key, contact_key, g.user.uid)
        interface: InterfaceApiContactExportImport = g.inter
        return interface.export_contact(key, contact_key, request.headers.get("Accept", ""))


@blp.route("/addressbooks/<string:key>/lists/<string:list_key>/export")
class ApiListExport(MethodView):
    """API to export a single distribution list as a vCard group card, LDIF groupOfNames or JSON."""
    interface_class: type[InterfaceApiContactBase] = InterfaceApiContactExportImport

    @blp.doc(**_EXPORT_OPENAPI)
    @blp.response(202, ContactJobResponseSchema)
    def get(self, key: str, list_key: str) -> ResponseReturnValue:
        """Enqueue a single-list export; the serialization is negotiated from the Accept header (returns a job_id)."""
        logger_api.debug("GET /addressbooks/%s/lists/%s/export user=%s", key, list_key, g.user.uid)
        interface: InterfaceApiContactExportImport = g.inter
        return interface.export_list(key, list_key, request.headers.get("Accept", ""))
