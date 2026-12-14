# -*- coding: utf-8 -*-
"""
Dump the SOGo 6 settings schemas into scripts/migration/sogo6_schema.json.

The SOGo 5 migration script (sogo5_config_migrate.py) must run with the Python standard library
only, so it cannot import marshmallow or pydantic. It reads this JSON snapshot instead, to know
for every SOGo 6 key: its file (process, system, domain, user), its block (subparent), its type,
its allowed values and its default.

Developer tool: it runs in the backend environment (it imports the app schemas).

    poetry run python scripts/migration/dump_sogo6_schema.py           # write the snapshot
    poetry run python scripts/migration/dump_sogo6_schema.py --check   # exit 1 if it is out of date

tests/test_scripts/test_sogo6_schema_snapshot.py fails when the committed snapshot differs from
the schemas, so it cannot drift.
"""

from __future__ import annotations

import argparse
import json
import sys
import typing
from pathlib import Path
from typing import Any, Type

from marshmallow import Schema, fields, validate, missing
from pydantic.fields import FieldInfo

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# pylint: disable=wrong-import-position
from app.config.settings.SogoSchema import SogoSchema
from app.config.settings.SystemSettings import get_all_system_schemas
from app.config.settings.DomainSettings import get_all_domain_schemas
from app.config.settings.UserSettings import get_all_user_settings_schema
from app.config.settings.ProcessSetting import ProcessSetting

SNAPSHOT_PATH = Path(__file__).resolve().parent / "sogo6_schema.json"
SNAPSHOT_VERSION = 1


