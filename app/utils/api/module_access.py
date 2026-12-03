"""
Domain module access (SOGO_D_MODULE_ACCESS), checked by the before_request of each module's blueprints.
"""
from flask import g

from app.config.settings.DomainSettings import UserModuleSettings, UserModuleSettingsObj


def is_module_disabled(module: str) -> bool:
    """
    Check if the user's domain has disabled a module.

    :param module: module name as listed in SOGO_D_MODULE_ACCESS ('mail', 'calendar', 'contact')
    :type module: str
    :return: True if SOGO_D_MODULE_ACCESS does not contain the module.
             No domain settings (anonymous request) or no SOGO_D_MODULE_ACCESS: all modules are allowed.
    :rtype: bool
    """
    user_domain_settings: dict = g.get("user_domain_settings") or {}
    user_module_settings: dict = user_domain_settings.get(UserModuleSettings.subparent, {})
    allowed_modules = user_module_settings.get("SOGO_D_MODULE_ACCESS", UserModuleSettingsObj.SOGO_D_MODULE_ACCESS)
    return module not in allowed_modules
