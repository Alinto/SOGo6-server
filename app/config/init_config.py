from __future__ import annotations
from typing import TYPE_CHECKING

from copy import deepcopy
import importlib
import json
import os
from time import monotonic
from marshmallow import ValidationError

import app.module
from app.agent.Agent import agent
from app.agent.jobs.JobCanceller import JobCanceller
from app.agent.jobs.JobPersistency import JobPersistency
from app.manager.agent.ClientAgent import ClientAgent
from app.module.ModuleInitSogo import ModuleInitSogo
from app.module.admin.ModuleAdminConfig import ModuleAdminConfig
from app.module.admin.ModuleEncryptionKey import ModuleEncryptionKey
from app.utils.exceptions import AggravatedException, BugException, RequestException
from app.config.settings.DebugSettings import apply_debug_settings
from app.utils.logger.logger import logger, set_log_context, clear_log_context
from app.utils.dict import merge_patch
from app.utils import constants as cs
from app.utils import errors as err

from .settings.ProcessSetting import process_config

if TYPE_CHECKING:
    from app.manager.cache.ClientRedis import ClientRedis
    from app.auth.User import User


def _load_json_file(path: str) -> dict | None:
    """
    Load and return a JSON file content, or None on error.
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        logger.error("Init config file not found: %s", path)
    except json.JSONDecodeError as e:
        logger.error("Init config file is not valid JSON (%s): %s", path, e)
    except OSError as e:
        logger.error("Cannot read init config file (%s): %s", path, e)
    return None


def check_basic_config() -> bool:
    """
    Check if SOGo is already configured with a system config and default domain settings.

    If the database is empty and SOGO_INIT_*_SETTINGS_PATH are set, attempt to
    write those settings to the database. Returns True if settings are present
    (either pre-existing or just written successfully).

    :return: True if SOGo has a valid config
    :rtype: bool
    """
    #An unreadable secret must not prevent the start: the admin API is needed to set it again
    config_module = ModuleAdminConfig(process_config, keep_unreadable_secrets=True)
    system_settings = config_module.get_system_settings()
    default_domain_settings = config_module.get_default_domain_settings()
    if system_settings and default_domain_settings:
        _init_user_default_settings(config_module)
        return True

    # Settings are missing – try to auto-initialize from JSON files if paths are set
    system_path = process_config.SOGO_INIT_SYSTEM_SETTINGS_PATH
    domain_path = process_config.SOGO_INIT_DOMAIN_SETTINGS_PATH

    if not system_path or not domain_path:
        logger.info("SOGo is not initialized and no JSON config paths are set. Skipping auto-initialization.")
        return False

    logger.info("SOGo is not initialized. Attempting auto-initialization from JSON files.")

    system_data = _load_json_file(system_path)
    domain_data = _load_json_file(domain_path)

    if system_data is None or domain_data is None:
        logger.error("Auto-initialization aborted: could not load one or both JSON config files.")
        return False

    if "settings" not in system_data or "settings" not in domain_data:
        logger.error("Auto-initialization aborted: JSON config files must have a top-level 'settings' key.")
        return False

    errors: list[str] = []

    try:
        config_module.update_system_settings(system_data["settings"])
        logger.info("System settings written from %s", system_path)
    except (ValidationError, AggravatedException, BugException, RequestException) as e:
        errors.append(f"System settings invalid or could not be written: {e}")

    try:
        config_module.update_domain_default_settings(domain_data["settings"], allow_new_user_sources=True)
        logger.info("Default domain settings written from %s", domain_path)
    except (ValidationError, AggravatedException, BugException, RequestException) as e:
        errors.append(f"Default domain settings invalid or could not be written: {e}")

    if errors:
        for err_msg in errors:
            logger.error("Auto-initialization error: %s", err_msg)
        return False

    _init_user_default_settings(config_module)
    logger.info("SOGo auto-initialization succeeded. Moving to SOGO_OK state.")
    return True


def _load_init_user_default_settings() -> dict:
    """
    Return the default user preferences found in SOGO_INIT_USER_SETTINGS_PATH,
    or an empty dict (meaning marshmallow defaults) if the path is not set or the file is unusable.
    """
    user_path = process_config.SOGO_INIT_USER_SETTINGS_PATH
    if not user_path:
        return {}

    user_data = _load_json_file(user_path)
    if user_data is None or "settings" not in user_data:
        logger.error("Default user settings file %s is unusable (it must have a top-level 'settings' key). Using marshmallow defaults.", user_path)
        return {}
    return user_data["settings"]


def _init_user_default_settings(config_module: ModuleAdminConfig) -> None:
    """
    Fill the global default user preferences if they are empty (first init, or database
    created before this setting existed).
    Values come from SOGO_INIT_USER_SETTINGS_PATH if set, otherwise from the marshmallow defaults.

    This never blocks SOGo initialization: on error, new users simply get the marshmallow defaults.

    :param config_module: The admin config module
    :type config_module: ModuleAdminConfig
    """
    if config_module.get_user_default_settings():
        return

    init_settings = _load_init_user_default_settings()
    try:
        config_module.update_user_default_settings(init_settings)
        logger.info("Default user settings initialized")
        return
    except ValidationError as e:
        logger.error("Default user settings from %s are invalid: %s. Using marshmallow defaults.", process_config.SOGO_INIT_USER_SETTINGS_PATH, e)
    except (AggravatedException, BugException) as e:
        logger.error("Default user settings could not be written: %s", e)
        return

    try:
        config_module.update_user_default_settings({})
    except (AggravatedException, BugException) as e:
        logger.error("Default user settings could not be written: %s", e)

def is_encryption_key_valid() -> bool:
    """
    Tell if SOGO_AES_ENC_KEY is the key of the encrypted data, log an error if it is not

    :raises AggravatedException: SOGO_AES_ENC_KEY is not set or too short, or the database can't be read
    :return: False if the key has changed
    :rtype: bool
    """
    key_module = ModuleEncryptionKey(process_config)
    try:
        is_valid = key_module.is_key_valid()
    except RequestException as e:
        raise AggravatedException(f"SOGO_AES_ENC_KEY can't be checked: {e}", e.error) from e
    finally:
        key_module.close()
    if not is_valid:
        logger.error("SOGO_AES_ENC_KEY is not the key of the encrypted data. Put the previous key back, or give it to "
                     "the admin API (/config/encryption-key) to change the key. If it is lost, use /config/encryption-key/reset. "
                     "Until then only the admin API is available")
    return is_valid


def get_sogo_state() -> int:
    """
    Return the state of SOGo once its database and its cache are reachable

    :return: SOGO_NOT_INIT without configuration, SOGO_BAD_KEY if SOGO_AES_ENC_KEY has changed, else SOGO_OK
    :rtype: int
    """
    if not check_basic_config():
        return cs.SOGO_NOT_INIT
    return cs.SOGO_OK if is_encryption_key_valid() else cs.SOGO_BAD_KEY


def init_once() -> None:
    """
    This method is called once by gunicorn (or others WSGI App Server).
    Its roles:
    * Check the database is reachable
    * Check the database tables and columns (with auto-update system)
    * Check the system_settings and domain_settings (with auto-write from files if configured)
    * Check that redis is reachable

    If one of this fail, it will raise AggravatedException and the worker will not be launch
    """
    init_module = ModuleInitSogo(process_config)
    init_module.check_sogo_database()
    init_module.check_cache()
    if init_module.errors:
        raise AggravatedException(f"Sogo cannot be initiated because: {init_module.errors}")

def init_worker() -> tuple[int, ClientRedis, ClientAgent]:
    """
    This method is called by each Flask workers
    Its roles:
    * Instantiate redis
    * Check database system_settings and domain_settings and get them
    """
    init_module = ModuleInitSogo(process_config)
    cache_client = init_module.get_cache()
    persistency = JobPersistency(
            cache_client, ttl_seconds=process_config.SOGO_P_AGENT_JOB_STATE_TTL_SECONDS,
    )
    init_jobs()
    agent_client = ClientAgent(
            agent, persistency, JobCanceller(agent, persistency), cache_client,
            agent.get_large_store(),
    )
    return get_sogo_state(), cache_client, agent_client

def init_infra() -> tuple[ClientRedis, JobPersistency]:
    """
    Check shared infrastructure (DB, Redis) and build the resources used by the agent
    worker and beat. Raises ``AggravatedException`` if any component is unreachable, or if
    SOGO_AES_ENC_KEY has changed (jobs would fail to read the encrypted data).

    The database is only checked: the server creates and updates it (``init_once``),
    so this waits until the server is done.
    """
    init_module = ModuleInitSogo(process_config)
    init_module.wait_for_sogo_database()
    cache_client = init_module.get_cache()
    if init_module.errors:
        raise AggravatedException(f"Sogo cannot be initiated because: {init_module.errors}")
    if not is_encryption_key_valid():
        raise AggravatedException(err.ERROR_ENCRYPTION_KEY_CHANGED.m, err.ERROR_ENCRYPTION_KEY_CHANGED)
    persistency = JobPersistency(
        cache_client, ttl_seconds=process_config.SOGO_P_AGENT_JOB_STATE_TTL_SECONDS,
    )
    init_jobs()
    return cache_client, persistency


def init_sogo() -> tuple[int, ClientRedis, ClientAgent]:
    """
    Init sogo application
    return True if sogo is ok and already configured, False instead
    raise error if the initializaton has problems
    """
    cache_client, persistency = init_infra()
    agent_client = ClientAgent(
        agent, persistency, JobCanceller(agent, persistency), cache_client,
        agent.get_large_store(),
    )

    return get_sogo_state(), cache_client, agent_client

def init_get_request_settings(keep_unreadable_secrets: bool = False) -> tuple[dict, dict, dict]:
    """
    Return the system, default domain and debug settings, read in one query on every request

    :param keep_unreadable_secrets: leave a secret that can't be decrypted encrypted instead of raising (admin API)
    :type keep_unreadable_secrets: bool
    :raises UnreadableSecretException: a secret can't be decrypted
    :return: (system_settings, default_domain_settings, debug_settings)
    :rtype: tuple[dict, dict, dict]
    """
    config_module = ModuleAdminConfig(process_config, keep_unreadable_secrets=keep_unreadable_secrets)
    return config_module.get_request_settings()


class JobLogContext:
    """
    Log context of the agent jobs: applies the debug settings, read at most every max_age seconds
    as jobs do not read the settings like requests do, then sets the user of the job.
    """
    def __init__(self, max_age: float = 30.0) -> None:
        self.max_age = max_age
        self._read_at: float | None = None

    def start(self, user_uid: str | None) -> None:
        """
        Called before each job

        :param user_uid: uid of the user of the job, None for a system job
        :type user_uid: str | None
        """
        now = monotonic()
        if self._read_at is None or now - self._read_at >= self.max_age:
            self._read_at = now
            config_module = ModuleAdminConfig(process_config)
            try:
                apply_debug_settings(config_module.get_debug_settings())
            except (AggravatedException, RequestException) as e:
                #The job must run even if the debug settings can't be read
                logger.warning("Debug settings could not be read, keeping the current ones: %s", e)
            finally:
                config_module.close()
        set_log_context(user_uid or "")

    @staticmethod
    def end() -> None:
        """
        Called after each job
        """
        clear_log_context()

def init_get_user_domain_settings(user: User, default_domain_settings: dict) -> dict:
    """
    Return the domain settings for a user's domain, merged on top of the default domain settings.

    Fetches only the domain-specific diff from the database, then applies it on a deepcopy
    of the default settings.

    :param user: The authenticated user
    :type user: User
    :param default_domain_settings: The default domain settings
    :type default_domain_settings: dict
    :return: The merged domain settings for the user's domain
    :rtype: dict
    """
    return init_get_domain_settings(user.domain, default_domain_settings)

def init_get_domain_settings(domain: str, default_domain_settings: dict) -> dict:
    """
    Return the settings of a domain, merged on top of the default domain settings.

    :param domain: The domain name, can be empty (domainless login)
    :type domain: str
    :param default_domain_settings: The default domain settings
    :type default_domain_settings: dict
    :return: The merged domain settings
    :rtype: dict
    """
    config_module = ModuleAdminConfig(process_config)
    domain_diff = config_module.get_one_domain_setting_diff(domain)

    merged = deepcopy(default_domain_settings)
    merge_patch(domain_diff, merged)
    return merged

def init_jobs() -> None:
    """Discover and register every Agent job, then wire them into the agent.

    Imports every ``app/module/<name>/jobs/`` submodule so each ``@agent_job``
    decorator registers its worker, then calls ``register_all_job_handlers``.
    Adding a job is purely additive: drop the file in a module's ``jobs/``
    package — no central list to edit.
    """
    _discover_job_modules()
    agent.register_all_job_handlers()


def _discover_job_modules() -> None:
    """Import every ``app/module/<name>/jobs/*.py`` module.

    Importing a worker triggers its ``@agent_job`` decorator (registration) and
    pulls its module-side dependencies. This runs once at boot, after the whole
    app package is loaded, so those imports resolve without a cycle. Importing a
    request DTO module alongside the worker is harmless.

    The scan walks the filesystem rather than ``pkgutil`` because the business
    modules under ``app/module`` are namespace packages (no ``__init__.py``),
    which ``pkgutil.iter_modules`` does not enumerate reliably.
    """
    for module_root in app.module.__path__:
        for module_name in os.listdir(module_root):
            jobs_dir = os.path.join(module_root, module_name, "jobs")
            if not os.path.isdir(jobs_dir):
                continue
            for file_name in os.listdir(jobs_dir):
                if file_name.endswith(".py") and not file_name.startswith("_"):
                    importlib.import_module(f"app.module.{module_name}.jobs.{file_name[:-3]}")
