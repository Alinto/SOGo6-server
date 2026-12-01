from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DavRefusedFilter:
    """Filter of a report that is not supported, named in the response (RFC 4791 section 7.8): its element, in Clark
    notation, as "{urn:ietf:params:xml:ns:caldav}prop-filter", and what it filters, as "SUMMARY"."""

    element: str
    name: str
