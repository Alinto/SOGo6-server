from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import quote

from app.utils.serializer.Serializer import Serializer

if TYPE_CHECKING:
    from app.manager.clientconfig.model.ClientConfig import ClientConfig
    from app.manager.clientconfig.model.ClientConfigDav import ClientConfigDav

# Ports a link leaves out, by its scheme: DAVx5 reads davx5:// as HTTPS and caldav:// as HTTP
_DEFAULT_PORTS: dict[bool, int] = {True: 443, False: 80}


class ClientConfigSerializerDavx5Url(Serializer["ClientConfig", str]):
    """Serialize the DAV accounts of a configuration to the link that opens the login screen of DAVx5 with the URL of
    the principal and the login filled in, the password left to the user (DAVx5 manual, section Integration):
    davx5://<login>@<host>[:port]/<principal>, caldav:// for a server reached without TLS."""

    def serialize(self, data: ClientConfig) -> str:
        """Return the link.

        :raises ValueError: for a configuration without DAV account
        """
        dav: ClientConfigDav | None = data.carddav or data.caldav
        if dav is None:
            raise ValueError("no DAV account to configure")
        scheme: str = "davx5" if dav.is_secure else "caldav"
        port: str = "" if dav.port == _DEFAULT_PORTS[dav.is_secure] else f":{dav.port}"
        return f"{scheme}://{quote(dav.username, safe='')}@{dav.host}{port}{quote(dav.principal_path, safe='/!')}"
