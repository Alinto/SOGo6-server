from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DavPropertyUpdate:
    """Instruction of a PROPPATCH on one property: set it, or remove it (RFC 4918 sections 14.23 and 14.26).

    ``name`` is the name of the property in Clark notation. The value set is the text of the property, ``text``, and
    the names of the elements it holds, ``elements``, as the CALDAV:opaque of CALDAV:schedule-calendar-transp.
    """

    name: str
    remove: bool = False
    text: str = ""
    elements: tuple[str, ...] = ()
