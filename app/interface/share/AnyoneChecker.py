"""
Live check of the "anyone" shares, for the interfaces of the shareable modules (calendar, contact).

"anyone" on a folder reaches a viewer when:
- the viewer finds the owner in the address book (ModuleUserSource.find_visible_user: US_IS_ADDRESSBOOK,
  US_HIDDEN_USER, unit, domain partition), as a person or a resource;
- and the owner's domain allows sharing the module with anyone (neither SOGO_D_FOLDER_DISABLE_SHARING nor
  SOGO_D_FOLDER_DISABLE_SHARING_ANY_AUTH lists it). Not checked for a resource: the server shares its calendar.

The directory answer (owner not visible, a resource, or the owner's domain) costs one query per owner, then is cached
ANYONE_CHECK_TTL seconds per (module, viewer, owner) in Redis, and for the request in memory: a change of the
directory shows after this delay. The sharing settings are checked live on that answer (the viewer's settings
already loaded, or one read per other domain and request): an administrator's change applies at once.
"""
from __future__ import annotations

from hashlib import sha256
from typing import TYPE_CHECKING

from redis import exceptions as rexc

from app.config.settings.DomainSettings import UserModuleSettings
from app.factory.share.anyone_scope import AnyoneScope
from app.module.admin.ModuleAdminConfig import ModuleAdminConfig
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.utils import redis_keys as rk
from app.utils.exceptions import AggravatedException, BugException, RequestException
from app.utils.logger.logger import logger_api
from app.utils.strings import get_domain_from_mail

if TYPE_CHECKING:
    from app.auth.User import User
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.manager.cache.ClientRedis import ClientRedis

#: Seconds a directory answer is kept in Redis
ANYONE_CHECK_TTL: int = 300
#: Directory answers kept in Redis: the owner is not visible, is a resource, or is visible in the domain after the prefix
_NOT_VISIBLE: str = "-"
_RESOURCE: str = "*"
_DOMAIN_PREFIX: str = "d:"


class AnyoneChecker:
    """
    Decides whether the "anyone" shares of an owner reach the viewer, for one module ('calendar' or 'contact').
    Give scope() to the module (set_anyone_scope).
    """

    def __init__(self, process_setting: ProcessSetting, viewer_domain_settings: dict, viewer: User,
                 user_sources: ModuleUserSource, module: str, cache: ClientRedis | None,
                 cache_results: bool = True) -> None:
        """
        :param viewer_domain_settings: Merged domain settings of the viewer
        :param user_sources: User sources of the viewer's domain
        :param module: 'calendar' or 'contact', as listed in SOGO_D_FOLDER_DISABLE_SHARING(_ANY_AUTH)
        :param cache: Redis, None: memory of the request only
        :param cache_results: False when the viewer is incomplete (agent: no unit): its answers are not written
            to Redis, where they would be read by the complete requests of the same viewer
        """
        self._process_setting: ProcessSetting = process_setting
        self._viewer_domain_settings: dict = viewer_domain_settings
        self._viewer: User = viewer
        self._user_sources: ModuleUserSource = user_sources
        self._module: str = module
        self._cache: ClientRedis | None = cache
        self._cache_results: bool = cache_results
        self._memo: dict[str, bool] = {}
        self._allowed_by_domain: dict[str, bool] = {}

    def scope(self) -> AnyoneScope:
        """The scope of the viewer, for Share.set_anyone_scope."""
        return AnyoneScope(viewer_uid=self._viewer.uid, applies=self.applies)

    def applies(self, owner_uid: str) -> bool:
        """
        True when the "anyone" shares of owner_uid reach the viewer.

        :param owner_uid: Uid of the folder owner
        :type owner_uid: str
        :return: True if they reach the viewer
        :rtype: bool
        """
        if owner_uid in self._memo:
            return self._memo[owner_uid]
        answer: str = self._directory_answer(owner_uid)
        if answer == _RESOURCE:
            result: bool = True
        elif answer.startswith(_DOMAIN_PREFIX):
            result = self._module_allowed(answer[len(_DOMAIN_PREFIX):])
        else:
            result = False
        self._memo[owner_uid] = result
        return result

    def _directory_answer(self, owner_uid: str) -> str:
        """The directory answer for owner_uid, from Redis or one directory query (then kept in Redis)."""
        key: str = self._cache_key(owner_uid)
        cached: str | None = self._cache_get(key)
        if cached is not None and (cached in (_NOT_VISIBLE, _RESOURCE) or cached.startswith(_DOMAIN_PREFIX)):
            return cached
        answer: str = self._check(owner_uid)
        if self._cache_results:
            self._cache_set(key, answer)
        return answer

    def _cache_key(self, owner_uid: str) -> str:
        """Key of the result: the uids are hashed (any character, any length)."""
        digest: str = sha256(f"{self._viewer.uid}\n{owner_uid}".encode()).hexdigest()
        return f"{rk.SHARE_ANYONE}{self._module}:{digest}"

    def _cache_get(self, key: str) -> str | None:
        """The cached result, None when absent or Redis cannot be read (then checked again)."""
        if self._cache is None:
            return None
        try:
            value = self._cache.get(key, str)
        except (rexc.RedisError, AggravatedException, BugException) as ex:
            logger_api.warning("Anyone check: cache not read (%s), checking the directory", ex)
            return None
        return value if isinstance(value, str) else None

    def _cache_set(self, key: str, value: str) -> None:
        """Keep the result; a cache error only costs a check next time."""
        if self._cache is None:
            return
        try:
            self._cache.set(key, value, ANYONE_CHECK_TTL)
        except (rexc.RedisError, AggravatedException, BugException) as ex:
            logger_api.warning("Anyone check: cache not written (%s)", ex)

    def _check(self, owner_uid: str) -> str:
        """The directory query: _NOT_VISIBLE, _RESOURCE, or _DOMAIN_PREFIX + the owner's domain (lowercased)."""
        found = self._user_sources.find_visible_user(self._viewer, owner_uid)
        if found is None:
            return _NOT_VISIBLE
        record, us_settings = found
        if us_settings.US_HAS_RESOURCE and ModuleUserSource.is_resource_record(record, us_settings):
            return _RESOURCE
        mails = record.get(us_settings.US_MAIL[0]) or []
        owner_domain: str = (get_domain_from_mail(str(mails[0])) or "").lower() if mails else ""
        return f"{_DOMAIN_PREFIX}{owner_domain}"

    def _module_allowed(self, owner_domain: str) -> bool:
        """True when the owner's domain lets its users share the module with anyone, checked live (an administrator's
        change applies at once). The viewer's settings are already loaded; another domain is read once per request.
        Fails closed."""
        if owner_domain in self._allowed_by_domain:
            return self._allowed_by_domain[owner_domain]
        settings: dict = self._viewer_domain_settings
        if owner_domain and owner_domain != (self._viewer.domain or "").lower():
            config: ModuleAdminConfig = ModuleAdminConfig(self._process_setting)
            try:
                settings = config.get_one_domain_setting(owner_domain)["settings"]
            except RequestException as ex:
                logger_api.warning("Anyone check: settings of domain %s not read (%s), granting nothing", owner_domain, ex)
                return False
            finally:
                config.close()
        module_settings: dict = settings.get(UserModuleSettings.subparent) or {}
        allowed: bool = (self._module not in module_settings.get("SOGO_D_FOLDER_DISABLE_SHARING", [])
                         and self._module not in module_settings.get("SOGO_D_FOLDER_DISABLE_SHARING_ANY_AUTH", []))
        self._allowed_by_domain[owner_domain] = allowed
        return allowed
