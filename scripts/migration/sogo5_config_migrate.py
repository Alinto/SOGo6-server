#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Migrate a SOGo 5 configuration (sogo.conf) to SOGo 6 settings files, with a report.

    sogo5_config_migrate.py --config /etc/sogo/sogo.conf --out ./sogo6-config/

Python standard library only (Python >= 3.9), so it can run on the SOGo 5 host. Copy these files together:
sogo5_config_migrate.py, paramsEquivalence.py (the rule table), sogo6_schema.json (SOGo 6 schemas snapshot) and
sogo5_known_keys.txt (optional).

Stages: parse the plist (OpenStep text or Apple XML) -> rename legacy keys -> resolve the SOGo 5 scopes
(top level, domains, SOGoLoginTypeByDomain) -> transform with the rule table -> questions to the admin ->
SOGo 5 defaults policy -> diff each domain against the default domain -> validate against the SOGo 6 schemas ->
write files and report.

It only reads its inputs and writes files: it never connects to LDAP, SQL, IMAP or a running SOGo 6.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import copy
import difflib
import getpass
import hashlib
import json
import os
import re
import secrets
import sys
import xml.parsers.expat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import paramsEquivalence as pe  # noqa: E402  pylint: disable=wrong-import-position

EXIT_OK, EXIT_STRICT, EXIT_INPUT, EXIT_INTERNAL = 0, 1, 2, 3
DEFAULT_SCOPE_ID = "*"


class InputError(Exception):
    """Bad input: missing file, plist syntax error, bad option. Exit code 2."""


###########################################################################################################
# Stage 1: plist parsers (OpenStep / GNUstep text, Apple XML)
###########################################################################################################


