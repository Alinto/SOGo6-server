from __future__ import annotations

from typing import Any

from marshmallow import Schema, ValidationError, fields, validate

from app.api.v1.contact.schemas.components import (
    AddressBookRefSchema,
    ContactAddressSchema,
    ContactEmailSchema,
    ContactImppSchema,
    ContactPhoneSchema,
    ContactUrlSchema,
)
from app.api.v1.contact.schemas.addressbook import ContactShareRightsSchema
from app.module.contact.ContactConst import MAX_CONTACT_CATEGORIES, MAX_CONTACT_CATEGORY_LENGTH
from app.module.contact.model.enums.CardKind import CardKind
from app.utils.api.ApiBaseResponse import ApiBaseResponse
from app.utils.api.labels import LabelListField

_KIND_VALUES = [k.value for k in CardKind]



def _contact_labels(**kwargs: Any) -> LabelListField:
    """Labels of a contact (vCard CATEGORIES), normalized on load: see LabelListField."""
    return LabelListField(max_length=MAX_CONTACT_CATEGORY_LENGTH, max_count=MAX_CONTACT_CATEGORIES,
                          item_name="A contact", **kwargs)

_SEARCH_MAX_LENGTH = 200


def validate_search(value: str | None) -> None:
    """Reject a too-short search query (less than 2 non-whitespace characters)."""
    if value is not None and len(value.strip()) < 2:
        raise ValidationError("Search query must contain at least 2 non-whitespace characters.")


class ContactWriteSchema(Schema):
    """Shared writable fields for creating or patching a contact (all optional).

    vCard requires a formatted name (FN); when display_name is omitted the server derives it from
    the structured name, organization or nickname. Identity (uid, key) and server-managed fields
    (rev, timestamps) are never accepted from the request body.
    """

    display_name  = fields.String(allow_none=True, metadata={"description": "Formatted name (vCard FN).", "example": "John Doe"})
    first_name    = fields.String(allow_none=True)
    last_name     = fields.String(allow_none=True)
    middle_name   = fields.String(allow_none=True)
    prefix        = fields.String(allow_none=True, metadata={"description": "Honorific prefix (e.g. Dr)."})
    suffix        = fields.String(allow_none=True, metadata={"description": "Honorific suffix (e.g. Jr)."})
    nickname      = fields.String(allow_none=True)
    kind          = fields.String(load_default=CardKind.INDIVIDUAL.value, validate=validate.OneOf(_KIND_VALUES))
    organization  = fields.String(allow_none=True)
    department    = fields.String(allow_none=True)
    job_title     = fields.String(allow_none=True)
    role          = fields.String(allow_none=True)
    emails        = fields.List(fields.Nested(ContactEmailSchema), load_default=list)
    phones        = fields.List(fields.Nested(ContactPhoneSchema), load_default=list)
    addresses     = fields.List(fields.Nested(ContactAddressSchema), load_default=list)
    urls          = fields.List(fields.Nested(ContactUrlSchema), load_default=list)
    impp          = fields.List(fields.Nested(ContactImppSchema), load_default=list)
    photos        = fields.List(fields.String(), load_default=list, metadata={"description": "Photo URIs."})
    categories    = _contact_labels(load_default=list, metadata={"example": ["CONTACT_FRIEND"]})
    birthday      = fields.String(allow_none=True, metadata={"description": "Date YYYY-MM-DD, or year-less --MM-DD."})
    anniversary   = fields.String(allow_none=True, metadata={"description": "Date YYYY-MM-DD, or year-less --MM-DD."})
    geo           = fields.String(allow_none=True, metadata={"description": "geo:lat,lon."})
    note          = fields.String(allow_none=True)
    public_key    = fields.String(allow_none=True, metadata={"description": "Public key URI."})
    sound         = fields.String(allow_none=True)
    timezone      = fields.String(allow_none=True)
    extra_properties = fields.Dict(keys=fields.String(), values=fields.String(), load_default=dict)


class ContactCreateSchema(ContactWriteSchema):
    """Request body for creating a contact."""


