from __future__ import annotations

from dataclasses import dataclass, field
from http import HTTPStatus

from app.manager.dav.protocol.model.DavComponentSet import DavComponentSet
from app.manager.dav.protocol.model.DavExpandedHrefs import DavExpandedHrefs
from app.manager.dav.protocol.model.DavHrefs import DavHrefs
from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.manager.dav.protocol.model.DavReportSet import DavReportSet
from app.manager.dav.protocol.model.DavResourceType import DavResourceType
from app.manager.dav.protocol.model.DavScheduleTransp import DavScheduleTransp
from app.manager.dav.protocol.model.DavSupportedPrivilegeSet import DavSupportedPrivilegeSet

# Value of a property: the text of a text property, or a value written as child elements
DavPropValue = (
    str
    | DavHrefs
    | DavExpandedHrefs
    | DavResourceType
    | DavComponentSet
    | DavPrivilegeSet
    | DavSupportedPrivilegeSet
    | DavReportSet
    | DavScheduleTransp
)


@dataclass(frozen=True)
class DavPropResponse:
    """Properties of one resource in a multistatus response (RFC 4918 section 9.1).

    ``href`` is the path of the resource, not percent-encoded. ``found`` maps the names, in Clark notation,
    of the properties answered 200 to their value. ``missing`` holds the names of the asked properties the
    resource does not have, answered 404. ``failed`` maps the names of the properties a PROPPATCH did not write to
    their status: the reason of a property refused, 424 for the ones not written because of it (RFC 4918 section
    9.2.1). ``status`` answers the resource as a whole, without properties: 404 for an href of a report naming no
    resource (RFC 4791 section 7.9).
    """

    href: str
    found: dict[str, DavPropValue] = field(default_factory=dict)
    missing: tuple[str, ...] = ()
    failed: dict[str, HTTPStatus] = field(default_factory=dict)
    status: HTTPStatus | None = None
