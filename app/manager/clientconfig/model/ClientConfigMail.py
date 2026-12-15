from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.manager.clientconfig.model.ClientConfigServer import ClientConfigServer


@dataclass(frozen=True)
class ClientConfigMail:
    """Mail account of a configuration: the IMAP server it reads from, the submission server it sends with."""

    incoming: ClientConfigServer
    outgoing: ClientConfigServer
