from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AutodiscoverRequest:
    """Request of a client discovering the mail servers of an address (Autodiscover POX): the address, and the schema of
    the response it accepts."""

    address: str
    response_schema: str
