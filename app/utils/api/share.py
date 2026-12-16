from flask import g, request

from app.config.settings.DomainSettings import UserModuleSettings
from app.utils import constants as cs


def is_export_request() -> bool:
    """
    Check if the current request targets an export route (rule ending with "/export").

    Match on the route rule, not request.path: a mail folder can be named "export".

    :return: True if the matched route is an export route
    :rtype: bool
    """
    return request.url_rule is not None and request.url_rule.rule.endswith("/export")


def is_export_forbidden(module: str) -> bool:
    """
    Check if the domain forbids exporting the folders of this module.

    :param module: module name as listed in SOGO_D_FOLDER_DISABLE_EXPORT ('mail', 'calendar', 'contact')
    :type module: str
    :return: True if SOGO_D_FOLDER_DISABLE_EXPORT contains the module
    :rtype: bool
    """
    user_module_settings: dict = g.user_domain_settings.get(UserModuleSettings.subparent, {})
    return module in user_module_settings.get("SOGO_D_FOLDER_DISABLE_EXPORT", [])


def is_share_any_auth_forbidden(module: str, share_data: list[dict]) -> bool:
    """
    Check if a share payload grants rights to "anyone" while the domain forbids it.

    :param module: module name as listed in SOGO_D_FOLDER_DISABLE_SHARING_ANY_AUTH ('mail', 'calendar', 'contact')
    :type module: str
    :param share_data: share entries from the request body
    :type share_data: list[dict]
    :return: True if one entry targets "anyone" and SOGO_D_FOLDER_DISABLE_SHARING_ANY_AUTH contains the module
    :rtype: bool
    """
    user_module_settings: dict = g.user_domain_settings.get(UserModuleSettings.subparent, {})
    if module not in user_module_settings.get("SOGO_D_FOLDER_DISABLE_SHARING_ANY_AUTH", []):
        return False
    return any(entry.get("user_class") == cs.USER_CLASS_ANY for entry in share_data)
