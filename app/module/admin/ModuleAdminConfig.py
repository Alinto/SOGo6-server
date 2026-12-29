from __future__ import annotations
from typing import TYPE_CHECKING, Callable


from app import __version__
from copy import deepcopy
from marshmallow import EXCLUDE
import json
from app.config.db import tables as tbl
from app.config.settings.SystemSettings import get_all_system_schemas
from app.config.settings.DebugSettings import get_all_debug_schemas, prepare_debug_settings
from app.config.settings.DomainSettings import get_all_domain_schemas
from app.config.settings.UserSettings import get_all_user_settings_schema
from app.config.settings.DynamicFormSettings import create_dynamic_dict_for_settings
from app.config.settings.SogoSchema import check_data_for_sogo_schemas
from app.module.common_module import get_sogo6_database
from app.utils.dict import merge_patch, set_origin_from_settings
from app.utils.db.Condition import EqualCondition, NotEqualCondition, TrueCondition, Order
from app.utils.db.Table import Column
from app.utils.exceptions import AggravatedException, BugException, RequestException
from app.utils.logger.logger import logger
from app.utils.maths.sogo_hash import get_unique_token, HASH_SIZE_DOMAIN
from app.utils import errors as err


if TYPE_CHECKING:
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.manager.db.ClientSQL import ClientSQL
    from app.utils.api.paginate_sort_filter import CollectionPaginateArgs


def _compute_diff(merged: dict, defaults: dict) -> dict:
    """
    Compute the diff between merged settings and default settings.
    Returns only the keys/values that differ from the defaults.

    :param merged: The full merged settings dict (defaults + domain-specific)
    :type merged: dict
    :param defaults: The default settings dict
    :type defaults: dict
    :return: Dict containing only the domain-specific overrides
    :rtype: dict
    """
    diff: dict = {}
    for key, value in merged.items():
        if key not in defaults:
            diff[key] = value
        elif isinstance(value, dict) and isinstance(defaults[key], dict):
            sub_diff = _compute_diff(value, defaults[key])
            if sub_diff:
                diff[key] = sub_diff
        elif value != defaults[key]:
            diff[key] = value
    return diff