class ContactPatchSchema(ContactWriteSchema):
    """Request body for patching a contact (only the provided fields are modified).

    Unlike the create schema, the multi-valued fields carry NO load_default: an absent field must
    stay absent in the loaded body so the partial merge leaves the stored value untouched. With a
    load_default Marshmallow would inject an empty list/dict for an omitted field and the merge would
    wipe the existing emails/phones/etc.
    """

    kind             = fields.String(validate=validate.OneOf(_KIND_VALUES))
    emails           = fields.List(fields.Nested(ContactEmailSchema))
    phones           = fields.List(fields.Nested(ContactPhoneSchema))
    addresses        = fields.List(fields.Nested(ContactAddressSchema))
    urls             = fields.List(fields.Nested(ContactUrlSchema))
    impp             = fields.List(fields.Nested(ContactImppSchema))
    photos           = fields.List(fields.String())
    categories       = _contact_labels()
    extra_properties = fields.Dict(keys=fields.String(), values=fields.String())


class ContactSchema(Schema):
    """Representation of a contact in API responses (vCard, RFC 6350)."""

    key            = fields.String()
    addressbook_key = fields.String(allow_none=True)
    uid            = fields.String(allow_none=True)
    version        = fields.String()
    kind           = fields.String()
    display_name   = fields.String(allow_none=True)
    first_name     = fields.String(allow_none=True)
    last_name      = fields.String(allow_none=True)
    middle_name    = fields.String(allow_none=True)
    prefix         = fields.String(allow_none=True)
    suffix         = fields.String(allow_none=True)
    nickname       = fields.String(allow_none=True)
    organization   = fields.String(allow_none=True)
    department     = fields.String(allow_none=True)
    job_title      = fields.String(allow_none=True)
    role           = fields.String(allow_none=True)
    emails         = fields.List(fields.Nested(ContactEmailSchema))
    phones         = fields.List(fields.Nested(ContactPhoneSchema))
    addresses      = fields.List(fields.Nested(ContactAddressSchema))
    urls           = fields.List(fields.Nested(ContactUrlSchema))
    impp           = fields.List(fields.Nested(ContactImppSchema))
    photos         = fields.List(fields.String())
    categories     = fields.List(fields.String())
    birthday       = fields.String(allow_none=True)
    anniversary    = fields.String(allow_none=True)
    geo            = fields.String(allow_none=True)
    note           = fields.String(allow_none=True)
    public_key     = fields.String(allow_none=True)
    sound          = fields.String(allow_none=True)
    timezone       = fields.String(allow_none=True)
    extra_properties = fields.Dict(keys=fields.String(), values=fields.String())
    import_format  = fields.String(metadata={"description": "Format the contact was imported from (read-only)."})
    rev            = fields.String(allow_none=True)
    created_at     = fields.String(allow_none=True)
    updated_at     = fields.String(allow_none=True)


class ContactSearchQueryArgsSchema(Schema):
    """Query string for the contact list endpoints (search only; pagination is handled separately)."""

    search = fields.String(load_default=None, allow_none=True, validate=validate_search,
                           metadata={
                               "description": "Full-text query matched against the contact fields "
                                              "(min 2 non-whitespace characters). Omit to list everything.",
                               "example": "doe"})
    categories = fields.List(
        fields.String(validate=validate.Length(min=1, max=MAX_CONTACT_CATEGORY_LENGTH)),
        load_default=None,
        validate=validate.Length(max=MAX_CONTACT_CATEGORIES),
        metadata={"description": "Labels to filter on (repeat the parameter: "
                                 "?categories=CONTACT_FRIEND&categories=Perso). A contact is kept when it has at "
                                 "least one of them, compared without case. A directory (global) address book has no "
                                 "label: nothing matches."},
    )


class SharedAddressBookQueryArgsSchema(Schema):
    """Query string for GET /shared-addressbooks/users."""

    search = fields.String(load_default=None, allow_none=True,
                           validate=[validate.Length(max=_SEARCH_MAX_LENGTH), validate_search],
                           metadata={"description": "Case-insensitive substring matched against the owner mail and the owner "
                                                    "username (min 2 non-whitespace characters). Omit to list everything.",
                                     "example": "doe"})


