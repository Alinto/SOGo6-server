from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavPrivilege import DavPrivilege


@dataclass(frozen=True)
class DavSupportedPrivilege:
    """A privilege of a supported-privilege-set, with the privileges it aggregates (RFC 3744 section 5.3).

    ``privilege`` is the privilege defined. ``description`` is the text
    shown to the user, in English (see DAV_DESCRIPTION_LANGUAGE). An ``abstract`` privilege cannot be granted alone.
    """

    privilege: DavPrivilege
    description: str
    abstract: bool = False
    contained: tuple[DavSupportedPrivilege, ...] = ()
