from __future__ import annotations

from dataclasses import dataclass, field

from app.manager.dav.protocol.model.AddressDataRequest import AddressDataRequest
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavReportRequest import DavReportRequest
from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest


@dataclass(frozen=True)
class AddressBookMultigetRequest(DavReportRequest):
    """An addressbook-multiget report (RFC 6352 section 8.7): the properties asked, as in a PROPFIND, for each address
    object named by its href, in the order of the request, and the vCard asked by its address-data."""

    propfind: PropfindRequest
    hrefs: tuple[DavHref, ...]
    address_data: AddressDataRequest = field(default_factory=AddressDataRequest)
