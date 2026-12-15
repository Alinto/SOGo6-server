from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import SplitResult, quote, urlsplit

_DEFAULT_PORTS: dict[str, int] = {"https": 443, "http": 80}
# Characters left as they are in the path of a principal: the separators of its segments and of an account alias, and
# the "@" of a login, kept readable in the URL a user types
_PATH_SAFE: str = "/!@"


@dataclass(frozen=True)
class ClientConfigDav:
    """CalDAV or CardDAV account of a configuration. ``origin`` is the scheme and authority of the DAV server as the
    clients reach it, ``principal_path`` the path of the principal of the account, ``username`` its login."""

    origin: str
    principal_path: str
    username: str

    @property
    def _split(self) -> SplitResult:
        return urlsplit(self.origin)

    @property
    def host(self) -> str:
        """Host of the DAV server."""
        return self._split.hostname or ""

    @property
    def port(self) -> int:
        """Port of the DAV server, the default one of its scheme when the origin gives none."""
        return self._split.port or _DEFAULT_PORTS.get(self._split.scheme, 443)

    @property
    def is_secure(self) -> bool:
        """Whether the DAV server is reached over TLS."""
        return self._split.scheme == "https"

    @property
    def url(self) -> str:
        """URL of the principal of the account, its path percent-encoded."""
        return self.origin.rstrip("/") + quote(self.principal_path, safe=_PATH_SAFE)
