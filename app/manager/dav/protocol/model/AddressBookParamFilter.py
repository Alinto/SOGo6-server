from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavTextMatch import DavTextMatch


@dataclass(frozen=True)
class AddressBookParamFilter:
    """A param-filter of a prop-filter (RFC 6352 section 10.5.2): a property matches when it has the parameter of this
    name, whose value matches ``text_match`` when there is one, or when it does not have it and ``is_not_defined``."""

    name: str
    is_not_defined: bool = False
    text_match: DavTextMatch | None = None
