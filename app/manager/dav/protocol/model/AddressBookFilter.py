from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from app.manager.dav.protocol.model.enums.DavFilterTest import DavFilterTest

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.AddressBookPropFilter import AddressBookPropFilter


@dataclass(frozen=True)
class AddressBookFilter:
    """Filter of an addressbook-query report (RFC 6352 section 10.5): the address objects meeting any or all of its
    prop filters, as ``test`` says; every object without prop filter."""

    test: DavFilterTest = DavFilterTest.ANYOF
    prop_filters: tuple[AddressBookPropFilter, ...] = field(default_factory=tuple)
