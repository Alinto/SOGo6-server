from __future__ import annotations
from typing import TYPE_CHECKING

from flask import g, Response
from flask.views import MethodView
from flask.typing import ResponseReturnValue
from flask_smorest import Blueprint

from app.interface.admin.InterfaceApiAdminConfig import InterfaceApiAdminConfig
from app.utils.logger.logger import logger_api
from app.utils.api.paginate_sort_filter import collection_paginate, CustomPaginateResponse

from .schema import adminConfig as sch

if TYPE_CHECKING:
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.utils.api.paginate_sort_filter import CollectionPaginateArgs



blp = Blueprint("Config", __name__, url_prefix="/config")

@blp.before_request
def init_admin_config() -> None:
    """
    Init the interface and others if needed
    """
    logger_api.debug("Calling before_request for ApiAdminConfig")
    process : ProcessSetting = g.process_settings
    interface_api = InterfaceApiAdminConfig(process_setting=process)
    g.inter = interface_api

@blp.route("/dynamic-form")
class ApiAdminConfig(MethodView):
    """
    Action

    Endpoint that return the dynamic settings structure
    """
    @blp.response(200, sch.AdminConfigDynamicFormSchemaRet)
    def get(self) -> ResponseReturnValue:
        """
        Action, return the dynamic settings structure
        """
        interface_api : InterfaceApiAdminConfig = g.inter
        return interface_api.get_dynamic_setting_structure()


@blp.route("/system")
class ApiAdminConfigSystem(MethodView):
    """
    Singleton, can't be created, only modified

    Endpoint that return the list of the system settings
    """
    @blp.response(200, sch.AdminConfigSystemGetRetSchema, example=sch.AdminConfigSystemGetRetSchema.example())
    def get(self,) -> ResponseReturnValue:
        """
        Singleton, fetch the system settings
        """
        interface_api : InterfaceApiAdminConfig = g.inter
        return interface_api.get_all_setting_system()

    @blp.arguments(sch.AdminConfigSystemPatchSchema, example=sch.AdminConfigSystemPatchSchema.example(), error_status_code=400)
    @blp.response(200, sch.AdminConfigSystemGetRetSchema, example=sch.AdminConfigSystemGetRetSchema.example())
    def patch(self, new_data: dict) -> ResponseReturnValue:
        """
        Singleton, update the system settings
        """
        interface_api : InterfaceApiAdminConfig = g.inter
        return interface_api.update_all_setting_system(new_data["settings"])

@blp.route("/domain-default")
class ApiAdminConfigDefaultDomain(MethodView):
    """
    Singleton, can't be created, only modified

    Endpoint for the default domain setting
    """
    @blp.response(200, sch.AdminConfigDefaultDomainGetSchema, example=sch.AdminConfigDefaultDomainGetSchema.example())
    def get(self,) -> ResponseReturnValue:
        """
        Singleton, fetch the default domain setting
        """
        interface_api : InterfaceApiAdminConfig = g.inter
        return interface_api.get_all_setting_domain_default()

    @blp.arguments(sch.AdminConfigDefaultDomainPatchSchema, example=sch.AdminConfigDefaultDomainPatchSchema.example(), error_status_code=400)
    @blp.response(200, sch.AdminConfigDefaultDomainGetSchema, example=sch.AdminConfigDefaultDomainGetSchema.example())
    def patch(self, new_data: dict) -> ResponseReturnValue:
        """
        Singleton, update the default domain setting.

        USER_SOURCE: a new block (any key, no US_UID) gets a generated id, used as its key and US_UID in the
        result; the US_UID of an existing block cannot change; null deletes a block (and its domain overrides)
        """
        interface_api : InterfaceApiAdminConfig = g.inter
        return interface_api.update_all_setting_domain_default(new_data["settings"])

@blp.route("/user-default")
class ApiAdminConfigUserDefault(MethodView):
    """
    Singleton, can't be created, only modified

    Endpoint for the global default user preferences, applied when a new user onboards
    """
    @blp.response(200, sch.AdminConfigUserDefaultGetSchema, example=sch.AdminConfigUserDefaultGetSchema.example())
    def get(self,) -> ResponseReturnValue:
        """
        Singleton, fetch the global default user preferences
        """
        interface_api : InterfaceApiAdminConfig = g.inter
        return interface_api.get_all_setting_user_default()

    @blp.arguments(sch.AdminConfigUserDefaultPatchSchema, example=sch.AdminConfigUserDefaultPatchSchema.example(), error_status_code=400)
    @blp.response(200, sch.AdminConfigUserDefaultGetSchema, example=sch.AdminConfigUserDefaultGetSchema.example())
    def patch(self, new_data: dict) -> ResponseReturnValue:
        """
        Singleton, update the global default user preferences (JSON merge patch).
        Only new users are affected, existing user profiles are not modified.
        """
        interface_api : InterfaceApiAdminConfig = g.inter
        return interface_api.update_all_setting_user_default(new_data["settings"])