class PDict(dict):
    """Dictionary that remembers the source line of each key ("file:line")."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.lines: Dict[str, str] = {}


@dataclass(frozen=True)
class PlistData:
    """<0fbd 7a> value."""

    data: bytes


@dataclass(frozen=True)
class PlistDate:
    """<*D...> value."""

    text: str


class PlistParser:
    """
    Recursive-descent parser for the OpenStep text format accepted by GNUstep
    (dictionaryWithContentsOfFile:), with GNUstep typed values and C / C++ comments.
    """

    BARE = re.compile(r"[A-Za-z0-9_$+/:.@%\-]+")

    def __init__(self, text: str, filename: str) -> None:
        self.text = text
        self.filename = filename
        self.pos = 0
        self.warnings: List[str] = []
        self.empty: List[Tuple[str, str]] = []  # (key, file:line) of "key = ;": dropped, not stored

    def error(self, expected: str) -> InputError:
        line = self.text.count("\n", 0, self.pos) + 1
        column = self.pos - (self.text.rfind("\n", 0, self.pos) + 1) + 1
        found = self.text[self.pos : self.pos + 10] or "end of file"
        return InputError(f"{self.filename}:{line}:{column}: expected {expected}, found {found!r}")

    def line(self) -> str:
        return f"{self.filename}:{self.text.count(chr(10), 0, self.pos) + 1}"

    def skip(self) -> None:
        while self.pos < len(self.text):
            char = self.text[self.pos]
            if char.isspace():
                self.pos += 1
            elif self.text.startswith("//", self.pos):
                end = self.text.find("\n", self.pos)
                self.pos = len(self.text) if end < 0 else end + 1
            elif self.text.startswith("/*", self.pos):
                end = self.text.find("*/", self.pos + 2)
                if end < 0:
                    raise self.error("end of comment */")
                self.pos = end + 2
            else:
                break

    def parse(self) -> PDict:
        self.skip()
        if not self.text.startswith("{", self.pos):
            raise self.error("{ (the root must be a dictionary)")
        root = self.value()
        self.skip()
        if self.pos != len(self.text):
            raise self.error("end of file")
        return root

    def value(self) -> Any:
        self.skip()
        if self.pos >= len(self.text):
            raise self.error("a value")
        char = self.text[self.pos]
        if char == "{":
            return self.dictionary()
        if char == "(":
            return self.array()
        if char == '"':
            return self.quoted()
        if char == "<":
            return self.data()
        match = self.BARE.match(self.text, self.pos)
        if match:
            self.pos = match.end()
            return match.group(0)
        raise self.error("a value")

    def dictionary(self) -> PDict:
        result = PDict()
        self.pos += 1
        while True:
            self.skip()
            if self.text.startswith("}", self.pos):
                self.pos += 1
                return result
            line = self.line()
            key = self.value()
            if not isinstance(key, str):
                raise self.error("a string key")
            self.skip()
            if not self.text.startswith("=", self.pos):
                raise self.error("=")
            self.pos += 1
            self.skip()
            if self.text.startswith((";", "}"), self.pos):
                # "key = ;" has no value: dropped, the rest of the file is still read
                self.empty.append((key, line))
                if self.text.startswith(";", self.pos):
                    self.pos += 1
                continue
            value = self.value()
            if key in result:
                self.warnings.append(f"duplicate key {key!r} at {result.lines[key]} and {line}: the last one wins")
            result[key] = value
            result.lines[key] = line
            self.skip()
            if self.text.startswith(";", self.pos):
                self.pos += 1
            elif not self.text.startswith("}", self.pos):
                raise self.error("; or }")

    def array(self) -> List[Any]:
        result: List[Any] = []
        self.pos += 1
        while True:
            self.skip()
            if self.text.startswith(")", self.pos):
                self.pos += 1
                return result
            result.append(self.value())
            self.skip()
            if self.text.startswith(",", self.pos):
                self.pos += 1
            elif not self.text.startswith(")", self.pos):
                raise self.error(", or )")

    def quoted(self) -> str:
        self.pos += 1
        out: List[str] = []
        escapes = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "f": "\f", "v": "\v"}
        while True:
            if self.pos >= len(self.text):
                raise self.error('closing "')
            char = self.text[self.pos]
            if char == '"':
                self.pos += 1
                return "".join(out)
            if char != "\\":
                out.append(char)
                self.pos += 1
                continue
            self.pos += 1
            if self.pos >= len(self.text):
                raise self.error("an escape")
            char = self.text[self.pos]
            if char in "uU" and re.match(r"[0-9a-fA-F]{4}", self.text[self.pos + 1 : self.pos + 5]):
                out.append(chr(int(self.text[self.pos + 1 : self.pos + 5], 16)))
                self.pos += 5
            elif char in "01234567":
                match = re.match(r"[0-7]{1,3}", self.text[self.pos :])
                assert match is not None
                out.append(chr(int(match.group(0), 8)))
                self.pos += len(match.group(0))
            else:
                out.append(escapes.get(char, char))
                self.pos += 1

    def data(self) -> Any:
        end = self.text.find(">", self.pos)
        if end < 0:
            raise self.error(">")
        content = self.text[self.pos + 1 : end]
        self.pos = end + 1
        if content.startswith("*"):
            kind, text = content[1:2], content[2:]
            if kind == "I":
                return int(text)
            if kind == "R":
                return float(text)
            if kind == "B":
                return text.strip().upper().startswith("Y")
            if kind == "D":
                return PlistDate(text)
            raise self.error("a GNUstep typed value <*I..>, <*R..>, <*B..> or <*D..>")
        hex_text = re.sub(r"\s", "", content)
        if not re.fullmatch(r"([0-9a-fA-F]{2})*", hex_text):
            raise self.error("hexadecimal data")
        return PlistData(bytes.fromhex(hex_text))


class XmlPlistParser:
    """
    Parser for the Apple XML plist format, also accepted by GNUstep dictionaryWithContentsOfFile:.
    Built on expat (not plistlib) to keep the source line of each key. Same output as PlistParser.
    """

    LEAVES = ("key", "string", "integer", "real", "date", "data")

    def __init__(self, data: bytes, filename: str) -> None:
        self.data = data
        self.filename = filename
        self.warnings: List[str] = []
        self.empty: List[Tuple[str, str]] = []
        # frames: [container, pending key, line of the pending key]
        self.stack: List[List[Any]] = []
        self.root: Optional[PDict] = None
        self.text: List[str] = []
        self.leaf_line = ""
        self.expat = xml.parsers.expat.ParserCreate()

    def where(self) -> str:
        return f"{self.filename}:{self.expat.CurrentLineNumber}"

    def error(self, text: str) -> InputError:
        return InputError(
            f"{self.filename}:{self.expat.CurrentLineNumber}:{self.expat.CurrentColumnNumber + 1}: {text}"
        )

    def parse(self) -> PDict:
        self.expat.StartElementHandler = self.start
        self.expat.EndElementHandler = self.end
        self.expat.CharacterDataHandler = self.characters
        try:
            self.expat.Parse(self.data, True)
        except xml.parsers.expat.ExpatError as exc:
            raise InputError(f"{self.filename}:{exc.lineno}:{exc.offset + 1}: XML error: {exc}") from exc
        if self.root is None:
            raise InputError(f"{self.filename}: no <dict> in the XML plist")
        return self.root

    def start(self, name: str, _attrs: Dict[str, str]) -> None:
        if name == "plist":
            return
        if name == "dict":
            self.stack.append([PDict(), None, ""])
        elif name == "array":
            self.stack.append([[], None, ""])
        elif name in self.LEAVES:
            self.text = []
            self.leaf_line = self.where()
        elif name not in ("true", "false"):
            raise self.error(f"unknown element <{name}>")

    def characters(self, text: str) -> None:
        self.text.append(text)

    def end(self, name: str) -> None:
        if name == "plist":
            return
        if name in ("dict", "array"):
            container, pending, pending_line = self.stack.pop()
            if pending is not None:
                # <key> without value: dropped, as "key = ;" in the OpenStep format
                self.empty.append((pending, pending_line))
            self.add(container)
            return
        text = "".join(self.text)
        self.text = []
        if name == "key":
            if not self.stack or not isinstance(self.stack[-1][0], dict):
                raise self.error("<key> outside a <dict>")
            frame = self.stack[-1]
            if frame[1] is not None:
                self.empty.append((frame[1], frame[2]))
            frame[1], frame[2] = text, self.leaf_line
            return
        self.add(self.leaf(name, text))

    def leaf(self, name: str, text: str) -> Any:
        try:
            if name == "true":
                return True
            if name == "false":
                return False
            if name == "integer":
                return int(text.strip())
            if name == "real":
                return float(text.strip())
            if name == "date":
                return PlistDate(text.strip())
            if name == "data":
                return PlistData(base64.b64decode("".join(text.split()), validate=True))
        except (ValueError, binascii.Error) as exc:
            raise self.error(f"bad <{name}> value {text.strip()!r}") from exc
        return text

    def add(self, value: Any) -> None:
        if not self.stack:
            if not isinstance(value, PDict):
                raise self.error("the root must be a <dict>")
            self.root = value
            return
        frame = self.stack[-1]
        container = frame[0]
        if isinstance(container, list):
            container.append(value)
            return
        key, line = frame[1], frame[2]
        if key is None:
            raise self.error("value without <key> in a <dict>")
        if key in container:
            self.warnings.append(f"duplicate key {key!r} at {container.lines[key]} and {line}: the last one wins")
        container[key] = value
        container.lines[key] = line
        frame[1], frame[2] = None, ""


def plist_format(data: bytes) -> str:
    """openstep, xml or binary, detected from the content as GNUstep does."""
    if data.startswith(b"bplist"):
        return "binary"
    head = data.lstrip(b"\xef\xbb\xbf \t\r\n")
    return "xml" if head.startswith((b"<?xml", b"<!DOCTYPE", b"<plist")) else "openstep"


def parse_plist_file(path: Path) -> Tuple[PDict, List[str], List[Tuple[str, str]]]:
    """
    Parse one plist file (OpenStep text or Apple XML). Returns the root dictionary, the parser warnings
    and the keys without value. An empty file is skipped with a warning, as SOGo 5 does.
    """
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise InputError(f"cannot read {path}: {exc}") from exc
    if not data:
        # SOGoSystemDefaults.m: "Empty file: ... Skipping"
        return PDict(), [f"{path}: empty file, skipped (as SOGo 5 does)"], []
    fmt = plist_format(data)
    if fmt == "binary":
        raise InputError(f"{path}: binary plist not supported, convert it to XML first (plistutil -f xml)")
    if fmt == "xml":
        xml_parser = XmlPlistParser(data, str(path))
        return xml_parser.parse(), xml_parser.warnings, xml_parser.empty
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    parser = PlistParser(text, str(path))
    return parser.parse(), parser.warnings, parser.empty


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


###########################################################################################################
# SOGo 6 schema snapshot
###########################################################################################################


class Schema:
    """Index of sogo6_schema.json: SOGo 6 key -> (file, block, field description)."""

    def __init__(self, data: dict) -> None:
        self.data = data
        self.process: Dict[str, dict] = data["process"]
        self.blocks: Dict[str, dict] = data["blocks"]
        self.keys: Dict[str, Tuple[str, str, dict]] = {}
        for block_name, block in self.blocks.items():
            for key, spec in block["fields"].items():
                self.keys[key] = (block["file"], block_name, spec)

    @classmethod
    def load(cls, path: Path) -> "Schema":
        try:
            return cls(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, KeyError) as exc:
            raise InputError(f"cannot read the SOGo 6 schema snapshot {path}: {exc}") from exc

    def spec(self, key: str) -> Optional[dict]:
        entry = self.keys.get(key)
        return entry[2] if entry else None

    def where(self, key: str) -> Optional[Tuple[str, str]]:
        entry = self.keys.get(key)
        return (entry[0], entry[1]) if entry else None

    def default(self, key: str) -> Any:
        spec = self.spec(key)
        return copy.deepcopy(spec.get("default")) if spec else None

    def has_default(self, key: str) -> bool:
        spec = self.spec(key)
        return spec is not None and "default" in spec

    def choices(self, key: str) -> List[Any]:
        spec = self.spec(key) or {}
        return list(spec.get("choices") or (spec.get("items") or {}).get("choices") or [])

    def secrets(self) -> Set[str]:
        names: Set[str] = set()
        for block in self.blocks.values():
            names.update(block.get("secret", []))
        names.update({"US_DB_PASS", "SOGO_D_SMTP_MASTER_PWD"})
        return names


EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+$")
URL_RE = re.compile(r"^([a-zA-Z][a-zA-Z0-9+.\-]*)://[^\s/?#]+[^\s]*$")


def check_value(spec: dict, value: Any) -> Optional[str]:
    """
    Check one value against a field description of the snapshot. Returns the error, or None.
    """
    kind = spec.get("type")
    if value is None:
        return None if spec.get("nullable") else "null is not allowed"
    if kind == "bool":
        if not isinstance(value, bool):
            return f"{value!r} is not a boolean"
    elif kind == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            return f"{value!r} is not an integer"
    elif kind == "float":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return f"{value!r} is not a number"
    elif kind in ("str", "url", "email"):
        if not isinstance(value, str):
            return f"{value!r} is not a string"
        if kind == "url":
            match = URL_RE.match(value)
            if not match:
                return f"{value!r} is not a valid URL"
            if spec.get("schemes") and match.group(1).lower() not in spec["schemes"]:
                return f"{value!r}: scheme must be one of {', '.join(spec['schemes'])}"
        if kind == "email" and not EMAIL_RE.match(value):
            return f"{value!r} is not a valid email address"
        if spec.get("pattern") and not re.search(spec["pattern"], value):
            return f"{value!r} does not match {spec['pattern']}"
    elif kind == "list":
        if not isinstance(value, list):
            return f"{value!r} is not a list"
        item_spec = spec.get("items") or {}
        for item in value:
            error = check_value(item_spec, item)
            if error:
                return f"item {error}"
        return None
    elif kind == "object":
        if not isinstance(value, dict):
            return f"{value!r} is not an object"
        for name, sub in (spec.get("fields") or {}).items():
            if name not in value:
                if sub.get("required"):
                    return f"missing {name}"
                continue
            error = check_value(sub, value[name])
            if error:
                return f"{name}: {error}"
        return None
    elif kind == "dict":
        if not isinstance(value, dict):
            return f"{value!r} is not a dictionary"
    choices = spec.get("choices")
    if choices is not None and value not in choices:
        shown = ", ".join(map(str, choices[:12])) + (", ..." if len(choices) > 12 else "")
        return f"{value!r} is not one of {shown}"
    value_range = spec.get("range")
    if value_range and isinstance(value, (int, float)) and not isinstance(value, bool):
        low, high = value_range
        if (low is not None and value < low) or (high is not None and value > high):
            return f"{value} is outside {low if low is not None else '-inf'}..{high if high is not None else '+inf'}"
    return None


def compute_diff(merged: dict, defaults: dict) -> dict:
    """Same logic as ModuleAdminConfig._compute_diff: keep only the keys that differ from the defaults."""
    diff: dict = {}
    for key, value in merged.items():
        if key not in defaults:
            diff[key] = value
        elif isinstance(value, dict) and isinstance(defaults[key], dict):
            sub_diff = compute_diff(value, defaults[key])
            if sub_diff:
                diff[key] = sub_diff
        elif value != defaults[key]:
            diff[key] = value
    return diff


def merge_patch(patch: dict, resource: dict) -> None:
    """JSON merge patch, as app.utils.dict.merge_patch."""
    for key, value in patch.items():
        if value is None:
            resource.pop(key, None)
        elif isinstance(value, dict) and isinstance(resource.get(key), dict):
            merge_patch(value, resource[key])
        else:
            resource[key] = copy.deepcopy(value)


###########################################################################################################
# Report
###########################################################################################################


@dataclass
class Entry:
    """One line of the report."""

    key: str
    scope: str
    category: str
    line: str = ""
    targets: List[str] = field(default_factory=list)
    file: str = ""
    notes: List[Tuple[str, str]] = field(default_factory=list)  # (INFO | WARNING | ERROR, text)

    def note(self, level: str, text: str) -> None:
        if (level, text) not in self.notes:
            self.notes.append((level, text))

    def as_json(self) -> dict:
        return {
            "key": self.key,
            "scope": self.scope,
            "file": self.file,
            "line": self.line,
            "category": self.category,
            "targets": self.targets,
            "note": " ".join(text for _, text in self.notes),
            "notes": [{"level": level, "text": text} for level, text in self.notes],
        }


class Report:
    """All the entries, plus the global information of the run."""

    def __init__(self) -> None:
        self.entries: List[Entry] = []
        self.inputs: List[Tuple[str, str]] = []
        self.domains: List[Tuple[str, str, str]] = []  # (SOGo 5 id, SOGo 6 name, how)
        self.secrets_written: List[str] = []
        self.process_missing: List[str] = []
        self.messages: List[Tuple[str, str]] = []  # global (level, text)

    def add(self, entry: Entry) -> Entry:
        self.entries.append(entry)
        return entry

    def counts(self) -> Dict[str, int]:
        counts = {category: 0 for category in pe.CATEGORIES}
        for entry in self.entries:
            counts[entry.category] = counts.get(entry.category, 0) + 1
        return counts

    def warnings(self) -> int:
        return sum(1 for e in self.entries for level, _ in e.notes if level == "WARNING")

    def needs_strict_exit(self) -> bool:
        counts = self.counts()
        return bool(
            counts[pe.UNKNOWN]
            or counts[pe.MANUAL]
            or counts[pe.ERROR]
            or any(level == "ERROR" for level, _ in self.messages)
        )

    def as_json(self) -> dict:
        return {
            "version": 1,
            "inputs": [{"file": f, "sha256": h} for f, h in self.inputs],
            "domains": [{"sogo5_id": i, "sogo6_name": n, "how": h} for i, n, h in self.domains],
            "summary": self.counts(),
            "warnings": self.warnings(),
            "secrets_written": self.secrets_written,
            "process_action_required": self.process_missing,
            "messages": [{"level": level, "text": text} for level, text in self.messages],
            "entries": [e.as_json() for e in self.entries],
        }

    def as_markdown(self) -> str:
        out: List[str] = ["# SOGo 5 -> SOGo 6 configuration migration report", ""]
        out.append("## Summary")
        out.append("")
        out.append("| Category | Count |")
        out.append("|---|---|")
        for category, count in self.counts().items():
            out.append(f"| {category} | {count} |")
        out.append(f"| warnings | {self.warnings()} |")
        out.append("")
        action = [e for e in self.entries if e.category in (pe.ERROR, pe.MANUAL)]
        if action or self.process_missing or any(level == "ERROR" for level, _ in self.messages):
            out.append("### ACTION REQUIRED")
            out.append("")
            for level, text in self.messages:
                if level == "ERROR":
                    out.append(f"- {text}")
            for entry in action:
                text = (
                    "; ".join(t for level, t in entry.notes if level != "INFO")
                    or "; ".join(t for _, t in entry.notes)
                    or entry.category
                )
                out.append(
                    f"- **{entry.category}** `{entry.key}` ({entry.scope}{', ' + entry.line if entry.line else ''})"
                    f": {_md(text)}"
                )
            for name in self.process_missing:
                out.append(f"- `process.conf`: set `{name}`")
            out.append("")
        if self.messages:
            out.append("### Notes")
            out.append("")
            for level, text in self.messages:
                if level != "ERROR":
                    out.append(f"- {level}: {_md(text)}")
            out.append("")
        out.append("## Inputs")
        out.append("")
        for name, digest in self.inputs:
            out.append(f"- `{name}` (sha256 `{digest}`)")
        out.append("")
        if self.domains:
            out.append("## Domains")
            out.append("")
            out.append("| SOGo 5 domain | SOGo 6 domain | How |")
            out.append("|---|---|---|")
            for sogo5_id, name, how in self.domains:
                out.append(f"| `{sogo5_id}` | `{name}` | {how} |")
            out.append("")
        if self.secrets_written:
            out.append("## Secrets written")
            out.append("")
            out.append("Values are never printed. Files with secrets are created with mode 0600.")
            out.append("")
            for name in self.secrets_written:
                out.append(f"- `{name}`")
            out.append("")
        scopes: List[str] = ["System", "Default domain"]
        for entry in self.entries:
            if entry.scope not in scopes:
                scopes.append(entry.scope)
        scopes = [s for s in scopes if any(e.scope == s for e in self.entries)]
        out.append("## Details")
        for scope in scopes:
            out.append("")
            out.append(f"### {scope}")
            out.append("")
            out.append("| SOGo 5 key | Line | Category | SOGo 6 target(s) | Note |")
            out.append("|---|---|---|---|---|")
            for entry in self.entries:
                if entry.scope != scope:
                    continue
                notes = "<br>".join(_md(f"{level}: {text}" if level != "INFO" else text) for level, text in entry.notes)
                targets = ", ".join(f"`{t}`" for t in entry.targets)
                out.append(f"| `{entry.key}` | {entry.line} | {entry.category} | {targets} | {notes} |")
        behaviour = [e for e in self.entries if e.category == pe.BEHAVIOUR_CHANGE]
        if behaviour:
            out.append("")
            out.append("## Behaviour changes")
            out.append("")
            for entry in behaviour:
                out.append(f"- `{entry.key}` ({entry.scope}): {_md('; '.join(t for _, t in entry.notes))}")
        deployment = [e for e in self.entries if e.category == pe.DEPLOYMENT]
        if deployment:
            out.append("")
            out.append("## Deployment hints")
            out.append("")
            for entry in deployment:
                out.append(f"- `{entry.key}`: {_md('; '.join(t for _, t in entry.notes))}")
        out.append("")
        return "\n".join(out)


def _md(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


###########################################################################################################
# Questions (spec section 3.1)
###########################################################################################################


@dataclass
class Question:
    """A value that cannot come from sogo.conf."""

    qid: str
    prompt: str
    target: str
    hint: str = ""
    check: Optional[Callable[[Any], Optional[str]]] = None
    secret: bool = False
    blocking: bool = False
    many: bool = False


HOSTNAME_RE = re.compile(r"^(?=.{1,253}$)(?!-)[A-Za-z0-9-]{1,63}(?<!-)(\.(?!-)[A-Za-z0-9-]{1,63}(?<!-))+$")


def is_hostname(text: str) -> bool:
    """RFC 1123 host name with at least one dot."""
    return bool(HOSTNAME_RE.match(text or ""))


def check_url(value: Any) -> Optional[str]:
    values = value if isinstance(value, list) else [value]
    for item in values:
        if not isinstance(item, str) or not re.match(r"^https?://[^\s/]+", item):
            return f"{item!r} is not an http(s) URL"
    return None


class Answers:
    """Where the answers come from: CLI options, answers file, terminal."""

    def __init__(self, cli: Dict[str, Any], stored: Dict[str, Any], interactive: bool) -> None:
        self.cli = cli
        self.stored = stored
        self.interactive = interactive
        self.values: Dict[str, Any] = {}
        self.used_stored: Set[str] = set()
        self.messages: List[Tuple[str, str]] = []

    def resolve(self, question: Question, ask: bool) -> Any:
        """Return the answer (None if unanswered). ask: allowed to prompt now."""
        if question.qid in self.values:
            return self.values[question.qid]
        answer: Any = None
        if question.qid in self.cli:
            answer = self.cli[question.qid]
        elif question.qid in self.stored and not question.secret:
            answer = self.stored[question.qid]
            error = question.check(answer) if question.check else None
            if error:
                self.messages.append(("WARNING", f"answers file: {question.qid} = {answer!r} rejected ({error})"))
                answer = None
            else:
                self.used_stored.add(question.qid)
        if answer is None and ask and self.interactive:
            answer = self.prompt(question)
        if answer is not None:
            self.values[question.qid] = answer
        return answer

    @staticmethod
    def prompt(question: Question) -> Any:
        hint = f" [hint: {question.hint}]" if question.hint else ""
        many = " (several values: separate them with spaces)" if question.many else ""
        while True:
            text = f"{question.prompt}{hint}{many}: "
            try:
                raw = getpass.getpass(text) if question.secret else input(text)
            except EOFError:
                return None
            raw = raw.strip()
            if not raw:
                return None
            answer: Any = raw.split() if question.many else raw
            error = question.check(answer) if question.check else None
            if not error:
                return answer
            print(f"  {error}", file=sys.stderr)

    def to_store(self, questions: Dict[str, Question]) -> Dict[str, Any]:
        """Answers to save: no secrets; stored answers that no longer match a question are dropped (INFO)."""
        result = {}
        for qid, value in self.values.items():
            question = questions.get(qid)
            if question is not None and not question.secret:
                result[qid] = value
        for qid in self.stored:
            if qid not in questions:
                self.messages.append(("INFO", f"answers file: {qid} matches no question anymore, ignored"))
        return result


###########################################################################################################
# Stage 2 + 3: scopes and transform
###########################################################################################################

TABLES = (("S", pe.system_526), ("D", pe.domain_526), ("U", pe.users_default_526))


def _direct_rule(key: str, target: str) -> pe.Rule:
    def _fn(ctx: "RuleContext") -> Dict[str, Any]:
        value = ctx.get(key)
        if value is None:
            value = pe.SOGO5_DEFAULTS.get(key)
        if value is None:
            return {}
        converted = ctx.convert(target, value, key)
        return {} if converted is None else {target: converted}

    return pe.Rule(targets=(target,), fn=_fn, when_absent=key in pe.SOGO5_DEFAULTS)


class RuleTable:
    """The tables of paramsEquivalence.py indexed: SOGo 5 key -> (Rule, SOGo 5 scope)."""

    def __init__(self) -> None:
        self.key_rule: Dict[str, Tuple[pe.Rule, str]] = {}
        self.rules: List[Tuple[pe.Rule, str, List[str]]] = []  # unique rules in table order, with their keys
        seen: Dict[int, int] = {}
        for scope, table in TABLES:
            for key, value in table.items():
                if isinstance(value, str):
                    rule = _direct_rule(key, value)
                elif isinstance(value, pe.Rule):
                    rule = value
                else:
                    raise TypeError(f"paramsEquivalence: bad value for {key}: {value!r}")
                self.key_rule[key] = (rule, scope)
                if id(rule) in seen:
                    self.rules[seen[id(rule)]][2].append(key)
                else:
                    seen[id(rule)] = len(self.rules)
                    self.rules.append((rule, scope, [key]))

    def known(self, key: str) -> bool:
        return key in self.key_rule


@dataclass
class ScopeInput:
    """The SOGo 5 values of one SOGo 6 scope (default domain, or one domain)."""

    sid: str  # DEFAULT_SCOPE_ID or the SOGo 5 domain id
    title: str
    values_s: Dict[str, Any]  # top level + SOGoLoginTypeByDomain overlay: read by S rules
    values_d: Dict[str, Any]  # top level + domain + overlay: read by D / U rules
    explicit: Set[str]  # keys set in this scope, read by D / U rules (reported here)
    explicit_s: Set[str]  # keys set in this scope, read by S rules (reported here)
    lines: Dict[str, str]
    sources: List[Tuple[Dict[str, Any], str, bool]]  # (SOGo 5 source, line, reported here)


@dataclass
class ScopeOutput:
    """The SOGo 6 values computed for one scope."""

    settings: Dict[str, Dict[str, Any]] = field(default_factory=dict)  # domain blocks
    users: Dict[str, Dict[str, Any]] = field(default_factory=dict)  # user blocks
    system: Dict[str, Any] = field(default_factory=dict)
    provenance: Dict[Tuple[str, ...], Entry] = field(default_factory=dict)


class RuleContext:
    """What a rule function sees (see paramsEquivalence.Rule.fn)."""

    def __init__(
        self,
        migration: "Migration",
        scope: ScopeInput,
        values: Dict[str, Any],
        key: str,
        entry: Entry,
        output: ScopeOutput,
    ) -> None:
        self.migration = migration
        self.scope = scope
        self.values = values
        self.key = key
        self.entry = entry
        self.output = output
        self.category: Optional[str] = None
        self.errors = 0

    # values
    def get(self, key: str) -> Any:
        return self.values.get(key)

    def has(self, key: str) -> bool:
        return self.values.get(key) is not None

    def default(self, target: str) -> Any:
        return self.migration.schema.default(target)

    def choices(self, target: str) -> List[Any]:
        return self.migration.schema.choices(target)

    # messages
    def info(self, text: str) -> None:
        self.entry.note("INFO", text)

    def warn(self, text: str) -> None:
        self.entry.note("WARNING", text)

    def error(self, text: str) -> None:
        self.errors += 1
        self.entry.note("ERROR", text)

    def set_category(self, category: str) -> None:
        self.category = category

    # helpers
    def convert(self, target: str, value: Any, key: str = "") -> Any:
        return self.migration.convert(target, value, key or self.key, self)

    def read_file(self, path: str) -> Tuple[str, str]:
        return self.migration.read_file(path)

    def answer_openid_redirect(self) -> Optional[List[str]]:
        return self.migration.openid_redirect(self.scope)

    def domain_name_for(self, sogo5_id: str) -> str:
        return self.migration.domain_name_for(sogo5_id)

    def domain_name_matches(self, listed: Set[str]) -> bool:
        return self.migration.domain_matches(self.scope, listed, self)

    def auth_type(self) -> str:
        return self.output.settings.get("AUTH_SETTINGS", {}).get("SOGO_D_AUTH_TYPE", "plain")


class SourceContext:
    """What convert_user_source sees."""

    def __init__(self, migration: "Migration", entry: Entry, scope_title: str) -> None:
        self.migration = migration
        self.entry = entry
        self.scope_title = scope_title
        self.errors = 0
        self.extra: List[Entry] = []

    def info(self, text: str) -> None:
        self.entry.note("INFO", text)

    def warn(self, text: str) -> None:
        self.entry.note("WARNING", text)

    def error(self, text: str) -> None:
        self.errors += 1
        self.entry.note("ERROR", text)

    def convert(self, target: str, value: Any, key: str) -> Any:
        return self.migration.convert(target, value, key, self)

    def dropped(self, key: str, rule: pe.Rule) -> None:
        self.extra.append(
            Entry(
                key=key,
                scope=self.entry.scope,
                category=rule.category,
                line=self.entry.line,
                notes=[("WARNING" if rule.warn else "INFO", rule.note)] if rule.note else [],
            )
        )

    def unknown(self, key: str, known: List[str]) -> None:
        guess = difflib.get_close_matches(key, known, n=1, cutoff=0.6)
        hint = f"did you mean {guess[0]}?" if guess else ""
        tag = "sogo5-known" if key in self.migration.sogo5_known else "not-sogo5"
        text = f"{tag}: not migrated" + (f" ({hint})" if hint else "")
        self.extra.append(
            Entry(key=key, scope=self.entry.scope, category=pe.UNKNOWN, line=self.entry.line, notes=[("WARNING", text)])
        )


@dataclass
class Options:
    """Command line options used by the migration (see main)."""

    defaults: str = "sogo5"
    domain_map: Dict[str, str] = field(default_factory=dict)
    files_root: Optional[Path] = None
    openid_redirect: List[str] = field(default_factory=list)
    generate_secrets: bool = True


class Migration:
    """One run of the migration over a merged SOGo 5 configuration."""

    def __init__(
        self,
        root: Dict[str, Any],
        lines: Dict[str, str],
        schema: Schema,
        options: Options,
        answers: Answers,
        sogo5_known: Set[str],
    ) -> None:
        self.root = root
        self.lines = lines
        self.schema = schema
        self.options = options
        self.answers = answers
        self.sogo5_known = sogo5_known
        self.table = RuleTable()
        self.report = Report()
        self.questions: Dict[str, Question] = {}
        self.ask = False  # second pass: questions may be prompted
        self.domain_names: Dict[str, str] = {}
        self.domain_how: Dict[str, str] = {}
        self.outputs: Dict[str, ScopeOutput] = {}
        self.scopes: List[ScopeInput] = []
        self.muted: Set[int] = set()  # entries computed in a scope but reported in another one
        self.default_results: Dict[int, Dict[str, Any]] = {}  # rule -> result in the default domain
        self.default_user: Dict[str, Dict[str, Any]] = {}
        self.system: Dict[str, Any] = {}
        self.domain_files: Dict[str, dict] = {}
        self.domain_user_files: Dict[str, dict] = {}
        self.process: Dict[str, Any] = {}

    # ------------------------------------------------------------------------------------------------ helpers
    def convert(self, target: str, value: Any, key: str, ctx: Any) -> Any:
        """Direct copy with type coercion (spec 6.3), to the type of the SOGo 6 key."""
        spec = self.schema.spec(target)
        if spec is None:
            ctx.error(f"{target} is not a SOGo 6 setting (paramsEquivalence.py must be fixed)")
            return None
        if isinstance(value, (pe_data_types())):
            ctx.error(f"{key}: binary / date plist values are not supported")
            return None
        kind = spec.get("type")
        if kind == "bool":
            return pe.bool_value(value)
        if kind == "int":
            if isinstance(value, (list, dict)):
                ctx.error(f"{key} = {value!r} is not a number")
                return None
            return pe.int_value(value, ctx, key)
        if kind == "float":
            try:
                return float(str(value))
            except ValueError:
                ctx.error(f"{key} = {value!r} is not a number")
                return None
        if kind == "list":
            item_kind = (spec.get("items") or {}).get("type")
            items = pe.str_list(value)
            if item_kind == "int":
                converted = [pe.int_value(item, ctx, key) for item in items]
                return [item for item in converted if item is not None]
            return [self._choice(spec.get("items") or {}, item) for item in items]
        if kind == "dict":
            if not isinstance(value, dict):
                ctx.error(f"{key} must be a dictionary")
                return None
            return dict(value)
        if isinstance(value, (list, dict)):
            ctx.error(f"{key} = {value!r} must be a single value")
            return None
        return self._choice(spec, str(value))

    @staticmethod
    def _choice(spec: dict, value: Any) -> Any:
        """SOGo 5 enums are matched case-insensitively and get the SOGo 6 spelling."""
        for choice in spec.get("choices") or []:
            if isinstance(choice, str) and isinstance(value, str) and choice.lower() == value.lower():
                return choice
        return value

    def read_file(self, path: str) -> Tuple[str, str]:
        full = Path(path)
        if self.options.files_root is not None:
            full = self.options.files_root / path.lstrip("/")
        try:
            return full.read_bytes().decode("utf-8"), ""
        except OSError as exc:
            return "", f"cannot read {full}: {exc.strerror or exc}"
        except UnicodeDecodeError:
            return "", f"{full} is not UTF-8"

    def line(self, key: str, scope_lines: Optional[Dict[str, str]] = None) -> str:
        if scope_lines and key in scope_lines:
            return scope_lines[key]
        return self.lines.get(key, "")

    # ------------------------------------------------------------------------------------------------ names
    def domain_name_for(self, sogo5_id: str) -> str:
        return self.domain_names.get(sogo5_id, sogo5_id)

    def domain_matches(self, scope: ScopeInput, listed: Set[str], ctx: RuleContext) -> bool:
        names = {self.domain_name_for(i).lower() for i in self.domain_names}
        if scope.sid == DEFAULT_SCOPE_ID:
            # users whose mail domain has no domain entry get the default domain settings
            rest = sorted(listed - names)
            if rest:
                ctx.warn(
                    f"SOGoPasswordRecoveryDomains {', '.join(rest)} match no SOGo 6 domain: applied to the "
                    "default domain, which also covers the other mail domains"
                )
            return bool(rest)
        return self.domain_name_for(scope.sid).lower() in listed

    def openid_redirect(self, scope: ScopeInput) -> Optional[List[str]]:
        qid = f"openid_redirect:{scope.sid}"
        name = "the default domain" if scope.sid == DEFAULT_SCOPE_ID else f"SOGo 5 domain {scope.sid}"
        question = Question(
            qid=qid,
            prompt=f"UI URLs allowed after an OpenID login for {name}",
            target="SOGO_D_OPENID_ALLOW_REDIRECT",
            check=check_url,
            many=True,
            blocking=True,
        )
        self.questions[qid] = question
        answer = self.answers.resolve(question, self.ask)
        if answer is None:
            return None
        return answer if isinstance(answer, list) else [answer]

    def resolve_domain_names(self, domain_ids: List[str]) -> None:
        """Spec 5.4: --domain-map, host name id, then the domain_name question; else MANUAL (id kept)."""
        used: Dict[str, str] = {}
        for sogo5_id in domain_ids:
            how = ""
            name: Optional[str] = None
            if sogo5_id in self.options.domain_map:
                name, how = self.options.domain_map[sogo5_id], "--domain-map"
            elif is_hostname(sogo5_id):
                name, how = sogo5_id, "SOGo 5 id is a host name"
            else:
                hints = self.domain_hints(sogo5_id)
                qid = f"domain_name:{sogo5_id}"

                def _check(value: Any, current: str = sogo5_id) -> Optional[str]:
                    if not isinstance(value, str) or not is_hostname(value):
                        return f"{value!r} is not a host name (example.com)"
                    if value.lower() in used and used[value.lower()] != current:
                        return f"{value} is already used by SOGo 5 domain {used[value.lower()]}"
                    return None

                question = Question(
                    qid=qid,
                    prompt=f"SOGo 6 domain name for SOGo 5 domain {sogo5_id!r}",
                    target="domain name",
                    hint=", ".join(hints),
                    check=_check,
                )
                self.questions[qid] = question
                answer = self.answers.resolve(question, self.ask)
                if answer:
                    name, how = str(answer), "answer"
            if name is None:
                name, how = sogo5_id, "MANUAL: not a host name, rename the domain before import"
            if name.lower() in used and used[name.lower()] != sogo5_id:
                self.report.messages.append(
                    ("ERROR", f"SOGo 5 domains {used[name.lower()]} and {sogo5_id} both " f"map to {name}")
                )
            used[name.lower()] = sogo5_id
            self.domain_names[sogo5_id] = name
            self.domain_how[sogo5_id] = how

    def domain_hints(self, sogo5_id: str) -> List[str]:
        """Suggestions for a domain name (never used as the answer): SOGoMailDomain and LDAP baseDN dc= parts."""
        hints: List[str] = []
        dom = (self.root.get("domains") or {}).get(sogo5_id) or {}
        mail_domain = dom.get("SOGoMailDomain", self.root.get("SOGoMailDomain"))
        if isinstance(mail_domain, str) and is_hostname(mail_domain):
            hints.append(mail_domain)
        for src in pe.list_value(dom.get("SOGoUserSources")) + pe.list_value(self.root.get("SOGoUserSources")):
            if isinstance(src, dict) and isinstance(src.get("baseDN"), str):
                parts = re.findall(r"dc=([^,]+)", src["baseDN"], flags=re.IGNORECASE)
                candidate = ".".join(p.strip() for p in parts)
                if is_hostname(candidate) and candidate not in hints:
                    hints.append(candidate)
        return hints

    # ------------------------------------------------------------------------------------------------ scopes
    def build_scopes(self) -> None:
        root = self.root
        top = {k: v for k, v in root.items() if k not in ("domains", "SOGoLoginTypeByDomain")}
        domains = root.get("domains") or {}
        if not isinstance(domains, dict):
            self.report.add(
                Entry(
                    key="domains",
                    scope="System",
                    category=pe.ERROR,
                    line=self.line("domains"),
                    notes=[("ERROR", "domains must be a dictionary")],
                )
            )
            domains = {}
        login_by = root.get("SOGoLoginTypeByDomain") or {}
        if not isinstance(login_by, dict):
            login_by = {}
        if "SOGoLoginTypeByDomain" in root:
            self.report.add(
                Entry(
                    key="SOGoLoginTypeByDomain",
                    scope="System",
                    category=pe.MIGRATED,
                    line=self.line("SOGoLoginTypeByDomain"),
                    targets=["SOGO_D_AUTH_TYPE"],
                    notes=[
                        ("INFO", "login_default -> default domain; other entries -> their domain (see each domain)")
                    ],
                )
            )
        default_overlay, default_overlay_lines = self.login_overlay(login_by.get("login_default"), "login_default")
        values_s = dict(top)
        values_s.update(default_overlay)
        default_explicit = set(top) | set(default_overlay)
        default_lines = dict(self.lines)
        default_lines.update(default_overlay_lines)
        sources = [(s, self.line("SOGoUserSources"), True) for s in pe.list_value(top.get("SOGoUserSources"))]
        self.scopes = [
            ScopeInput(
                DEFAULT_SCOPE_ID,
                "Default domain",
                values_s,
                dict(values_s),
                default_explicit,
                set(default_explicit),
                default_lines,
                sources,
            )
        ]
        ids = list(domains)
        for login_id in login_by:
            if login_id != "login_default" and login_id not in domains:
                ids.append(login_id)
        for sogo5_id in ids:
            dom = domains.get(sogo5_id, PDict())
            if not isinstance(dom, dict):
                self.report.add(
                    Entry(
                        key=f"domains.{sogo5_id}",
                        scope="System",
                        category=pe.ERROR,
                        notes=[("ERROR", "a domain must be a dictionary")],
                    )
                )
                continue
            overlay, overlay_lines = self.login_overlay(login_by.get(sogo5_id), sogo5_id)
            values_s = dict(top)
            values_s.update(default_overlay)
            values_s.update(overlay)
            values_d = dict(top)
            values_d.update({k: v for k, v in dom.items() if k != "SOGoUserSources"})
            values_d.update(default_overlay)
            values_d.update(overlay)
            dom_lines = dict(getattr(dom, "lines", {}))
            dom_lines.update(overlay_lines)
            explicit = (set(dom) - {"SOGoUserSources"}) | set(overlay)
            dom_sources = [
                (s, dom_lines.get("SOGoUserSources", ""), True) for s in pe.list_value(dom.get("SOGoUserSources"))
            ]
            top_sources = [(s, self.line("SOGoUserSources"), False) for s in pe.list_value(top.get("SOGoUserSources"))]
            self.scopes.append(
                ScopeInput(
                    sogo5_id,
                    f"Domain {sogo5_id}",
                    values_s,
                    values_d,
                    explicit,
                    set(overlay),
                    dom_lines,
                    top_sources + dom_sources,
                )
            )
            # S keys inside a domain are ignored by SOGo 5 (spec 5.6)
            for key in dom:
                found = self.table.key_rule.get(key)
                if found and found[1] == "S":
                    targets = ", ".join(found[0].targets) or "it"
                    self.report.add(
                        Entry(
                            key=key,
                            scope=f"Domain {sogo5_id}",
                            category=pe.DROPPED,
                            line=dom_lines.get(key, ""),
                            notes=[
                                (
                                    "WARNING",
                                    f"ignored by SOGo 5 at domain level; SOGo 6 can set "
                                    f"{targets} per domain if you want it",
                                )
                            ],
                        )
                    )

    def login_overlay(self, entry: Any, label: str) -> Tuple[Dict[str, Any], Dict[str, str]]:
        """SOGoLoginTypeByDomain entry -> values overriding the scope keys (spec 5.5)."""
        overlay: Dict[str, Any] = {}
        lines: Dict[str, str] = {}
        if entry is None:
            return overlay, lines
        line = self.line("SOGoLoginTypeByDomain")
        if not isinstance(entry, dict):
            self.report.add(
                Entry(
                    key=f"SOGoLoginTypeByDomain.{label}",
                    scope="System",
                    category=pe.ERROR,
                    line=line,
                    notes=[("ERROR", "an entry must be a dictionary")],
                )
            )
            return overlay, lines
        entry_lines = getattr(entry, "lines", {})
        for key, value in entry.items():
            if key == "type":
                overlay[pe.LOGIN_TYPE_KEY] = value
                lines[pe.LOGIN_TYPE_KEY] = entry_lines.get(key, line)
            elif key in pe.OPENID_KEYS:
                overlay[key] = value
                lines[key] = entry_lines.get(key, line)
            elif key == "imapAuthMech":
                overlay["NGImap4AuthMechanism"] = value
                lines["NGImap4AuthMechanism"] = entry_lines.get(key, line)
            elif key == "smtpAuthMech":
                overlay["SOGoSMTPAuthenticationType"] = value
                lines["SOGoSMTPAuthenticationType"] = entry_lines.get(key, line)
            else:
                self.report.add(
                    Entry(
                        key=f"SOGoLoginTypeByDomain.{label}.{key}",
                        scope="System",
                        category=pe.UNKNOWN,
                        line=entry_lines.get(key, line),
                        notes=[("WARNING", "unknown key in a SOGoLoginTypeByDomain entry")],
                    )
                )
        return overlay, lines

    # ------------------------------------------------------------------------------------------------ transform
    def run_scope(self, scope: ScopeInput) -> ScopeOutput:
        output = ScopeOutput()
        is_default = scope.sid == DEFAULT_SCOPE_ID
        for rule, rule_scope, keys in self.table.rules:
            if rule_scope == "S" and not is_default and not rule.per_domain:
                continue
            values = scope.values_s if rule_scope == "S" else scope.values_d
            presence_keys = list(keys) + list(rule.inputs)
            present = [k for k in presence_keys if values.get(k) is not None]
            explicit = scope.explicit_s if rule_scope == "S" else scope.explicit
            reported = [k for k in present if k in explicit]
            from_default = not present
            if from_default and not rule.when_absent:
                continue
            key = (present or keys)[0]
            display_key = ", ".join(_display_key(k) for k in (reported or keys))
            entry = Entry(
                key=display_key,
                scope=scope.title,
                category=rule.category,
                line=self.line(reported[0], scope.lines) if reported else "",
                targets=list(rule.targets),
            )
            result: Dict[str, Any] = {}
            ctx = RuleContext(self, scope, values, key, entry, output)
            if rule.fn is not None:
                result = rule.fn(ctx) or {}
            elif rule.category == pe.DROPPED and rule.note:
                entry.note("WARNING" if rule.warn else "INFO", rule.note)
            elif rule.note:
                entry.note("INFO", rule.note)
            if rule.fn is not None and rule.category == pe.MIGRATED and rule.note and not result and not entry.notes:
                entry.note("INFO", rule.note)
            if (
                rule.fn is not None
                and rule.category in (pe.DROPPED, pe.MANUAL, pe.NOT_DECIDED, pe.DEPLOYMENT, pe.IGNORED_DEBUG)
                and rule.note
                and not any(t == rule.note for _, t in entry.notes)
            ):
                entry.note("WARNING" if rule.warn else "INFO", rule.note)
            if from_default:
                self.apply_defaults(scope, output, result, keys, entry, is_default)
                continue
            if ctx.category:
                entry.category = ctx.category
            elif ctx.errors and not result:
                entry.category = pe.ERROR
            elif rule.fn is not None and rule.category == pe.MIGRATED and not result:
                if entry.notes:
                    entry.category = pe.DROPPED
                else:
                    entry.note("INFO", "same as the SOGo 6 default: nothing written")
            if result:
                entry.targets = list(result)
            self.store(output, result, entry)
            if is_default:
                self.default_results[id(rule)] = result
            elif rule.per_domain and not reported and result != self.default_results.get(id(rule)):
                # top-level keys that give another value in this domain (D11, SOGoLoginTypeByDomain)
                reported = present
                entry.note("INFO", "value for this domain, computed from the top-level keys")
            if rule_scope == "S" and is_default:
                entry.scope = "System"
            if reported:
                self.report.add(entry)
            else:
                self.muted.add(id(entry))
        self.run_sources(scope, output)
        return output

    def apply_defaults(
        self,
        scope: ScopeInput,
        output: ScopeOutput,
        result: Dict[str, Any],
        keys: List[str],
        entry: Entry,
        is_default: bool,
    ) -> None:
        """Spec section 7: a rule run with all its keys absent gives the SOGo 5 default."""
        kept: Dict[str, Any] = {}
        changed: List[str] = []
        for target, value in result.items():
            if self.schema.has_default(target) and self.schema.default(target) == value:
                continue
            changed.append(target)
            if self.options.defaults == "sogo5":
                kept[target] = value
        if not changed:
            return
        entry.targets = changed
        if self.options.defaults == "sogo5":
            entry.category = pe.DEFAULT_PRESERVED
            values = ", ".join(f"{t} = {json.dumps(result[t])}" for t in changed)
            entry.notes.insert(0, ("INFO", f"not in sogo.conf: SOGo 5 default kept ({values})"))
            self.store(output, kept, entry)
        else:
            entry.category = pe.BEHAVIOUR_CHANGE
            values = ", ".join(
                f"{t} = {json.dumps(result[t])} in SOGo 5, {json.dumps(self.schema.default(t))} " f"in SOGo 6"
                for t in changed
            )
            entry.notes.insert(0, ("INFO", f"not in sogo.conf, SOGo 6 default kept: {values}"))
        entry.key = ", ".join(_display_key(k) for k in keys)
        if is_default:
            self.report.add(entry)

    def store(self, output: ScopeOutput, result: Dict[str, Any], entry: Entry) -> None:
        for target, value in result.items():
            where = self.schema.where(target)
            if where is None:
                entry.note("ERROR", f"{target} is not a SOGo 6 setting (paramsEquivalence.py must be fixed)")
                entry.category = pe.ERROR
                continue
            file_name, block = where
            if file_name == "system":
                output.system[target] = value
            elif file_name == "user":
                output.users.setdefault(block, {})[target] = value
            else:
                output.settings.setdefault(block, {})[target] = value
            output.provenance[(target,)] = entry
            entry.file = ", ".join(sorted(set(filter(None, entry.file.split(", "))) | {file_name}))

    def run_sources(self, scope: ScopeInput, output: ScopeOutput) -> None:
        """Spec 6.5. Top-level sources are computed in every domain too (domain-level keys and D17 can change
        them); the diff keeps only what differs. They are reported once, in the default domain."""
        blocks: Dict[str, Dict[str, Any]] = {}
        for src, line, reported in scope.sources:
            title = f"User source {src.get('id', '?') if isinstance(src, dict) else '?'} ({scope.title})"
            entry = Entry(
                key="SOGoUserSources",
                scope=title,
                category=pe.MIGRATED,
                line=line,
                targets=["USER_SOURCE"],
                file="domain",
            )
            if not isinstance(src, dict):
                entry.category = pe.ERROR
                entry.note("ERROR", "a user source must be a dictionary")
                if reported:
                    self.report.add(entry)
                continue
            ctx = SourceContext(self, entry, scope.title)
            block = pe.convert_user_source(src, scope.values_d, ctx)
            if block is not None and block["US_UID"] in blocks:
                ctx.error(f"duplicate source id {block['US_UID']}: the first one is kept, as in SOGo 5")
                block = None
            if block is None:
                entry.category = pe.ERROR
            else:
                blocks[block["US_UID"]] = block
                for target in block:
                    output.provenance[("USER_SOURCE", block["US_UID"], target)] = entry
            if reported:
                self.report.add(entry)
                for extra in ctx.extra:
                    self.report.add(extra)
            else:
                self.muted.add(id(entry))
        if blocks:
            output.settings["USER_SOURCE"] = blocks

    # ------------------------------------------------------------------------------------------------ unknown keys
    def report_unknown(self) -> None:
        """Keys of the input that are in no table: debug, SOPE, or UNKNOWN (spec 8.1)."""
        known = list(self.table.key_rule) + list(pe.LEGACY_NAMES)
        structural = {"domains", "SOGoLoginTypeByDomain"}

        def classify(key: str, scope: str, line: str) -> None:
            if self.table.known(key) or key in structural:
                return
            if any(p.match(key) for p in pe.DEBUG_PATTERNS):
                self.report.add(
                    Entry(
                        key=key,
                        scope=scope,
                        category=pe.IGNORED_DEBUG,
                        line=line,
                        notes=[("INFO", "debug / logging switch")],
                    )
                )
            elif key.startswith(pe.SOPE_PREFIXES):
                self.report.add(
                    Entry(
                        key=key,
                        scope=scope,
                        category=pe.DEPLOYMENT,
                        line=line,
                        notes=[("INFO", "SOPE framework setting, no SOGo 6 equivalent")],
                    )
                )
            else:
                guess = difflib.get_close_matches(key, known, n=1, cutoff=0.75)
                tag = (
                    "sogo5-known: the rule table must be completed"
                    if key in self.sogo5_known
                    else "not-sogo5: typo or dead key, SOGo 5 ignored it too"
                )
                note = tag + (f" (did you mean {guess[0]}?)" if guess else "")
                self.report.add(Entry(key=key, scope=scope, category=pe.UNKNOWN, line=line, notes=[("WARNING", note)]))

        for key in self.root:
            classify(key, "Default domain", self.line(key))
        for sogo5_id, dom in (self.root.get("domains") or {}).items():
            if isinstance(dom, dict):
                for key in dom:
                    classify(key, f"Domain {sogo5_id}", getattr(dom, "lines", {}).get(key, ""))

    # ------------------------------------------------------------------------------------------------ run
    def transform(self) -> None:
        """Stages 2-3 for every scope, plus the per-domain diff and the validation."""
        self.report = Report()
        self.build_scopes()
        domain_ids = [s.sid for s in self.scopes if s.sid != DEFAULT_SCOPE_ID]
        self.resolve_domain_names(domain_ids)
        for scope in self.scopes:
            if scope.sid != DEFAULT_SCOPE_ID:
                scope.title = f"Domain {self.domain_name_for(scope.sid)}" + (
                    f" (SOGo 5 '{scope.sid}')" if self.domain_name_for(scope.sid) != scope.sid else ""
                )
        for entry in self.report.entries:  # entries created before the names were known
            for scope in self.scopes:
                if entry.scope == f"Domain {scope.sid}":
                    entry.scope = scope.title
        self.outputs = {}
        for scope in self.scopes:
            self.outputs[scope.sid] = self.run_scope(scope)
        self.report_unknown()
        self.finish()

    def finish(self) -> None:
        default = self.outputs[DEFAULT_SCOPE_ID]
        self.validate_values(default, "Default domain")
        self.system = dict(default.system)
        if len(self.scopes) > 1:
            self.system["SOGO_S_DO_DOMAIN"] = True
        self.default_user = default.users
        self.check_required(default.settings, default, "Default domain")
        self.domain_files, self.domain_user_files = {}, {}
        self.report.domains = []
        for scope in self.scopes[1:]:
            output = self.outputs[scope.sid]
            self.validate_values(output, scope.title)
            name = self.domain_name_for(scope.sid)
            settings_diff = compute_diff(output.settings, default.settings)
            merged = copy.deepcopy(default.settings)
            merge_patch(settings_diff, merged)
            self.check_required(merged, output, scope.title)
            self.domain_files[name] = {
                "domain_name": name,
                "domain_description": f"Migrated from SOGo 5 domain '{scope.sid}'",
                "settings": settings_diff,
            }
            user_diff = compute_diff(output.users, default.users)
            if user_diff:
                self.domain_user_files[name] = user_diff
            self.report.domains.append((scope.sid, name, self.domain_how.get(scope.sid, "")))
            if self.domain_how.get(scope.sid, "").startswith("MANUAL"):
                self.report.add(
                    Entry(
                        key=f"domains.{scope.sid}",
                        scope=scope.title,
                        category=pe.MANUAL,
                        line=self.line("domains"),
                        notes=[
                            (
                                "WARNING",
                                "the SOGo 5 domain id is not a host name: answer the "
                                f"domain_name:{scope.sid} question or use --domain-map "
                                f"{scope.sid}=<name>",
                            )
                        ],
                    )
                )
        for key, value in self.system.items():
            spec = self.schema.spec(key)
            error = check_value(spec, value) if spec else None
            if error:
                self.report.add(Entry(key=key, scope="System", category=pe.ERROR, notes=[("ERROR", error)]))

    def validate_values(self, output: ScopeOutput, title: str) -> None:
        """Type, choices, ranges: a value that fails is not written (ERROR on the entry that produced it)."""
        for blocks in (output.settings, output.users):
            for block_name, values in list(blocks.items()):
                if block_name == "USER_SOURCE":
                    for uid, source in values.items():
                        for key in list(source):
                            self._validate_one(output, ("USER_SOURCE", uid, key), key, source, title)
                    continue
                for key in list(values):
                    self._validate_one(output, (key,), key, values, title)
                if not values:
                    del blocks[block_name]

    def _validate_one(self, output: ScopeOutput, prov: Tuple[str, ...], key: str, values: dict, title: str) -> None:
        spec = self.schema.spec(key)
        if spec is None:
            return
        error = check_value(spec, values[key])
        if not error:
            return
        del values[key]
        entry = output.provenance.get(prov)
        text = f"{key}: {error}; not written"
        if entry is None:
            self.report.add(Entry(key=key, scope=title, category=pe.ERROR, notes=[("ERROR", text)]))
            return
        entry.note("ERROR", text)
        entry.category = pe.ERROR
        if id(entry) not in self.muted and entry not in self.report.entries:
            self.report.add(entry)

    def check_required(self, settings: dict, output: ScopeOutput, title: str) -> None:
        """Required fields of duplicable blocks and the is_required / dependencies rules."""
        for block_name, block in self.schema.blocks.items():
            if block["file"] != "domain":
                continue
            fields = block["fields"]
            deps = block.get("dependencies", {})
            data = settings.get(block_name, {})
            items = data.items() if block.get("duplicable") else [("", data)]
            for uid, values in items:
                missing = [k for k, s in fields.items() if s.get("required") and k not in values]
                for key in block.get("is_required", []):
                    if key not in values and key in deps:
                        dep, wanted = deps[key]
                        if values.get(dep, self.schema.default(dep)) == wanted:
                            missing.append(key)
                if not missing:
                    continue
                prov = ("USER_SOURCE", uid, "US_UID") if uid else None
                entry = output.provenance.get(prov) if prov else None
                text = f"missing required {', '.join(missing)}" + (f" in user source {uid}" if uid else "")
                if entry is not None:
                    if id(entry) in self.muted:
                        continue  # top-level source, reported in the default domain
                    entry.note("ERROR", text)
                    entry.category = pe.ERROR
                    if entry not in self.report.entries:
                        self.report.add(entry)
                else:
                    self.report.add(
                        Entry(key=block_name, scope=title, category=pe.ERROR, targets=missing, notes=[("ERROR", text)])
                    )

    # ------------------------------------------------------------------------------------------------ process
    def process_questions(self) -> List[Question]:
        """Spec 9.1: the database and Redis are asked, never derived from sogo.conf (database hints only)."""
        profile = self.root.get("SOGoProfileURL")
        db_hint: Dict[str, str] = {}
        if isinstance(profile, str):
            try:
                url = pe.parse_server(profile)
                db_hint = {
                    "type": {"postgres": "postgresql"}.get(url.scheme, url.scheme),
                    "host": url.host,
                    "port": str(url.port or ""),
                    "user": url.user,
                    "name": (url.path.split("/") or [""])[0],
                }
            except ValueError:
                pass
        ssl_hint = " (SOGo 5 MySQL4SSLEnabled = YES)" if pe.bool_value(self.root.get("MySQL4SSLEnabled")) else ""

        def _int_port(value: Any) -> Optional[str]:
            return None if str(value).isdigit() and 1 <= int(value) <= 65535 else "a port is 1..65535"

        def _db_type(value: Any) -> Optional[str]:
            return None if str(value).lower() in ("postgresql", "mysql") else "postgresql or mysql"

        def _redis(value: Any) -> Optional[str]:
            return None if re.match(r"^(redis|rediss|unix)://", str(value)) else "redis://host:6379/0"

        hint_db = "SOGo 5 database" + ssl_hint
        questions = [
            Question(
                "process:SOGO_P_DB_TYPE",
                "SOGo 6 database type (postgresql or mysql)",
                "SOGO_P_DB_TYPE",
                hint=db_hint.get("type", ""),
                check=_db_type,
            ),
            Question(
                "process:SOGO_P_DB_HOST",
                "SOGo 6 database host",
                "SOGO_P_DB_HOST",
                hint=f"{db_hint['host']} ({hint_db})" if db_hint.get("host") else "",
            ),
            Question(
                "process:SOGO_P_DB_PORT",
                "SOGo 6 database port",
                "SOGO_P_DB_PORT",
                hint=db_hint.get("port", ""),
                check=_int_port,
            ),
            Question("process:SOGO_P_DB_NAME", "SOGo 6 database name", "SOGO_P_DB_NAME", hint=db_hint.get("name", "")),
            Question("process:SOGO_P_DB_USER", "SOGo 6 database user", "SOGO_P_DB_USER", hint=db_hint.get("user", "")),
            Question("process:SOGO_P_DB_PASS", "SOGo 6 database password", "SOGO_P_DB_PASS", secret=True),
            Question("process:SOGO_P_REDIS_URL", "Redis URL", "SOGO_P_REDIS_URL", check=_redis),
        ]
        for question in questions:
            self.questions[question.qid] = question
        return questions

    def resolve_process(self) -> None:
        self.process = {}
        missing = []
        for question in self.process_questions():
            answer = self.answers.resolve(question, self.ask)
            if answer is None:
                missing.append(question.target)
            elif question.target == "SOGO_P_DB_PORT":
                self.process[question.target] = int(answer)
            elif question.target == "SOGO_P_DB_TYPE":
                self.process[question.target] = str(answer).lower()
            else:
                self.process[question.target] = answer
        self.report.process_missing = missing


def pe_data_types() -> tuple:
    return (PlistData, PlistDate)


def _display_key(key: str) -> str:
    return "SOGoLoginTypeByDomain type" if key == pe.LOGIN_TYPE_KEY else key


###########################################################################################################
# Input: merge, legacy names
###########################################################################################################


def load_inputs(
    configs: List[Path], gnustep: Optional[Path], report: Report
) -> Tuple[PDict, Dict[str, str], List[str]]:
    """Shallow merge of the root dictionaries, in order (SOGo 5 addEntriesFromDictionary:)."""
    root = PDict()
    warnings: List[str] = []

    def parse(path: Path) -> PDict:
        data, file_warnings, empty = parse_plist_file(path)
        warnings.extend(file_warnings)
        report.inputs.append((str(path), file_sha256(path)))
        for key, line in empty:
            note = "no value (key = ;): ignored"
            report.add(Entry(key=key, scope="Input", category=pe.DROPPED, line=line, notes=[("INFO", note)]))
        return data

    for path in configs:
        data = parse(path)
        for key, value in data.items():
            root[key] = value
            root.lines[key] = data.lines[key]
    if gnustep is not None:
        data = parse(gnustep)
        sogod = data.get("sogod")
        if isinstance(sogod, dict):
            for key, value in sogod.items():
                root[key] = value
                root.lines[key] = getattr(sogod, "lines", {}).get(key, "")
        else:
            warnings.append(f"{gnustep}: no sogod domain, ignored")
    return root, root.lines, warnings


def rename_legacy(data: PDict, scope: str, report: Report) -> None:
    """Review I.3: old names renamed as SOGo 5 does on load; the current name wins when both are set."""
    lines = getattr(data, "lines", {})
    for old, new in pe.LEGACY_NAMES.items():
        if old not in data:
            continue
        line = lines.get(old, "")
        if new in data:
            report.add(
                Entry(
                    key=old,
                    scope=scope,
                    category=pe.DROPPED,
                    line=line,
                    notes=[("WARNING", f"legacy name of {new}, which is also set: {new} wins")],
                )
            )
        else:
            data[new] = data[old]
            lines[new] = line
            report.add(
                Entry(
                    key=old,
                    scope=scope,
                    category=pe.MIGRATED,
                    line=line,
                    targets=[new],
                    notes=[("INFO", f"{old} renamed to {new}, as SOGo 5 does")],
                )
            )
        del data[old]
        lines.pop(old, None)


###########################################################################################################
# Output
###########################################################################################################


def dotenv_quote(value: Any) -> str:
    if isinstance(value, bool):
        value = "true" if value else "false"
    text = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'


def generate_secrets(enabled: bool) -> Dict[str, str]:
    if not enabled:
        return {
            "SECRET_KEY": "CHANGE_ME_64_hex_chars",
            "SOGO_P_VOUCHER_SECRET": "CHANGE_ME_32_chars_A-Za-z0-9_-",
            "SOGO_AES_ENC_KEY": "CHANGE_ME_base64_of_32_bytes",
            "SOGO_P_ADMIN_PWD": "CHANGE_ME",
            "SOGO_P_MFA_KEY": "CHANGE_ME_at_least_32_chars",
        }
    return {
        "SECRET_KEY": secrets.token_hex(32),
        "SOGO_P_VOUCHER_SECRET": secrets.token_urlsafe(24),
        "SOGO_AES_ENC_KEY": base64.b64encode(secrets.token_bytes(32)).decode("ascii"),
        "SOGO_P_ADMIN_PWD": secrets.token_urlsafe(18),
        "SOGO_P_MFA_KEY": secrets.token_urlsafe(32),
    }


def render_process_conf(
    process: Dict[str, Any], missing: List[str], generated: Dict[str, str], placeholders: bool
) -> str:
    out = [
        "# SOGo 6 process settings, generated by sogo5_config_migrate.py",
        '# Format: KEY="value" (dotenv). Environment variables override this file.',
        "",
    ]

    def line(key: str, value: Any = None) -> None:
        if key in missing:
            out.append(f"# ACTION REQUIRED: set {key}")
            out.append(f"#{key}=")
        else:
            out.append(f"{key}={dotenv_quote(value)}")

    out.append("# Database (asked: SOGo 6 does not have to use the SOGo 5 database)")
    for key in (
        "SOGO_P_DB_TYPE",
        "SOGO_P_DB_HOST",
        "SOGO_P_DB_PORT",
        "SOGO_P_DB_NAME",
        "SOGO_P_DB_USER",
        "SOGO_P_DB_PASS",
    ):
        line(key, process.get(key))
    out.append("")
    out.append("# Redis (replaces memcached)")
    line("SOGO_P_REDIS_URL", process.get("SOGO_P_REDIS_URL"))
    out.append("")
    out.append(
        "# Secrets"
        + (
            " (ACTION REQUIRED: placeholders, replace them)"
            if placeholders
            else " (generated: keep them, data encrypted with them cannot be read without them)"
        )
    )
    for key in ("SECRET_KEY", "SOGO_P_VOUCHER_SECRET", "SOGO_AES_ENC_KEY", "SOGO_P_MFA_KEY"):
        out.append(f"{key}={dotenv_quote(generated[key])}")
    out.append("")
    out.append("# Admin API account")
    out.append(f"SOGO_P_ADMIN={dotenv_quote('admin')}")
    out.append(f"SOGO_P_ADMIN_PWD={dotenv_quote(generated['SOGO_P_ADMIN_PWD'])}")
    out.append("")
    out.append("# Settings loaded at the first start (empty database)")
    out.append(f"SOGO_INIT_SYSTEM_SETTINGS_PATH={dotenv_quote('/etc/sogo/system_settings.json')}")
    out.append(f"SOGO_INIT_DOMAIN_SETTINGS_PATH={dotenv_quote('/etc/sogo/domain_settings.json')}")
    out.append(f"SOGO_INIT_USER_SETTINGS_PATH={dotenv_quote('/etc/sogo/user_settings.json')}")
    out.append("")
    return "\n".join(out)


def dump_json(data: Any) -> str:
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


class Writer:
    """Writes the output files, refusing to overwrite without --force."""

    def __init__(self, out_dir: Path, force: bool) -> None:
        self.out_dir = out_dir
        self.force = force
        self.planned: List[Tuple[Path, str, bool]] = []

    def add(self, relative: str, content: str, secret: bool = False) -> None:
        self.planned.append((self.out_dir / relative, content, secret))

    def check(self) -> None:
        if self.force:
            return
        existing = [str(p) for p, _, _ in self.planned if p.exists() and p.name != "migration_answers.json"]
        if existing:
            raise InputError("output files exist (use --force to overwrite): " + ", ".join(existing))

    def write(self) -> None:
        for path, content, secret in self.planned:
            path.parent.mkdir(parents=True, exist_ok=True)
            if secret:
                fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(content)
                os.chmod(str(path), 0o600)
            else:
                path.write_text(content, encoding="utf-8")


###########################################################################################################
# Optional: validation with the real SOGo 6 schemas (inside the backend container)
###########################################################################################################


def validate_with_app(migration: Migration) -> List[str]:
    """Run check_data_for_sogo_schemas on the output (needs the SOGo 6 backend environment)."""
    root = HERE.parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    # pylint: disable=import-outside-toplevel
    from marshmallow import ValidationError
    from app.config.settings.SogoSchema import check_data_for_sogo_schemas
    from app.config.settings.SystemSettings import get_all_system_schemas
    from app.config.settings.DomainSettings import get_all_domain_schemas
    from app.config.settings.UserSettings import get_all_user_settings_schema

    errors: List[str] = []
    default = migration.outputs[DEFAULT_SCOPE_ID]

    def _check(label: str, data: dict, schemas: Callable) -> None:
        try:
            check_data_for_sogo_schemas(data, schemas)
        except ValidationError as exc:
            errors.append(f"{label}: {exc.messages}")

    _check("system_settings.json", {"SYSTEM_SETTINGS": migration.system}, get_all_system_schemas)
    _check("domain_settings.json", default.settings, get_all_domain_schemas)
    _check("user_settings.json", migration.default_user, get_all_user_settings_schema)
    for name, payload in migration.domain_files.items():
        merged = copy.deepcopy(default.settings)
        merge_patch(payload["settings"], merged)
        _check(f"domains/{name}.json", merged, get_all_domain_schemas)
    for name, diff in migration.domain_user_files.items():
        merged = copy.deepcopy(migration.default_user)
        merge_patch(diff, merged)
        _check(f"domains/{name}.user-default.json", merged, get_all_user_settings_schema)
    return errors


###########################################################################################################
# Main
###########################################################################################################


def parse_args(argv: Optional[List[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="sogo5-config-migrate", description="Migrate a SOGo 5 sogo.conf to SOGo 6 settings files, with a report."
    )
    parser.add_argument(
        "--config",
        action="append",
        type=Path,
        required=True,
        help="SOGo 5 plist; repeatable, merged in order, later wins "
        "(SOGo 5: /etc/sogo/debconf.conf then /etc/sogo/sogo.conf)",
    )
    parser.add_argument(
        "--gnustep-defaults",
        type=Path,
        help="~sogo/GNUstep/Defaults/.GNUstepDefaults; its sogod domain overrides the --config files",
    )
    parser.add_argument("--out", type=Path, help="output directory (created if missing)")
    parser.add_argument("--force", action="store_true", help="overwrite existing output files")
    parser.add_argument("--dry-run", action="store_true", help="write nothing; print the report to stdout")
    parser.add_argument(
        "--defaults",
        choices=("sogo5", "sogo6"),
        default="sogo5",
        help="sogo5 (default): write the SOGo 5 default of an absent key when SOGo 6 differs; "
        "sogo6: keep the SOGo 6 default and report the change",
    )
    parser.add_argument(
        "--domain-map",
        action="append",
        default=[],
        metavar="OLD=NEW",
        help="SOGo 5 domain id -> SOGo 6 domain name (repeatable)",
    )
    parser.add_argument(
        "--files-root",
        type=Path,
        help="prefix for the file paths of sogo.conf (templates, keys): a copy of the SOGo 5 host files",
    )
    parser.add_argument(
        "--openid-redirect",
        action="append",
        default=[],
        metavar="URL",
        help="UI URL allowed after an OpenID login, for every OpenID domain (repeatable)",
    )
    parser.add_argument(
        "--no-generate-secrets",
        action="store_true",
        help="write placeholders instead of random secrets in process.conf",
    )
    parser.add_argument("--strict", action="store_true", help="exit 1 if anything is UNKNOWN, MANUAL or ERROR")
    parser.add_argument("--report-format", choices=("md", "json", "both"), default="both")
    parser.add_argument(
        "--answers",
        type=Path,
        help="answers file of an earlier run (default: <out>/migration_answers.json if it exists)",
    )
    parser.add_argument("--non-interactive", action="store_true", help="never prompt, even on a terminal")
    parser.add_argument("--schema", type=Path, default=HERE / "sogo6_schema.json", help=argparse.SUPPRESS)
    parser.add_argument(
        "--validate-with-app",
        action="store_true",
        help="also validate with the real SOGo 6 schemas (only inside the SOGo 6 backend environment)",
    )
    args = parser.parse_args(argv)
    if not args.dry_run and args.out is None:
        parser.error("--out is required (or use --dry-run)")
    return args


def load_known_keys() -> Set[str]:
    path = HERE / "sogo5_known_keys.txt"
    if not path.exists():
        return set()
    return {
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    }


def run(args: argparse.Namespace) -> int:
    schema = Schema.load(args.schema)
    domain_map: Dict[str, str] = {}
    for item in args.domain_map:
        old, sep, new = item.partition("=")
        if not sep or not old or not new:
            raise InputError(f"--domain-map {item!r}: expected OLD=NEW")
        if not is_hostname(new):
            raise InputError(f"--domain-map {item!r}: {new!r} is not a host name")
        domain_map[old] = new
    for url in args.openid_redirect:
        if check_url(url):
            raise InputError(f"--openid-redirect {url!r} is not an http(s) URL")
    files_root = args.files_root
    options = Options(
        defaults=args.defaults,
        domain_map=domain_map,
        files_root=files_root,
        openid_redirect=list(args.openid_redirect),
        generate_secrets=not args.no_generate_secrets,
    )

    for path in args.config:
        if not path.is_file():
            raise InputError(f"{path} does not exist")
    report0 = Report()
    root, lines, parse_warnings = load_inputs(args.config, args.gnustep_defaults, report0)

    stored: Dict[str, Any] = {}
    answers_path = args.answers or (args.out / "migration_answers.json" if args.out else None)
    if answers_path is not None and answers_path.exists():
        try:
            stored = json.loads(answers_path.read_text(encoding="utf-8")).get("answers", {})
        except (OSError, ValueError) as exc:
            raise InputError(f"cannot read the answers file {answers_path}: {exc}") from exc
    elif args.answers is not None:
        raise InputError(f"{args.answers} does not exist")
    interactive = sys.stdin.isatty() and not args.non_interactive and not args.dry_run
    cli_answers: Dict[str, Any] = {}

    def make_migration(ask: bool, answers: Answers) -> Migration:
        data = copy.deepcopy(root)
        data.lines = dict(lines)  # type: ignore[attr-defined]
        migration = Migration(data, data.lines, schema, options, answers, load_known_keys())  # type: ignore
        migration.ask = ask
        legacy_report = Report()
        rename_legacy(data, "Default domain", legacy_report)
        for sogo5_id, dom in (data.get("domains") or {}).items():
            if isinstance(dom, PDict):
                rename_legacy(dom, f"Domain {sogo5_id}", legacy_report)
        if isinstance(data.get("domains"), dict):
            for sogo5_id, dom in data["domains"].items():
                if isinstance(dom, dict) and not isinstance(dom, PDict):
                    data["domains"][sogo5_id] = PDict(dom)
        migration.transform()
        migration.resolve_process()
        migration.report.inputs = report0.inputs
        migration.report.entries[:0] = copy.deepcopy(report0.entries) + legacy_report.entries
        for warning in parse_warnings:
            migration.report.messages.append(("WARNING", warning))
        return migration

    # first pass: nothing is asked; it lists the questions and the summary
    first = make_migration(False, Answers(dict(cli_answers), stored, False))
    if options.openid_redirect:
        for qid in first.questions:
            if qid.startswith("openid_redirect:"):
                cli_answers[qid] = list(options.openid_redirect)
    answers = Answers(cli_answers, stored, interactive)
    if interactive:
        counts = first.report.counts()
        pending = [
            q for q in first.questions.values() if q.qid not in cli_answers and (q.qid not in stored or q.secret)
        ]
        print(
            "SOGo 5 configuration read. Summary: " + ", ".join(f"{k} {v}" for k, v in counts.items() if v),
            file=sys.stderr,
        )
        if pending:
            print(
                f"{len(pending)} question(s) follow (empty answer: skip, the value is left ACTION REQUIRED).\n"
                "Nothing is final: every answer can be changed later, by editing the generated files "
                "or by running the script again (answers except passwords are kept in migration_answers.json).",
                file=sys.stderr,
            )
    # second pass: with the answers (asked now on a terminal)
    migration = make_migration(True, answers)
    migration.report.messages.extend(answers.messages)
    for qid, question in migration.questions.items():
        if qid.startswith("openid_redirect:") and migration.answers.values.get(qid) is None:
            migration.report.messages.append(
                (
                    "ERROR",
                    f"{question.prompt}: no answer (use --openid-redirect or "
                    "answer on a terminal); SOGO_D_OPENID_ALLOW_REDIRECT is required",
                )
            )

    generated = generate_secrets(options.generate_secrets)
    migration.report.secrets_written = sorted(generated) + sorted(
        k for k in ("SOGO_P_DB_PASS",) if k in migration.process
    )
    secret_keys = schema.secrets()
    for blocks in [migration.outputs[DEFAULT_SCOPE_ID].settings] + [
        d["settings"] for d in migration.domain_files.values()
    ]:
        for block_name, values in blocks.items():
            items = values.values() if block_name == "USER_SOURCE" else [values]
            for item in items:
                for key in item:
                    if key in secret_keys and key not in migration.report.secrets_written:
                        migration.report.secrets_written.append(key)
    if not options.generate_secrets:
        migration.report.messages.append(
            ("ERROR", "process.conf secrets are placeholders (--no-generate-secrets): replace them")
        )

    if args.validate_with_app:
        for error in validate_with_app(migration):
            migration.report.add(
                Entry(key="(validate-with-app)", scope="Validation", category=pe.ERROR, notes=[("ERROR", error)])
            )

    report_md = migration.report.as_markdown()
    report_json = dump_json(migration.report.as_json())
    if args.dry_run:
        print(report_md if args.report_format != "json" else report_json)
        return EXIT_STRICT if args.strict and migration.report.needs_strict_exit() else EXIT_OK

    writer = Writer(args.out, args.force)
    writer.add(
        "process.conf",
        render_process_conf(
            migration.process, migration.report.process_missing, generated, not options.generate_secrets
        ),
        secret=True,
    )
    writer.add("system_settings.json", dump_json({"settings": {"SYSTEM_SETTINGS": migration.system}}))
    writer.add(
        "domain_settings.json", dump_json({"settings": migration.outputs[DEFAULT_SCOPE_ID].settings}), secret=True
    )
    writer.add("user_settings.json", dump_json({"settings": migration.default_user}))
    for name, payload in sorted(migration.domain_files.items()):
        writer.add(f"domains/{name}.json", dump_json(payload), secret=True)
    for name, diff in sorted(migration.domain_user_files.items()):
        writer.add(f"domains/{name}.user-default.json", dump_json(diff))
    if args.report_format in ("md", "both"):
        writer.add("migration_report.md", report_md)
    if args.report_format in ("json", "both"):
        writer.add("migration_report.json", report_json)
    to_store = answers.to_store(migration.questions)
    if to_store:
        writer.add("migration_answers.json", dump_json({"version": 1, "answers": to_store}))
    writer.check()
    writer.write()
    counts = migration.report.counts()
    print(
        f"Written to {args.out}: "
        + ", ".join(f"{k} {v}" for k, v in counts.items() if v)
        + f"; warnings {migration.report.warnings()}. See migration_report.md.",
        file=sys.stderr,
    )
    return EXIT_STRICT if args.strict and migration.report.needs_strict_exit() else EXIT_OK


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    try:
        return run(args)
    except InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INPUT
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return EXIT_INPUT
    except Exception as exc:  # pylint: disable=broad-except
        print(f"internal error: {exc!r}", file=sys.stderr)
        if os.environ.get("SOGO_MIGRATE_DEBUG"):
            raise
        return EXIT_INTERNAL


if __name__ == "__main__":
    sys.exit(main())
