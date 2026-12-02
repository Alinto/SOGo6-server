from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ExpandProperty:
    """A property asked by an expand-property report (RFC 3253 section 3.8): its name in Clark notation and, for a
    property holding hrefs, the properties asked of the resources they name, an empty tuple to answer the hrefs."""

    name: str
    properties: tuple[ExpandProperty, ...] = ()
