from __future__ import annotations

from dataclasses import dataclass, field

from app.manager.dav.protocol.model.AddressBookFilter import AddressBookFilter
from app.manager.dav.protocol.model.AddressDataRequest import AddressDataRequest
from app.manager.dav.protocol.model.DavQueryRequest import DavQueryRequest


@dataclass(frozen=True)
class AddressBookQueryRequest(DavQueryRequest):
    """An addressbook-query report (RFC 6352 section 8.6): the properties asked, as in a PROPFIND, for each address
    object its filter selects, the vCard asked by its address-data, and ``limit``, the number of objects the client
    asks at most (nresults, section 10.6.1), None without limit."""

    addressbook_filter: AddressBookFilter
    address_data: AddressDataRequest = field(default_factory=AddressDataRequest)
    limit: int | None = None
