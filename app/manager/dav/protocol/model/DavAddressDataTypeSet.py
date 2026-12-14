from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DavAddressDataTypeSet:
    """Value of the supported-address-data property (RFC 6352 section 6.2.2): the versions of vCard an address book
    reads and answers, all of the text/vcard media type."""

    versions: tuple[str, ...]
