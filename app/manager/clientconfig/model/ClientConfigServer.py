from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.manager.clientconfig.model.enums.ClientConfigSecurity import ClientConfigSecurity


@dataclass(frozen=True)
class ClientConfigServer:
    """Mail server as a client reaches it. ``username`` is the login of the user, None when it is the address the user
    types (a configuration discovered from an address)."""

    host: str
    port: int
    security: ClientConfigSecurity
    username: str | None