class ResourceSearchQueryArgsSchema(Schema):
    """Query string for GET /shared-addressbooks/resources: the search is required, as in the autocomplete, so a
    request never reads every resource of the directory."""

    search = fields.String(required=True,
                           validate=[validate.Length(max=_SEARCH_MAX_LENGTH), validate_search],
                           metadata={"description": "Case-insensitive substring matched against the US_RESOURCE_SEARCH fields "
                                                    "of the resources (min 2 non-whitespace characters).",
                                     "example": "room"})


class ContactListDataSchema(Schema):
    """Data payload for the contact list response. The total count is in the X-Pagination header."""

    contacts = fields.List(fields.Nested(ContactSchema))
    rights = fields.Nested(ContactShareRightsSchema, metadata={
        "description": "Current user's permissions on the address book. Only present when listing a single address book."})


class ContactListResponseSchema(ApiBaseResponse):
    """Response schema for a paginated list of contacts."""

    data = fields.Nested(ContactListDataSchema, allow_none=True)


class ContactResponseSchema(ApiBaseResponse):
    """Response schema for a single contact."""

    data = fields.Nested(ContactSchema, allow_none=True)


#: Values of the ``type`` query parameter of the autocompletion endpoints
AUTOCOMPLETE_TYPES: tuple[str, ...] = ("user", "resource")


class ContactAutocompleteQueryArgsSchema(Schema):
    """Query string for the recipient autocompletion endpoint."""

    q = fields.String(required=True, metadata={
        "description": "Partial name or email typed by the user. Shorter than the domain minimum "
                       "autocompletion length returns an empty suggestion list.",
        "example": "john"})
    type = fields.String(load_default=None, validate=validate.OneOf(AUTOCOMPLETE_TYPES), metadata={
        "description": "Entries to suggest from the directory: 'user' the users only (no resources), 'resource' "
                       "the resources only (rooms, equipment...: no personal contacts, no lists). Omitted: everything.",
        "example": "user"})


class SuggestionMemberSchema(Schema):
    """A resolved member of a distribution-list suggestion (recipient name + email)."""

    contact_key = fields.String(allow_none=True)
    name        = fields.String(allow_none=True)
    email       = fields.String(allow_none=True)


class SuggestionResourceSchema(Schema):
    """Details of a resource suggestion, as GET /shared-addressbooks/resources gives them."""

    description  = fields.String(metadata={"description": "US_RESOURCE_EXTRA_INFO, empty if not set."})
    kind         = fields.String(metadata={"description": "US_FIELD_KIND, empty if not set."})
    max_bookings = fields.Integer(metadata={"description": "0: no limit, N: at most N simultaneous bookings, "
                                                          "-1: one at a time but it can be forced."})


class ContactSuggestionSchema(Schema):
    """A single recipient suggestion: a contact email or a distribution list.

    type discriminates the two: a "contact" carries an email (one suggestion per address), a "list"
    carries list_key, member_count and the full list of its members (each name + email) instead of
    an email. contact_key/list_key and address_book are nullable - future sources (the directory,
    collected mail addresses) may not map to a stored object or a real address book.
    """

    type         = fields.String(metadata={"description": "Suggestion kind: 'contact' or 'list'."})
    name         = fields.String(allow_none=True)
    email        = fields.String(allow_none=True)
    contact_key  = fields.String(allow_none=True)
    list_key     = fields.String(allow_none=True)
    member_count = fields.Integer(allow_none=True, metadata={"description": "Number of members (lists only)."})
    members      = fields.List(fields.Nested(SuggestionMemberSchema), allow_none=True,
                               metadata={"description": "Resolved members of the list (lists only)."})
    address_book = fields.Nested(AddressBookRefSchema, allow_none=True)
    resource     = fields.Nested(SuggestionResourceSchema, allow_none=True,
                                 metadata={"description": "Resource details, with type=resource only."})


class ContactAutocompleteDataSchema(Schema):
    """Data payload for the autocompletion response."""

    suggestions = fields.List(fields.Nested(ContactSuggestionSchema))


class ContactAutocompleteResponseSchema(ApiBaseResponse):
    """Response schema for recipient autocompletion."""

    data = fields.Nested(ContactAutocompleteDataSchema, allow_none=True)