@blp.route("/debug")
class ApiAdminConfigDebug(MethodView):
    """
    Singleton, can't be created, only modified

    Endpoint for the debug settings: level of each logger and traced users.
    Applied by every worker at its next request, without restart
    """
    @blp.response(200, sch.AdminConfigDebugGetRetSchema, example=sch.AdminConfigDebugGetRetSchema.example())
    def get(self,) -> ResponseReturnValue:
        """
        Singleton, fetch the debug settings
        """
        interface_api : InterfaceApiAdminConfig = g.inter
        return interface_api.get_all_setting_debug()

    @blp.arguments(sch.AdminConfigDebugPatchSchema, example=sch.AdminConfigDebugPatchSchema.example(), error_status_code=400)
    @blp.response(200, sch.AdminConfigDebugGetRetSchema, example=sch.AdminConfigDebugGetRetSchema.example())
    def patch(self, new_data: dict) -> ResponseReturnValue:
        """
        Singleton, update the debug settings (JSON merge patch).
        A trace is keyed by the uid of the user and ends after 24 hours unless SOGO_DBG_TRACE_EXPIRES_AT is given
        """
        interface_api : InterfaceApiAdminConfig = g.inter
        return interface_api.update_all_setting_debug(new_data["settings"], g.admin.uid)

@blp.route("/domains")
class ApiAdminConfigDomain(MethodView):
    """
    Collection, each resource is the sogo's settings associated to a domain
    """
    @blp.response(200, sch.AdminConfigDomainGetSchema, example=sch.AdminConfigDomainGetSchema.example())
    @collection_paginate(blp, sort_value_set=sch.AdminConfigDomainGetSchema.sort_by_values(), filter_value_set=sch.AdminConfigDomainGetSchema.filter_by_values())
    def get(self, collection_param: CollectionPaginateArgs) -> CustomPaginateResponse:
        """
        Collection, get the list of domains settings
        """
        interface_api : InterfaceApiAdminConfig = g.inter
        return interface_api.get_all_domain_settings(collection_param)

    @blp.arguments(sch.AdminConfigDomainPostSchema, example=sch.AdminConfigDomainPostSchema.example(), error_status_code=400)
    @blp.response(200, sch.AdminConfigDomainWriteRetSchema, example=sch.AdminConfigDomainWriteRetSchema.example())
    @blp.response(400, sch.ApiBaseResponse)
    def post(self, new_data: dict) -> ResponseReturnValue:
        """
        Collection, create a new set of settings for a domain.

        USER_SOURCE: as for the default domain (a new block gets a generated id, returned in data.settings).
        data.warnings lists the user sources of the default domain whose connection (US_TYPE, host, port,
        database, table, base DN) this domain overrides: saved anyway, but that id then names two directories.
        """
        interface_api : InterfaceApiAdminConfig = g.inter
        ret = interface_api.post_new_domain_settings(new_data)
        return ret


@blp.route("/domains/<string:domain_name>")
class ApiAdminConfigDomainSettings(MethodView):
    """
    Endpoint that return the list of settings for a domain (or the default)
    """
    @blp.response(200)
    def get(self, domain_name: str) -> ResponseReturnValue:
        """
        Resource, get the specified domain settings
        """
        interface_api : InterfaceApiAdminConfig = g.inter
        ret = interface_api.get_domain_settings(domain_name)
        return ret

    @blp.arguments(sch.AdminConfigDomainPatchSchema, example=sch.AdminConfigDomainPatchSchema.example(), error_status_code=400)
    @blp.response(200, sch.AdminConfigDomainWriteRetSchema, example=sch.AdminConfigDomainWriteRetSchema.example())
    def patch(self, new_data: dict, domain_name: str) -> ResponseReturnValue:
        """
        Resource, update the specified domain settings.

        USER_SOURCE: as for the default domain; null deletes only a block created in this domain.
        data.warnings: as for POST /domains.
        """
        interface_api : InterfaceApiAdminConfig = g.inter
        return interface_api.update_domain_settings(domain_name, new_data)

    @blp.response(200)
    def delete(self, domain_name: str) -> None|ResponseReturnValue:
        """
        Resource, delete specified domain settings
        """
        interface_api : InterfaceApiAdminConfig = g.inter
        ret, code = interface_api.delete_domain_settings(domain_name)
        if code == 200:
            return None
        return ret, code


