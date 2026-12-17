from .format.vcard.VcardConst import VCARD_VERSION_4

# Default vCard VERSION (RFC 6350 §6.7.9) applied when a contact does not carry one.
DEFAULT_VCARD_VERSION: str = VCARD_VERSION_4

# Fallback formatted name (vCard FN) used when a contact has neither a structured name,
# an organization nor a nickname to derive a display name from.
DEFAULT_DISPLAY_NAME: str = "Unnamed Contact"

# Name given to the personal address book provisioned for a user at first login.
DEFAULT_ADDRESSBOOK_NAME: str = "Personal contacts"

# Extension of the name of a contact or a list in its address book, after its UID when no client named it
CONTACT_OBJECT_EXTENSION: str = ".vcf"
# Prefix of the key of the lock of a contact or a list, followed by its key (see CacheLock): the writes of a DAV client
# checking its entity tag hold it.
CONTACT_LOCK_PREFIX: str = "contact_lock:"
# Entries of a directory read at most when it is listed whole, and the number of seconds the revision given to a
# directory lasts: a directory keeps none, its entries are read again once this time is over
DIRECTORY_LISTING_LIMIT: int = 1000
DIRECTORY_REVISION_SECONDS: int = 3600
# Size of the vCard of a contact or a list at most, its photos inlined: a photo of FILE_MAX_SIZE_KB in base64 and the
# rest of the card
MAX_CONTACT_VCARD_BYTES: int = 4 * 1024 * 1024
# Lengths of the UID of a contact or a list and of its names (display name, first and last names, organization, name of
# a list), as their columns hold them (see tables.py)
MAX_CONTACT_UID_LENGTH: int = 512
MAX_CONTACT_NAME_LENGTH: int = 255
# Length of the name of a contact or a list, as its column holds it (see tables.py): a UID of 512 characters at most
# followed by its extension
MAX_CONTACT_OBJECT_NAME_LENGTH: int = 516
# Names of contacts or lists read at most by one query (RepositoryContact, RepositoryContactList), more being read by
# batches of this size
VALUES_PER_READ: int = 200

# Maximum size of an inline file embedded in a contact (e.g. a photo), in kilobytes. The file layer
# rejects a larger inline payload when saved, before it is offloaded to storage.
FILE_MAX_SIZE_KB: int = 2048

# Maximum size of an uploaded address book import document (vCard / LDIF), in bytes. The whole request
# is also capped at the WSGI layer; this bounds the in-memory parse of one import.
IMPORT_MAX_BYTES: int = 10 * 1024 * 1024

# Display-name prefix for the address book created by a whole-book import (no name in the document).
IMPORT_BOOK_NAME_PREFIX: str = "Import"

# Media types accepted for an inline contact file. The real type is sniffed from the bytes by the
# file layer, so a payload whose content is not one of these is rejected when saved. SVG is
# intentionally excluded: it is a script-bearing document and a stored-XSS vector when a client
# renders the file as anything other than an <img> source.
ALLOWED_FILE_MIME_TYPES: frozenset[str] = frozenset({
    "image/jpeg", "image/png", "image/gif", "image/webp", "image/bmp", "image/tiff",
})
