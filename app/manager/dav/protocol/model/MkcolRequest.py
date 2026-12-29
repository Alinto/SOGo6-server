from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass, field

from app.manager.dav.protocol.model.DavProps import DavProps

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavName import DavName
    from app.utils.errors import E


@dataclass(frozen=True)
class MkcolRequest:
    """Body of a MKCALENDAR request (RFC 4791 section 5.3.1) or of an extended MKCOL request (RFC 5689 section 3): the
    types of the collection to create, the properties it sets, and the properties whose value it holds is not one of
    theirs, by name with their error. The types are the ones of its resourcetype property, or the ones of the method
    without it."""

    resource_types: frozenset[DavName]
    props: DavProps = field(default_factory=DavProps)
    refused: dict[DavName, E] = field(default_factory=dict)