class ModuleAdminConfig:
    """
    Module to handle systems, domains and rules settings
    """
    def __init__(self, process_settings: ProcessSetting):
        """
        Initialize the admin config module

        :param process_settings: Process settings containing database configuration
        :type process_settings: ProcessSetting
        """
        self.sogo_db_manager: ClientSQL = get_sogo6_database(process_settings)

    def get_dynamic_form_settings(self) -> dict:
        """
        Return the full dictionnary with the dynamic form format

        :return: The full dynamic form
        :rtype: dict
        """
        full_form: dict = {}
        #System settings
        full_form["system"] = []
        for schema in get_all_system_schemas():
            full_form["system"].append(create_dynamic_dict_for_settings(schema()))

        #Domain settings
        full_form["domain"] = []
        for schema in get_all_domain_schemas():
            full_form["domain"].append(create_dynamic_dict_for_settings(schema()))

        #User default settings
        full_form["user"] = []
        for schema in get_all_user_settings_schema():
            full_form["user"].append(create_dynamic_dict_for_settings(schema()))

        #Debug settings
        full_form["debug"] = []
        for schema in get_all_debug_schemas():
            full_form["debug"].append(create_dynamic_dict_for_settings(schema()))

        return full_form

    def _get_setting_from_table_settings(self, columns: list[Column]) -> tuple:
        """
        Generic function that fetch, test and return the configuration/dict
        found in the `column_table` of table `TABLE_SETTINGS`

        This table should only be one row

        :param column_name: name of the colum from `TABLE_SETTINGS` to fetch the data
        :type column_name: str
        :raises AggravatedException: if `TABLE_SETTINGS` has more than one row
        :return: the data found in the column. Can be empty if this is the first time setting up SOGo
        :rtype: dict
        """
        self.sogo_db_manager.connect_if_needed()

        #Get the current system settings, purposely put a "true" condition to check if there is only 1 row.
        cond_select = NotEqualCondition(param_name=tbl.COL_SETTINGS_UNIQUE.name, param_value=0)
        result  = list(self.sogo_db_manager.select_from_table(table=tbl.TABLE_SETTINGS,
                                               columns=columns,
                                               condition=cond_select))
        size = len(result)
        if size > 1:
            #There is more than one row in table tbl.TABLE_SETTINGS which is not normal
            logger.error("Table %s has more than one row (%s}) which is not normal. Please check manually this table", tbl.TABLE_SETTINGS.name ,size)
            raise AggravatedException(f"Table {tbl.TABLE_SETTINGS.name} has more than one row ({size}) which is not normal. Please check manually this table")

        if size == 0:
            #Empty, this is the first time SOGo is configured.
            logger.warning("Table %s is empty, which is normal if this is the first time you use SOGo", tbl.TABLE_SETTINGS.name)
            return tuple({} for _ in columns)

        ret = result[0]

        return ret


    def get_version(self) -> str | None:
        """
        Return the version stored in the database

        :return: The version, None if there is none (SOGo not configured yet)
        :rtype: str | None
        """
        # An empty table gives an empty dict
        return self._get_setting_from_table_settings([tbl.COL_SETTINGS_VERSION])[0] or None

    def set_version(self, version: str) -> None:
        """
        Store the version in the database

        :param version: Version to store
        :type version: str
        :raises AggravatedException: if the version could not be stored
        """
        self.sogo_db_manager.connect_if_needed()

        cond_update = EqualCondition(param_name=tbl.COL_SETTINGS_UNIQUE.name, param_value=1)
        ret = self.sogo_db_manager.update_in_table(table_name=tbl.TABLE_SETTINGS.name,
                                                   column_tuple=(tbl.COL_SETTINGS_VERSION.name,),
                                                   values_list=[version],
                                                   condition=cond_update)
        # MariaDB may count 0 updated row when the value was already the same
        if ret != 1 and self.get_version() != version:
            raise AggravatedException(f"Could not store the version {version} in table {tbl.TABLE_SETTINGS.name}")

    def close(self) -> None:
        """
        Close the connection to the database
        """
        self.sogo_db_manager.close()

    def get_system_settings(self) -> dict:
        """
        Return the system settings or an empty dict if there is not

        :return: dict with current system settings
        :rtype: dict
        """

        return self._get_setting_from_table_settings([tbl.COL_SETTINGS_SYSTEM])[0]

    def get_default_domain_settings(self) -> dict:
        """
        Return the default domain settings or an empty dict if there is not

        :return: dict with current default domain settings
        :rtype: dict
        """

        return self._get_setting_from_table_settings([tbl.COL_SETTINGS_DOMAIN_DEFAULT])[0]

    def get_user_default_settings(self) -> dict:
        """
        Return the global default user preferences or an empty dict if there is not

        :return: dict with current global default user preferences
        :rtype: dict
        """
        return self._get_setting_from_table_settings([tbl.COL_SETTINGS_USER_DEFAULT])[0] or {}

    def get_debug_settings(self) -> dict:
        """
        Return the debug settings in force (logger levels and traced users) or an empty dict if there is not.
        Ended levels and traces are shown as they apply: levels back to WARNING, traces removed

        :return: dict with current debug settings
        :rtype: dict
        """
        settings = self._get_setting_from_table_settings([tbl.COL_SETTINGS_DEBUG])[0] or {}
        prepare_debug_settings(settings, {})
        return settings

    def get_request_settings(self) -> tuple[dict, dict, dict]:
        """
        Return the settings needed by every request, in one query: system, default domain and debug settings

        :return: Tuple containing system settings, default domain settings and debug settings
        :rtype: tuple[dict, dict, dict]
        """
        system, domain_default, debug = self._get_setting_from_table_settings([tbl.COL_SETTINGS_SYSTEM,
                                                                               tbl.COL_SETTINGS_DOMAIN_DEFAULT,
                                                                               tbl.COL_SETTINGS_DEBUG])
        #The debug column is NULL until debug settings are saved
        return system, domain_default, debug or {}

    def get_all_domains_settings(self, collection_param: CollectionPaginateArgs) -> tuple[int, list]:
        """Return a list of all domains settings with pagination, sorting and filtering options
        """

        offset = collection_param.first_item
        limit = collection_param.last_item - offset + 1

        # Validation of the requested columns.
        columns = tbl.TABLE_DOMAIN.columns
        if collection_param.fields:
            requested = collection_param.fields.split(",")
            if collection_param.fields_action == "include":
                columns = [c for c in tbl.TABLE_DOMAIN.columns if c.name in requested]
            if collection_param.fields_action == "exclude":
                columns = [c for c in tbl.TABLE_DOMAIN.columns if c.name not in requested]

        # Validation of sorting parameters
        order = Order.ASC if collection_param.sort_order == "asc" else Order.DESC
        sort_column = tbl.TABLE_DOMAIN.get_column_from_name(collection_param.sort_by).name if collection_param.sort_by else None

        # Fetch data from the database
        self.sogo_db_manager.connect()
        cond_select = TrueCondition()
        count = self.sogo_db_manager.count_row_in_table(table_name=tbl.TABLE_DOMAIN.name, condition=cond_select)
        result = list(self.sogo_db_manager.select_from_table(
            table=tbl.TABLE_DOMAIN,
            columns=columns,
            condition=cond_select,
            offset=offset,
            limit=limit,
            sort_by=sort_column,
            order=order,
        ))

        # Process results into a list of dictionaries
        ret = []
        column_names = [c.name for c in columns]
        for record in result:
            record_dict = dict(zip(column_names, record))
            # if "settings" in record_dict:
            #     record_dict["settings"] = json.loads(record_dict["settings"])  # si nécessaire
            ret.append(record_dict)

        return count, ret

    def get_one_domain_setting_diff(self, domain_id: str) -> dict:
        """
        Get the raw stored domain-specific diff for a domain (without merging with defaults).
        Returns an empty dict if the domain has no specific settings.

        :param domain_id: The domain name
        :type domain_id: str
        :return: The raw domain-specific diff dict
        :rtype: dict
        """
        self.sogo_db_manager.connect()
        cond_select = EqualCondition(param_name=tbl.COL_DOMAIN_NAME.name, param_value=domain_id)
        result = list(self.sogo_db_manager.select_from_table(
            table=tbl.TABLE_DOMAIN,
            columns=[tbl.COL_DOMAIN_SETTINGS],
            condition=cond_select
        ))

        if len(result) == 0:
            return {}

        return result[0][0] if result[0][0] else {}

    def get_one_domain_setting(self, domain_id:str) -> dict:
        """
        Get one domain setting for the specified domain ID

        :param domain_id: The domain name/ID
        :type domain_id: str
        :param columns: Database columns to query, defaults to None (all columns)
        :type columns: tuple[Column, ...]|None
        :return: Dictionary containing domain settings
        :rtype: dict
        """
        self.sogo_db_manager.connect()

        #Get the domain setting
        cond_select = EqualCondition(param_name=tbl.COL_DOMAIN_NAME.name, param_value=domain_id)
        result = list(self.sogo_db_manager.select_from_table(table=tbl.TABLE_DOMAIN,
                                               columns=tbl.TABLE_DOMAIN.columns,
                                               condition=cond_select))
        size = len(result)
        if size > 1:
            #There is more than one row which is impossible as the domain_name is not duplicable
            logger.error("Table %s has more than one row (%s}) with the same domain_name: %s. Please check manually this table", tbl.TABLE_DOMAIN.name, size, domain_id)
            raise AggravatedException(f"Table {tbl.TABLE_SETTINGS.name} has more than one row ({size}) with the same domain_name {domain_id}. Please check manually this table")

        default_settings = self.get_default_domain_settings()

        if size == 0:
            #Empty, the resource does not exist
            logger.debug("No domain found for name %s, return the default one", domain_id)
            origins = set_origin_from_settings("default", default_settings, default_settings)
            return {
                "domain_name": "default",
                "settings": default_settings,
                "origin": origins
            }

        ret: dict = {}
        domain_specific_settings: dict = {}
        for idx, col in enumerate(tbl.TABLE_DOMAIN.columns):
            if col.name == tbl.COL_DOMAIN_SETTINGS.name:
                domain_specific_settings = result[0][idx]
            elif col.name == tbl.COL_DOMAIN_USER_DEFAULTS.name:
                #Exposed by its own resource, see get_one_domain_user_default_settings
                continue
            else:
                ret[col.name] = result[0][idx]

        # Dynamically merge: deepcopy defaults then apply domain-specific diff
        merged_settings = deepcopy(default_settings)
        merge_patch(domain_specific_settings, merged_settings)

        # Dynamically recompute origins from the diff vs defaults
        origins = set_origin_from_settings(domain_id, domain_specific_settings, default_settings)

        ret["settings"] = merged_settings
        ret["origin"] = origins

        return ret

    def _update_setting_in_table_settings(self, new_param: dict, column: Column, get_schema: Callable,
                                          prepare: Callable[[dict, dict], None] | None = None) -> tuple[str, dict]:
        """
        new_param is expected to be of JSON merge patch.
        If the subparent allows multiple entrees, it should be a dict key=uid, value=dict of param
        {
            subparent1: {
                            setting1.1: value1.1,
                            setting1.2: value1.2,
                        },
            subparent2: {
                            setting2.1: value2.1,
                            setting2.2: value2.2,
                        },
            subparent3: {
                    "uid1": {
                            setting3.0.1: value3.0.1,
                            setting3.0.2: value3.0.2,
                        },
                    "uid2": {
                            setting3.1.1: value3.1.1,
                            setting3.1.2: value3.1.2,
                        }
        }

        :param new_param: values for the settings
        :type new_param: dict
        :param new_param: column name of the settings (either system or domain_default)
        :type new_param: str
        :param prepare: Function changing in place the merged settings before their validation, if any. Gets the
                        merged settings and a copy of the patch
        :type prepare: Callable[[dict, dict], None] | None
        :return: True if everything was ok, False with a string that explains the problem
        :rtype: tuple[bool, str]

        :raises: ValidationError()
        :raises: AggravatedException()
        """

        self.sogo_db_manager.connect()

        #Get the current system settings, purposely put a "true" condition to check if there is only 1 row.
        cond_select = NotEqualCondition(param_name=tbl.COL_SETTINGS_UNIQUE.name, param_value=0)
        result  = list(self.sogo_db_manager.select_from_table(table=tbl.TABLE_SETTINGS,
                                               columns=[column],
                                               condition=cond_select))
        size = len(result)
        if size > 1:
            #There is more than one row in table TABLE_SETTINGS which is not normal
            logger.error("Table %s has more than one row (%s}) which is not normal. Please check manually this table", tbl.TABLE_SETTINGS.name ,size)
            raise AggravatedException(f"Table {tbl.TABLE_SETTINGS.name} has more than one row ({size}) which is not normal", err.ERROR_TABLE_SYSTEM_NOT_UNIQUE)

        ret = -1
        values: dict = {}
        if size == 0:
            #Empty, this is the first time SOGo is configured.
            logger.warning("Table %s is empty, which is normal if this is the first time you use SOGo", tbl.TABLE_SETTINGS.name)
            clean_param: dict = {}
            merge_patch(new_param, clean_param)
            if prepare is not None:
                prepare(clean_param, deepcopy(new_param))
            values = check_data_for_sogo_schemas(clean_param, get_schema)
            values_by_column: dict[str, dict] = {tbl.COL_SETTINGS_SYSTEM.name: {},
                                                 tbl.COL_SETTINGS_DOMAIN_DEFAULT.name: {},
                                                 tbl.COL_SETTINGS_USER_DEFAULT.name: {},
                                                 tbl.COL_SETTINGS_DEBUG.name: {}}
            if column.name not in values_by_column:
                raise BugException(f"Trying to insert an unknown column in {tbl.TABLE_SETTINGS.name}: {column.name}", err.ERROR_BUG_UNKNWON_COLUMN)
            values_by_column[column.name] = values
            values_tuple = [1,
                            __version__,
                            values_by_column[tbl.COL_SETTINGS_SYSTEM.name],
                            values_by_column[tbl.COL_SETTINGS_DOMAIN_DEFAULT.name],
                            values_by_column[tbl.COL_SETTINGS_USER_DEFAULT.name],
                            values_by_column[tbl.COL_SETTINGS_DEBUG.name]]
            ret = self.sogo_db_manager.insert_in_table(table_name=tbl.TABLE_SETTINGS.name,
                                               column_tuple=tuple(tbl.TABLE_SETTINGS.columns_name),
                                               values_tuple=[values_tuple])
        if size == 1:
            #Merge the new data and check it
            #The column may be NULL (e.g. settings_user_default on a database created before this column)
            current_settings: dict = result[0][0] or {}
            merge_patch(new_param, current_settings)
            if prepare is not None:
                prepare(current_settings, deepcopy(new_param))

            values = check_data_for_sogo_schemas(current_settings, get_schema)

            #Update the column
            cond_update = EqualCondition(param_name=tbl.COL_SETTINGS_UNIQUE.name, param_value=1)
            ret = self.sogo_db_manager.update_in_table(table_name=tbl.TABLE_SETTINGS.name,
                                               column_tuple=(column.name,),
                                               values_list=[values],
                                               condition=cond_update)
        if ret != 1:
            #Only one row is supposed to be updated
            logger.error("Something went wrong when updating the system settings, rows updated: %s, should be 1", ret)
            raise BugException(f"Something went wrong when updating the system settings, rows updated: {ret}, should be 1", err.ERROR_TABLE_SYSTEM_NOT_UNIQUE)

        return err.ERROR_NO_ERROR.c, values


    def update_system_settings(self, new_param: dict) -> tuple[str, dict]:
        """
        Method to update/insert the system settings

        :param new_param: values for the settings
        :type new_param: dict
        :return: Return the code error and the new settings values
        :rtype: tuple[int, dict]
        """

        return self._update_setting_in_table_settings(new_param, tbl.COL_SETTINGS_SYSTEM, get_all_system_schemas)

    def update_domain_default_settings(self, new_param: dict) -> tuple[str, dict]:
        """
        Method to update/insert the default domain settings

        :param new_param: values for the settings
        :type new_param: dict
        :return: Return the code error and the new settings values
        :rtype: tuple[int, dict]
        """

        return self._update_setting_in_table_settings(new_param, tbl.COL_SETTINGS_DOMAIN_DEFAULT, get_all_domain_schemas)

    def update_debug_settings(self, new_param: dict) -> tuple[str, dict]:
        """
        Method to update/insert the debug settings (logger levels and traced users).
        A level changed without SOGO_DBG_LOG_EXPIRES_AT lasts 24 h, ended levels go back to WARNING.
        A trace is keyed by the uid of the user, null removes it. Expired traces are removed.
        Workers apply the new settings at their next request.

        :param new_param: values for the settings (JSON merge patch)
        :type new_param: dict
        :return: Return the code error and the new settings values
        :rtype: tuple[int, dict]
        """
        return self._update_setting_in_table_settings(new_param, tbl.COL_SETTINGS_DEBUG, get_all_debug_schemas,
                                                      prepare=prepare_debug_settings)

    def update_user_default_settings(self, new_param: dict) -> tuple[str, dict]:
        """
        Method to update/insert the global default user preferences.
        The stored value is always complete: missing values are filled with the marshmallow defaults.

        :param new_param: values for the settings (JSON merge patch)
        :type new_param: dict
        :return: Return the code error and the new settings values
        :rtype: tuple[str, dict]

        :raises: ValidationError()
        """

        return self._update_setting_in_table_settings(new_param, tbl.COL_SETTINGS_USER_DEFAULT, get_all_user_settings_schema)

    def create_domain_settings(self, new_param: dict) -> tuple[str, dict]:
        """
        Create new domain settings
        """

        self.sogo_db_manager.connect()
        domain_name = new_param["domain_name"]

        domain_cond = EqualCondition(tbl.COL_DOMAIN_NAME.name, domain_name)
        domain_result = list(self.sogo_db_manager.select_from_table(table=tbl.TABLE_DOMAIN,
                                               columns=[tbl.COL_DOMAIN_NAME],
                                               condition=domain_cond))
        if len(domain_result) > 0:
            raise RequestException(f"Domain's name '{domain_name}' already taken", err.ERROR_DOMAIN_NAME_TAKEN)

        domain_description = new_param["domain_description"]
        domain_info = new_param.get("domain_info", {})

        values_default = self.get_default_domain_settings()
        values_new = new_param.get("settings", {})

        origins = set_origin_from_settings(domain_name, values_new, values_default)

        # Validate that the diff is valid by merging with defaults, then store only the diff
        merged = deepcopy(values_default)
        merge_patch(values_new, merged)
        check_data_for_sogo_schemas(merged, get_all_domain_schemas)
        # Store only the domain-specific diff
        diff = values_new

        value_hash = get_unique_token(HASH_SIZE_DOMAIN)

        insert_values = [[value_hash, domain_name, domain_description, domain_info, diff, origins, {}]]
        colums = (tbl.COL_HASH.name, tbl.COL_DOMAIN_NAME.name, tbl.COL_DOMAIN_DESCRIPTION.name, tbl.COL_DOMAIN_INFO.name,
                  tbl.COL_DOMAIN_SETTINGS.name, tbl.COL_DOMAIN_ORIGIN.name, tbl.COL_DOMAIN_USER_DEFAULTS.name)

        #Insert in column
        try:
            row_updated = self.sogo_db_manager.insert_in_table(table_name=tbl.TABLE_DOMAIN.name,
                                            column_tuple=colums,
                                            values_tuple=insert_values)
        except BugException:
            #Means there is a unique violation either for column domain_name
            #(could happen if another request in anoter worker did it at the same time)
            #Or the hash is already taken. Check the log to see which column has a problem.
            #If hash, try to do it again with another token
            value_hash = get_unique_token(HASH_SIZE_DOMAIN+1)
            insert_values[0][0] = value_hash
            row_updated = self.sogo_db_manager.insert_in_table(table_name=tbl.TABLE_DOMAIN.name,
                                            column_tuple=colums,
                                            values_tuple=insert_values)

        if row_updated != 1:
            #Only one row is supposed to be updated
            logger.error("Something went wrong when updating the system settings, rows updated: %s, should be 1", row_updated)
            raise BugException(f"Something went wrong when updating the system settings, rows updated: {row_updated}, should be 1", err.ERROR_TABLE_SYSTEM_NOT_UNIQUE)

        # The merged settings are returned in the API response
        # but only the diff is stored in the database
        merged_settings = deepcopy(values_default)
        merge_patch(diff, merged_settings)

        result = {
            "hash": value_hash,
            "domain_name": domain_name,
            "domain_description": domain_description,
            "domain_info": domain_info,
            "settings": merged_settings,
            "origin": origins,
        }

        return err.ERROR_NO_ERROR.c, result

    def update_one_domain_settings(self, domain_id:str, new_param: dict) -> tuple[str, dict]:
        """
        Method to update the default domain settings

        :param new_param: values for the settings
        :type new_param: dict
        :return: Return the code error and the new settings values
        :rtype: tuple[int, dict]
        """

        self.sogo_db_manager.connect()

        # raise RequestException if domain not found
        stored_data = self.get_one_domain_setting(domain_id)

        merge_patch(new_param, stored_data)

        values_default = self.get_default_domain_settings()

        # stored_data["settings"] is the merged (full) view; we need to recompute the diff
        # by applying new_param on top of the previously merged settings
        # The new diff is: all keys in merged settings that differ from defaults
        merged_settings = stored_data["settings"]
        check_data_for_sogo_schemas(merged_settings, get_all_domain_schemas)

        # Compute the new diff: keep only keys that differ from defaults
        new_diff = _compute_diff(merged_settings, values_default)
        origins = set_origin_from_settings(domain_id, new_diff, values_default)

        update_values = [stored_data["domain_description"], stored_data["domain_info"], new_diff, origins]
        colums = (tbl.COL_DOMAIN_DESCRIPTION.name, tbl.COL_DOMAIN_INFO.name, tbl.COL_DOMAIN_SETTINGS.name, tbl.COL_DOMAIN_ORIGIN.name)

        #Update in column
        cond = EqualCondition(tbl.COL_DOMAIN_NAME.name, domain_id)
        row_updated = self.sogo_db_manager.update_in_table(table_name=tbl.TABLE_DOMAIN.name,
                                            column_tuple=colums,
                                            values_list=update_values,
                                            condition=cond)
        if row_updated != 1:
            #Only one row is supposed to be updated
            logger.error("Something went wrong when updating the domain setting for %s, rows updated: %s, should be 1", domain_id, row_updated)
            raise BugException(f"Something went wrong when updating the system settings, rows updated: {row_updated}, should be 1", err.ERROR_TABLE_SYSTEM_NOT_UNIQUE)

        result = {
            "domain_name": domain_id,
            "domain_description": stored_data["domain_description"],
            "domain_info": stored_data["domain_info"],
            "settings": merged_settings,
            "origin": origins,
        }

        return err.ERROR_NO_ERROR.c, result

    def delete_one_domain_setting(self, domain_id:str) -> int:
        """
        Delete onr 

        :param domain_id: _description_
        :raises RequestException: raise if 0 or more than 1 row would have been deleted
        :type domain_id: str
        """
        self.sogo_db_manager.connect()

        #Just use this method to check if the domain exist
        self.get_one_domain_setting(domain_id)

        cond = EqualCondition(tbl.COL_DOMAIN_NAME.name, domain_id)

        deleted_rows = self.sogo_db_manager.delete_row_in_table(tbl.TABLE_DOMAIN.name, cond, expected_row=1)

        return deleted_rows

    def _get_one_domain_user_default_diff(self, domain_id: str) -> dict | None:
        """
        Get the raw stored diff of the default user preferences for a domain.

        :param domain_id: The domain name
        :type domain_id: str
        :return: The stored diff (empty dict if none), or None if the domain does not exist
        :rtype: dict | None
        """
        self.sogo_db_manager.connect()
        cond_select = EqualCondition(param_name=tbl.COL_DOMAIN_NAME.name, param_value=domain_id)
        result = list(self.sogo_db_manager.select_from_table(table=tbl.TABLE_DOMAIN,
                                                             columns=[tbl.COL_DOMAIN_USER_DEFAULTS],
                                                             condition=cond_select))
        if len(result) == 0:
            return None
        return result[0][0] or {}

    def get_user_default_settings_for_domain(self, domain_id: str) -> dict:
        """
        Return the default user preferences that apply to a new user of this domain:
        the global default user preferences merged with the domain-specific diff.
        If the domain has no specific settings, the global ones are returned.

        :param domain_id: The domain name (can be empty for domainless login)
        :type domain_id: str
        :return: The merged default user preferences
        :rtype: dict
        """
        merged = deepcopy(self.get_user_default_settings())
        domain_diff = self._get_one_domain_user_default_diff(domain_id) if domain_id else None
        if domain_diff:
            merge_patch(domain_diff, merged)
        return merged

    def get_one_domain_user_default_settings(self, domain_id: str) -> dict:
        """
        Get the default user preferences of a domain, with the origin of each value.
        If the domain does not exist, the global default user preferences are returned
        (same behavior as get_one_domain_setting).

        :param domain_id: The domain name
        :type domain_id: str
        :return: Dict with keys domain_name, settings (merged) and origin
        :rtype: dict
        """
        global_settings = self.get_user_default_settings()
        domain_diff = self._get_one_domain_user_default_diff(domain_id)

        if domain_diff is None:
            logger.debug("No domain found for name %s, return the global default user settings", domain_id)
            return {
                "domain_name": "default",
                "settings": global_settings,
                "origin": set_origin_from_settings("default", global_settings, global_settings)
            }

        merged_settings = deepcopy(global_settings)
        merge_patch(domain_diff, merged_settings)
        return {
            "domain_name": domain_id,
            "settings": merged_settings,
            "origin": set_origin_from_settings(domain_id, domain_diff, global_settings)
        }

    def update_one_domain_user_default_settings(self, domain_id: str, new_param: dict) -> tuple[str, dict]:
        """
        Update the default user preferences of a domain.

        new_param is a JSON merge patch applied on the stored diff: a null value removes
        the domain override, so the global value applies again.
        The merged result is validated, and only the diff against the global
        default user preferences is stored.

        :param domain_id: The domain name
        :type domain_id: str
        :param new_param: values for the settings (JSON merge patch)
        :type new_param: dict
        :return: Return the code error and the new settings (merged) with their origin
        :rtype: tuple[str, dict]

        :raises: RequestException() if the domain does not exist
        :raises: ValidationError()
        """
        stored_diff = self._get_one_domain_user_default_diff(domain_id)
        if stored_diff is None:
            raise RequestException(f"Domain '{domain_id}' not found", err.ERROR_DOMAIN_NAME_NOT_FOUND)

        global_settings = self.get_user_default_settings()

        merge_patch(new_param, stored_diff)
        merged_settings = deepcopy(global_settings)
        merge_patch(stored_diff, merged_settings)
        merged_settings = check_data_for_sogo_schemas(merged_settings, get_all_user_settings_schema)

        # Keep only what differs from the global default user preferences
        new_diff = _compute_diff(merged_settings, global_settings)

        cond = EqualCondition(tbl.COL_DOMAIN_NAME.name, domain_id)
        row_updated = self.sogo_db_manager.update_in_table(table_name=tbl.TABLE_DOMAIN.name,
                                                           column_tuple=(tbl.COL_DOMAIN_USER_DEFAULTS.name,),
                                                           values_list=[new_diff],
                                                           condition=cond)
        if row_updated != 1:
            #Only one row is supposed to be updated
            logger.error("Something went wrong when updating the domain user default settings for %s, rows updated: %s, should be 1", domain_id, row_updated)
            raise BugException(f"Something went wrong when updating the domain user default settings, rows updated: {row_updated}, should be 1", err.ERROR_TABLE_SYSTEM_NOT_UNIQUE)

        result = {
            "domain_name": domain_id,
            "settings": merged_settings,
            "origin": set_origin_from_settings(domain_id, new_diff, global_settings),
        }
        return err.ERROR_NO_ERROR.c, result
