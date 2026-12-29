from __future__ import annotations
from typing import TYPE_CHECKING, cast

from marshmallow import EXCLUDE, ValidationError

from app.config.db import tables as tbl
from app.config.settings.DomainSettings import get_all_domain_schemas, UserSourceSettings
from app.module.user.ModuleUserProfile import ModuleUserProfile
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.exceptions import BugException, RequestException
from app.utils import errors as err



if TYPE_CHECKING:
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.auth.User import User


class InterfaceUserProfile:
    """
    Interface for user profile
    """

    def __init__(self, process_settings: ProcessSetting, user_domain: dict, user: User):
        self.process_settings = process_settings
        self.user = user
        self.user_domain = user_domain
        self.module_user_profile = ModuleUserProfile(process_settings, user_domain)

    def get_user_profile(self) -> tuple[dict, int]:
        """
        User profile is:
        - user accounts
        - user preferences
        - user Folder view (NOT IMPLEMENTED)
        - admin param for UI

        It is called by the UI to know how the UI must be handled

        :return: 
        :rtype: tuple[dict, int]
        """
        data: dict = {}

        #User accounts
        try:
            data["mailboxes"] = self.module_user_profile.list_accounts(self.user)
        except RequestException as ex:
            return create_api_base_response(None, ex.error)

        #User preferences
        try:
            data["prefs"] = self.module_user_profile.get_user_preferences(self.user.uid)
        except RequestException as e:
            return create_api_base_response(error=e.error)

        #TODO User folders view (NOT IMPLEMENTED)

        #Admin param
        admin_param: dict = {}
        for domain_schema in get_all_domain_schemas():
            subparent = domain_schema.subparent
            domain_sub: dict = self.user_domain[subparent]
            if domain_schema == UserSourceSettings:
                domain_sub = domain_sub[self.user.source_id]
            for setting_needed in domain_schema.is_needed_by_ui:
                admin_param[setting_needed] = domain_sub.get(setting_needed, None)
            if domain_schema == UserSourceSettings and domain_sub.get("US_TYPE") == "ldap":
                # An LDAP server checks its own policy: US_DB_PWD_* must not be shown to its users
                admin_param["US_DB_PWD_POLICY"] = False
        # Effective module list: the domain modules the user source (US_MODULE_ACCESS) does not refuse
        if admin_param.get("SOGO_D_MODULE_ACCESS"):
            admin_param["SOGO_D_MODULE_ACCESS"] = [module for module in admin_param["SOGO_D_MODULE_ACCESS"]
                                                   if getattr(self.user.access, module, True)]
        # Resources can be booked when a user source of the domain has resources: the event form shows its
        # resource field (searched with /shared-addressbooks/resources)
        admin_param["HAS_RESOURCES"] = any(bool(user_source.get("US_HAS_RESOURCE", False))
                                           for user_source in self.user_domain.get("USER_SOURCE", {}).values())
        data["ui"] = admin_param

        return create_api_base_response(data)
