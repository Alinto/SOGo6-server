from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DavName:
    """Name of an XML element of the protocols, a property, a resource type, a report, a privilege or a condition:
    its namespace, as "DAV:", and its local name, as "displayname". ``namespace`` is empty for an element without
    namespace."""

    namespace: str
    name: str

    @property
    def clark(self) -> str:
        """Return the name in the Clark notation of ElementTree, "{namespace}name", or the local name without
        namespace."""
        return f"{{{self.namespace}}}{self.name}" if self.namespace else self.name
