from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from app.manager.dav.protocol.model.enums.DavFilterTest import DavFilterTest

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.AddressBookParamFilter import AddressBookParamFilter
    from app.manager.dav.protocol.model.DavTextMatch import DavTextMatch


@dataclass(frozen=True)
class AddressBookPropFilter:
    """A prop-filter of an address book report (RFC 6352 section 10.5.1): an address object matches when it has a
    property of this name meeting the text matches and param filters, any or all of them as ``test`` says, or when it
    has none and ``is_not_defined``. A name without group matches the property in any group, a name with a group
    ("item1.TEL") only in this group."""

    name: str
    test: DavFilterTest = DavFilterTest.ANYOF
    is_not_defined: bool = False
    text_matches: tuple[DavTextMatch, ...] = field(default_factory=tuple)
    param_filters: tuple[AddressBookParamFilter, ...] = field(default_factory=tuple)
