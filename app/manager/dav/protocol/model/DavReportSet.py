from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DavReportSet:
    """Value of the supported-report-set property (RFC 3253 section 3.1.5).

    ``reports`` holds the names, in Clark notation, of the reports served on the resource, as
    "{urn:ietf:params:xml:ns:caldav}calendar-multiget".
    """

    reports: tuple[str, ...]
