from __future__ import annotations

import hashlib
import secrets
from typing import TYPE_CHECKING

from app.module.clientconfig.ClientConfigConst import (
    CLIENT_CONFIG_DOWNLOAD_KEY_PREFIX,
    CLIENT_CONFIG_DOWNLOAD_SECONDS,
    CLIENT_CONFIG_DOWNLOAD_TOKEN_BYTES,
)
from app.module.clientconfig.model.ClientConfigDownload import ClientConfigDownload
from app.module.clientconfig.serializer.ClientConfigDownloadDeserializerDict import (
    ClientConfigDownloadDeserializerDict,
)
from app.module.clientconfig.serializer.ClientConfigDownloadSerializerDict import ClientConfigDownloadSerializerDict
from app.utils import errors as err
from app.utils.exceptions import BugException, RequestException
from app.utils.logger.logger import logger_clientconfig

if TYPE_CHECKING:
    from app.auth.User import User
    from app.manager.cache.ClientRedis import ClientRedis


class ModuleClientConfig:
    """Downloads of the configuration profiles of the users. A profile is kept a few minutes under a random token and
    given once, by a link a client opens without credentials: Safari installs a profile it opens itself, not one
    fetched by the webmail. The profile holds no password."""

    def __init__(self, cache: ClientRedis) -> None:
        self._cache: ClientRedis = cache
        self._serializer: ClientConfigDownloadSerializerDict = ClientConfigDownloadSerializerDict()
        self._deserializer: ClientConfigDownloadDeserializerDict = ClientConfigDownloadDeserializerDict()

    def create_download(self, user: User, download: ClientConfigDownload) -> str:
        """Keep a profile for CLIENT_CONFIG_DOWNLOAD_SECONDS and return the token of its download, a secret."""
        token: str = secrets.token_urlsafe(CLIENT_CONFIG_DOWNLOAD_TOKEN_BYTES)
        self._cache.set(self._key(token), self._serializer.serialize(download), ttl=CLIENT_CONFIG_DOWNLOAD_SECONDS)
        logger_clientconfig.info("Configuration profile %s kept for a download by %s", download.filename, user.uid)
        return token

    def take_download(self, token: str) -> ClientConfigDownload:
        """Return the profile of a download and forget it, in one operation of the cache: a link is opened once.

        :raises RequestException: ERROR_CLIENT_CONFIG_DOWNLOAD_NOT_FOUND for an unknown, expired or used token
        """
        stored: str | list | dict | None = self._cache.pop(self._key(token), dict)
        if not isinstance(stored, dict):
            raise RequestException(error=err.ERROR_CLIENT_CONFIG_DOWNLOAD_NOT_FOUND)
        try:
            download: ClientConfigDownload = self._deserializer.deserialize(stored)
        except KeyError as ex:
            raise BugException("A download kept in the cache misses a field") from ex
        logger_clientconfig.info("Configuration profile %s downloaded for %s", download.filename, download.user_uid)
        return download

    @staticmethod
    def _key(token: str) -> str:
        """Return the cache key of a download: the digest of its token, so that the token never reaches the logs."""
        return CLIENT_CONFIG_DOWNLOAD_KEY_PREFIX + hashlib.sha256(token.encode("utf-8")).hexdigest()
