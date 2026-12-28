from typing import Any, Callable, Type
from marshmallow import Schema, validate, validates_schema, pre_load, ValidationError, EXCLUDE

class SogoSchema(Schema):
    """
    Marsmahllow schema used by Sogo for its settings.
    It only adds attributes used to create the dynamic form

    :param subparent: Name of the panel. ex: USER_SOURCE
    :type data: str

    :param dependencies: Use to indicate if a setting is only available if another setting equal a value
                         For example: {"setting2": ("setting1": True)}
                         Means that setting2 is only available if setting1 is True
    :type data: dict[str, tuple[str, Any]]

    :param is_required: If a setting has a dependency and is required, set it here as we can't put "required=True" in the field.
    :type data: set[str]

    :param is_secret: List the settings that are secret or password. Indicates the UI to not show them.
                      Their values (strings) are encrypted in the database, see SettingsSecrets.
    :type data: set[str]

    :param is_duplicable: Notify if this schema can have several blocks or is unique
    :type data: bool

    :param is_uid: If the schema is duplicable, set the key/pram which is unique accross all block
    :type data: str

    :param is_needed_by_ui: Tell that this param should be return to UI for /system and /domain/<domain_name>
    :type data: set

    :param case_insensitive: String settings validated by validate.OneOf whose value is matched
                             ignoring case, then stored with the spelling of the choice.
                             E.g. "PLAIN" or "Plain" is stored as "plain", "none" as "None".
    :type data: set[str]
    """
    subparent = ""
    dependencies: dict[str, tuple[str, Any]] = {}
    is_required: set[str] = set()
    is_secret: set = set()
    is_duplicable: bool = False
    is_uid: str = ""
    is_needed_by_ui: set = set()
    case_insensitive: set[str] = set()

    @pre_load
    def normalize_case_insensitive_choices(self, data: Any, **kwargs: Any) -> Any:
        """
        Replace the value of the case_insensitive settings by the OneOf choice it matches ignoring case.
        A value matching no choice is left as is: the OneOf validator then rejects it.
        """
        if not self.case_insensitive or not isinstance(data, dict):
            return data
        normalized = dict(data)
        for field_name in self.case_insensitive:
            value = normalized.get(field_name)
            field = self.fields.get(field_name)
            if not isinstance(value, str) or field is None or not isinstance(field.validate, validate.OneOf):
                continue
            for choice in field.validate.choices:
                if isinstance(choice, str) and choice.lower() == value.lower():
                    normalized[field_name] = choice
                    break
        return normalized

    @validates_schema
    def validate_required_whith_dependency(self, data: dict, **kwargs: dict) -> None:
        """
        Some fields with dependency can't have the attribute 'required=True'
        as they will be expectedly missing in the data if the dependency is not satidfied.
        We check for them here. 

        :param data: data given to the schema
        :type data: dict
        :raises ValidationError: all the errors with the data
        """
        errors = {}
        for field in self.is_required:
            if field not in data:
                dependency, value = self.dependencies[field]
                if dependency in data and data[dependency] == value:
                    errors[field] = [f"Missing required field as {dependency}={value}"]
        if errors:
            raise ValidationError(errors)

def check_data_for_sogo_schemas(data: dict, get_all_schemas: Callable[[], list[Type[SogoSchema]]]) -> dict:
    """
    Check data that is a dict that represent several sogo schema.
    Meaning the primary key are the subaprents name of each sogo schema.
    And the value are the parameters defined by the sogo schema.

    get_all_schemas must be a function that will return the list of all the sogo schemas involved

    The function will check that each sogo schema is respected

    :raises: ValidationError()
    """
    updated_data = {}
    for schema in get_all_schemas():
        check_schema = schema()
        if check_schema.is_duplicable:
            updated_data_dict: dict = {}
            data_dict: dict[str, dict] = data.get(check_schema.subparent, {})
            for data_uid, data_values in data_dict.items():
                updated_value = check_schema.load(data_values, unknown=EXCLUDE)
                if check_schema.is_uid and updated_value.get(check_schema.is_uid) != data_uid:
                    #The key is the id of the block (e.g. the user source id stored on the ACL rows)
                    raise ValidationError({check_schema.subparent: {data_uid: [f"{check_schema.is_uid} must be the key of the block"]}})
                updated_data_dict[data_uid]=updated_value
            updated_data[check_schema.subparent] = updated_data_dict
        else:
            data_values = data.get(check_schema.subparent, {})
            updated_value = check_schema.load(data_values, unknown=EXCLUDE)
            updated_data[check_schema.subparent] = updated_value
    return updated_data
