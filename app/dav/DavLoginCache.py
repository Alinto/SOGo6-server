from __future__ import annotations
from typing import TYPE_CHECKING

import hmac
import json
from hashlib import sha256

from app.dav.DavConst import DAV_LOGIN_CHECKED_PREFIX, DAV_LOGIN_CHECKED_TTL
from app.dav.serializer.UserDeserializerDict import UserDeserializerDict
from app.dav.serializer.UserSerializerDict import UserSerializerDict
from app.utils.maths.crypto_utils import get_encryption_key

if TYPE_CHECKING:
    from app.auth.User import User
    from app.manager.cache.ClientRedis import ClientRedis


class DavLoginCache:
    """Keep the accounts whose password the user source accepted, so that the requests of a client, sent by dozens
    in a sync, are not checked against the user source one by one.

    The password is never stored: the entry is found by a keyed fingerprint of the login and of the password, and
    holds the account without its password, which the request gives again. Another password gives another
    fingerprint, checked against the user source. An entry lives DAV_LOGIN_CHECKED_TTL seconds.
    """

    def __init__(self, cache: ClientRedis, aes_key: str) -> None:
        self._cache: ClientRedis = cache
        # Encryption key of the process (SOGO_AES_ENC_KEY), from which the key of the fingerprints is derived
        self._aes_key: str = aes_key
        self._user_serializer: UserSerializerDict = UserSerializerDict()
        self._user_deserializer: UserDeserializerDict = UserDeserializerDict()

    def get_user(self, login: str, password: str) -> User | None:
        """Return the account the user source accepted the login and the password for, None when they have not been
        accepted within DAV_LOGIN_CHECKED_TTL seconds."""
        entry: str | list | dict | None = self._cache.get(
            self._key(login=login, password=password), expected_type=dict
        )
        if not isinstance(entry, dict):
            return None
        user: User = self._user_deserializer.deserialize(entry)
        user.password = password
        return user

    def record_user(self, login: str, password: str, user: User) -> None:
        """Keep the account the user source accepted the login and the password for."""
        self._cache.set(
            key=self._key(login=login, password=password),
            value=self._user_serializer.serialize(user),
            ttl=DAV_LOGIN_CHECKED_TTL,
        )

    def _key(self, login: str, password: str) -> str:
        """Cache key of a login and a password: their fingerprint, keyed so that a dump of the cache cannot be
        brute-forced to find the passwords. The key is derived from the encryption key, so that this one does not
        serve as is for a second purpose."""
        key: bytes = hmac.new(get_encryption_key(self._aes_key), b"dav login checked", sha256).digest()
        message: bytes = json.dumps([login, password]).encode("utf-8")
        return DAV_LOGIN_CHECKED_PREFIX + hmac.new(key, message, sha256).hexdigest()
