from __future__ import annotations
from typing import TYPE_CHECKING

from dataclasses import dataclass

from app.manager.dav.protocol.model.enums.DavClient import DavClient

if TYPE_CHECKING:
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.dav.model.DavAccount import DavAccount
    from app.manager.cache.ClientRedis import ClientRedis


@dataclass(frozen=True)
class DavContext:
    """Configuration, account and cache client handed to one DAV request, built by the authentication of the handler.

    The DAV counterpart of what the REST API keeps in Flask ``g``. ``account`` is the account of the request
    (see DavAccount): its user is authenticated, filled with its directory info and profile, and keeps the
    password in memory for the mail servers. ``cache`` is the client of sogo_cache(), shared by every request of
    the worker: never closed.
    """

    process_settings: ProcessSetting
    system_settings: dict
    user_domain_settings: dict
    account: DavAccount
    cache: ClientRedis
    # Vendor of the client of the request, by its User-Agent
    client: DavClient = DavClient.GENERIC
