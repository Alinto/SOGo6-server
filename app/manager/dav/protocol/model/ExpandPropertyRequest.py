from __future__ import annotations

from dataclasses import dataclass

from app.manager.dav.protocol.model.DavReportRequest import DavReportRequest
from app.manager.dav.protocol.model.ExpandProperty import ExpandProperty


@dataclass(frozen=True)
class ExpandPropertyRequest(DavReportRequest):
    """An expand-property report (RFC 3253 section 3.8): the properties asked of the resource of the path."""

    properties: tuple[ExpandProperty, ...]