def _json_value(value: Any) -> Any:
    """
    Return a JSON-friendly copy of a default value (sets and tuples become sorted lists or lists).
    """
    if isinstance(value, (set, frozenset)):
        return sorted(_json_value(v) for v in value)
    if isinstance(value, tuple):
        return [_json_value(v) for v in value]
    if isinstance(value, list):
        return [_json_value(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _json_value(v) for k, v in value.items()}
    return value


def _validators(field: fields.Field) -> list:
    validators = field.validators if hasattr(field, "validators") else []
    return list(validators)


def _field_type(field: fields.Field) -> str:
    # Order matters: Url and Email are String subclasses
    if isinstance(field, fields.Url):
        return "url"
    if isinstance(field, fields.Email):
        return "email"
    if isinstance(field, fields.Boolean):
        return "bool"
    if isinstance(field, fields.Integer):
        return "int"
    if isinstance(field, (fields.Float, fields.Decimal, fields.Number)):
        return "float"
    if isinstance(field, fields.String):
        return "str"
    if isinstance(field, fields.List):
        return "list"
    if isinstance(field, fields.Nested):
        return "object"
    if isinstance(field, fields.Dict):
        return "dict"
    return type(field).__name__.lower()


def describe_field(field: fields.Field) -> dict:
    """
    Describe one marshmallow field: type, default, choices, range, length, pattern, list items.
    """
    entry: dict[str, Any] = {"type": _field_type(field)}
    if field.required:
        entry["required"] = True
    if field.allow_none:
        entry["nullable"] = True
    default = field.load_default
    if default is not missing:
        if callable(default):
            default = default()
        entry["default"] = _json_value(default)
    for validator in _validators(field):
        if isinstance(validator, validate.URL):
            entry["schemes"] = sorted(validator.schemes)
        elif isinstance(validator, validate.OneOf):
            entry["choices"] = _json_value(validator.choices)
        elif isinstance(validator, validate.Range):
            entry["range"] = [validator.min, validator.max]
        elif isinstance(validator, validate.Length):
            entry["length"] = [validator.min, validator.max]
        elif isinstance(validator, validate.Regexp):
            entry["pattern"] = validator.regex.pattern
        elif isinstance(validator, validate.ContainsOnly):
            entry["choices"] = _json_value(validator.choices)
    if isinstance(field, fields.List):
        entry["items"] = describe_field(field.inner)
    if isinstance(field, fields.Nested):
        nested = field.nested
        nested_schema: Any = nested() if isinstance(nested, type) else nested
        entry["fields"] = {name: describe_field(f) for name, f in sorted(nested_schema.fields.items())}
    return entry


def describe_schema(schema_cls: Type[SogoSchema], file_name: str) -> dict:
    """
    Describe one SogoSchema: its block attributes and its fields.
    """
    schema: Schema = schema_cls()
    block: dict[str, Any] = {"file": file_name}
    if schema_cls.is_duplicable:
        block["duplicable"] = True
        block["uid"] = schema_cls.is_uid
    if schema_cls.dependencies:
        block["dependencies"] = {k: list(v) for k, v in sorted(schema_cls.dependencies.items())}
    if schema_cls.is_required:
        block["is_required"] = sorted(schema_cls.is_required)
    if schema_cls.is_secret:
        block["secret"] = sorted(schema_cls.is_secret)
    if schema_cls.case_insensitive:
        block["case_insensitive"] = sorted(schema_cls.case_insensitive)
    block["fields"] = {name: describe_field(f) for name, f in sorted(schema.fields.items())}
    return block


def _annotation_info(annotation: Any) -> dict:
    entry: dict[str, Any] = {}
    origin = typing.get_origin(annotation)
    if origin is typing.Annotated:
        annotation = typing.get_args(annotation)[0]
        origin = typing.get_origin(annotation)
    if origin is typing.Literal:
        choices = list(typing.get_args(annotation))
        entry["type"] = "str"
        entry["choices"] = choices
        return entry
    entry["type"] = {bool: "bool", int: "int", str: "str", float: "float", dict: "dict", list: "list"}.get(
        annotation, str(annotation)
    )
    return entry


def describe_process_field(info: FieldInfo) -> dict:
    """
    Describe one pydantic field of ProcessSetting.
    """
    entry = _annotation_info(info.annotation)
    if info.is_required():
        entry["required"] = True
    else:
        entry["default"] = _json_value(info.get_default(call_default_factory=True))
    for meta in info.metadata:
        for attr, key in (("ge", "min"), ("le", "max"), ("min_length", "min_length"), ("pattern", "pattern")):
            value = getattr(meta, attr, None)
            if value is not None:
                entry[key] = value
    return entry


def build_snapshot() -> dict:
    """
    Build the whole snapshot dict.
    """
    process = {name: describe_process_field(info) for name, info in sorted(ProcessSetting.model_fields.items())}
    blocks: dict[str, dict] = {}
    for file_name, schemas in (
        ("system", get_all_system_schemas()),
        ("domain", get_all_domain_schemas()),
        ("user", get_all_user_settings_schema()),
    ):
        for schema_cls in schemas:
            blocks[schema_cls.subparent] = describe_schema(schema_cls, file_name)
    return {
        "version": SNAPSHOT_VERSION,
        "comment": "Generated by scripts/migration/dump_sogo6_schema.py. Do not edit by hand.",
        "process": process,
        "blocks": dict(sorted(blocks.items())),
    }


def render(snapshot: dict) -> str:
    """
    Serialize the snapshot the way it is committed (stable order, trailing newline).
    """
    return json.dumps(snapshot, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", maxsplit=1)[0])
    parser.add_argument("--check", action="store_true", help="exit 1 if the committed snapshot is out of date")
    parser.add_argument("--out", type=Path, default=SNAPSHOT_PATH, help="output file")
    args = parser.parse_args(argv)

    text = render(build_snapshot())
    if args.check:
        current = args.out.read_text(encoding="utf-8") if args.out.exists() else ""
        if current != text:
            print(f"{args.out} is out of date: run scripts/migration/dump_sogo6_schema.py", file=sys.stderr)
            return 1
        return 0
    args.out.write_text(text, encoding="utf-8")
    print(f"Written {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