@blp.route("/domains/<string:domain_name>/user-default")
class ApiAdminConfigDomainUserDefault(MethodView):
    """
    Singleton for a domain, the default user preferences applied when a new user of this domain onboards
    """
    @blp.response(200, sch.AdminConfigDomainUserDefaultGetSchema, example=sch.AdminConfigDomainUserDefaultGetSchema.example())
    def get(self, domain_name: str) -> ResponseReturnValue:
        """
        Resource, get the default user preferences of the domain, merged with the global ones,
        and the origin of each value. Unknown domain returns the global default user preferences.
        """
        interface_api : InterfaceApiAdminConfig = g.inter
        return interface_api.get_domain_user_default_settings(domain_name)

    @blp.arguments(sch.AdminConfigUserDefaultPatchSchema, example=sch.AdminConfigUserDefaultPatchSchema.example(), error_status_code=400)
    @blp.response(200, sch.AdminConfigDomainUserDefaultGetSchema, example=sch.AdminConfigDomainUserDefaultGetSchema.example())
    def patch(self, new_data: dict, domain_name: str) -> ResponseReturnValue:
        """
        Resource, update the default user preferences of the domain (JSON merge patch).
        A null value removes the domain override, the global value applies again.
        Only the diff against the global default user preferences is stored.
        """
        interface_api : InterfaceApiAdminConfig = g.inter
        return interface_api.update_domain_user_default_settings(domain_name, new_data["settings"])

@blp.route("/encryption-key")
class ApiAdminConfigEncryptionKey(MethodView):
    """
    Action, change the key encrypting the secrets stored in the database (SOGO_AES_ENC_KEY)
    """
    @blp.arguments(sch.AdminConfigEncryptionKeyPostSchema, example=sch.AdminConfigEncryptionKeyPostSchema.example(), error_status_code=400)
    @blp.response(200, sch.AdminConfigEncryptionKeyRetSchema, example=sch.AdminConfigEncryptionKeyRetSchema.example())
    def post(self, new_data: dict) -> ResponseReturnValue:
        """
        Action, encrypt again with the current SOGO_AES_ENC_KEY the data encrypted with the old key.

        Stop SOGo and its agent on every server, set the new SOGO_AES_ENC_KEY, start one server, call this
        endpoint with the old key, then restart everything. If it is interrupted, call it again.
        """
        interface_api : InterfaceApiAdminConfig = g.inter
        return interface_api.change_encryption_key(new_data["old_key"], g.admin.uid)

@blp.route("/encryption-key/reset")
class ApiAdminConfigEncryptionKeyReset(MethodView):
    """
    Action, remove the data encrypted with a lost SOGO_AES_ENC_KEY
    """
    @blp.arguments(sch.AdminConfigEncryptionKeyResetPostSchema, example=sch.AdminConfigEncryptionKeyResetPostSchema.example(), error_status_code=400)
    @blp.response(200, sch.AdminConfigEncryptionKeyResetRetSchema, example=sch.AdminConfigEncryptionKeyResetRetSchema.example())
    def post(self, new_data: dict) -> ResponseReturnValue:
        """
        Action, only if the old key is lost: remove the data that the current SOGO_AES_ENC_KEY can't decrypt.

        This can't be undone. Without confirm, nothing is changed and the response lists what would be lost.
        Restart SOGo and its agent on every server afterwards. If it is interrupted, call it again.
        """
        interface_api : InterfaceApiAdminConfig = g.inter
        return interface_api.reset_encryption_key(new_data["confirm"], g.admin.uid)

# @blp.route("/rulesList")
# class ApiAdminConfigRule(MethodView):
#     """
#     Endpoint that return a list of all rules
#     """
#     @blp.response(200)
#     def get(self) -> ResponseReturnValue:
#         """
#         Return the list of rules defined
#         """
#         interface_api : InterfaceApiAdminConfig = g.inter
#         return interface_api.get_list_of_rule()

#     @blp.arguments(sch.AdminConfigSystemPatchSchema, example=sch.AdminConfigSystemPatchSchema.example())
#     @blp.response(200)
#     def delete(self, data: dict) -> None:
#         """
#         _summary_

#         :param data: _description_
#         :type data: _type_
#         """
#         print(f"delete: {data}")

# @blp.route("/rules/<int:rule_id>")
# class ApiAdminConfigRuleSetting(MethodView):
#     """
#     Endpoint that return all the settings of the rule_id
#     """
#     @blp.response(200)
#     def get(self, rule_id: int) -> ResponseReturnValue:
#         """
#         Return the rules settings
#         """
#         interface_api : InterfaceApiAdminConfig = g.inter
#         ret =  interface_api.get_all_setting_rule(rule_id)
#         if ret:
#             return ret
#         return {"error": f"rule_id {rule_id} not found"}, 400

# @blp.route("/all")
# class ApiAdminConfigAll(MethodView):
#     """
#     Action, GET

#     Endpoint that return all the settings value
#     """
#     @blp.response(200)
#     def get(self) -> ResponseReturnValue:
#         """
#         Return the system settings, the domain default settings, the list of rules and the list of domains
#         """
#         interface_api : InterfaceApiAdminConfig = g.inter
#         ret = interface_api.get_all_setting_value()
#         return create_api_base_response(ret)
