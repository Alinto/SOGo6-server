from __future__ import annotations

from dataclasses import dataclass

from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavPrivilege import DavPrivilege
from app.manager.dav.protocol.model.DavRefusedFilter import DavRefusedFilter


@dataclass(frozen=True)
class DavError:
    """Body of an error response (RFC 4918 section 16): the precondition or postcondition the request failed.

    ``condition`` is the name of the element of the condition, as DAV:propfind-finite-depth. ``refused_filter`` is the
    filter of a report that failed it, if any. ``href`` and ``privilege`` are the resource and the privilege lacking of
    DAV:need-privileges.
    """

    condition: DavName
    refused_filter: DavRefusedFilter | None = None
    href: DavHref | None = None
    privilege: DavPrivilege | None = None
