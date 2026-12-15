from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.utils.serializer.Serializer import Serializer

if TYPE_CHECKING:
    from app.manager.clientconfig.model.ClientConfig import ClientConfig
    from app.manager.clientconfig.model.ClientConfigDav import ClientConfigDav
    from app.manager.clientconfig.model.ClientConfigServer import ClientConfigServer


class ClientConfigSerializerDict(Serializer["ClientConfig", dict]):
    """Serialize a configuration to the parameters a user types in a client that configures nothing by itself: the
    IMAP and submission servers, and the URL of the principal of the CalDAV and CardDAV accounts, None for an account
    the configuration does not have."""

    def serialize(self, data: ClientConfig) -> dict[str, Any]:
        return {
            "mail": (
                None
                if data.mail is None
                else {
                    "imap": self._server(data.mail.incoming, data.address),
                    "smtp": self._server(data.mail.outgoing, data.address),
                }
            ),
            "caldav": self._dav(data.caldav),
            "carddav": self._dav(data.carddav),
        }

    @staticmethod
    def _server(server: ClientConfigServer, address: str) -> dict[str, Any]:
        return {
            "host": server.host,
            "port": server.port,
            "security": server.security.value,
            "username": server.username or address,
        }

    @staticmethod
    def _dav(dav: ClientConfigDav | None) -> dict[str, str] | None:
        return None if dav is None else {"url": dav.url, "username": dav.username}
