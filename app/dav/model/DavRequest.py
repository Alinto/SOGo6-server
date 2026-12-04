from __future__ import annotations

from dataclasses import dataclass, field

from app.dav.DavConst import DAV_ROOT_PATH


@dataclass(frozen=True)
class DavRequest:
    """HTTP request as seen by the DAV handlers, independent of the WSGI framework.

    ``path`` is relative to ``root``, the DAV root the request went through, and already percent-decoded
    (``alice%40example.org`` arrives as ``alice@example.org``). Header names are lowercase. ``secure`` is true when
    the client reached the server over TLS, directly or through a trusted reverse proxy. ``media_type`` and ``charset``
    are the ones of its Content-Type header, as the WSGI framework parses it: the type in lowercase without its
    parameters, empty without header, and the value of the charset parameter, or None.
    """

    method: str
    path: str
    root: str = DAV_ROOT_PATH
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    secure: bool = False
    media_type: str = ""
    charset: str | None = None
