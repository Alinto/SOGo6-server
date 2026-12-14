"""
Helpers to run the SOGo 5 -> SOGo 6 configuration migration in the tests.
"""

import json
from pathlib import Path
from typing import Any

import sogo5_config_migrate as mig

FIXTURES = Path(__file__).resolve().parent / "fixtures"


class Result:
    """Exit code and the files written by one run."""

    def __init__(self, code: int, out: Path):
        self.code = code
        self.out = out

    def json(self, name: str) -> Any:
        return json.loads((self.out / name).read_text(encoding="utf-8"))

    @property
    def domain(self) -> dict:
        return self.json("domain_settings.json")["settings"]

    @property
    def system(self) -> dict:
        return self.json("system_settings.json")["settings"]["SYSTEM_SETTINGS"]

    @property
    def users(self) -> dict:
        return self.json("user_settings.json")["settings"]

    @property
    def report(self) -> dict:
        return self.json("migration_report.json")

    def domain_file(self, name: str) -> dict:
        return self.json(f"domains/{name}.json")

    def entries(self, key: str = "", category: str = "") -> list:
        return [
            e
            for e in self.report["entries"]
            if (not key or key in e["key"].split(", ") or e["key"] == key)
            and (not category or e["category"] == category)
        ]

    def notes(self, key: str) -> str:
        return " ".join(e["note"] for e in self.entries(key))

    def setting(self, key: str) -> Any:
        for block in self.domain.values():
            if key in block:
                return block[key]
        for block in self.users.values():
            if key in block:
                return block[key]
        return self.system.get(key, "<absent>")


def migrate(tmp_path: Path, conf: str, *args: str) -> Result:
    """Write conf to tmp_path/sogo.conf and run the migration (non interactive) into tmp_path/out."""
    conf_path = tmp_path / "sogo.conf"
    conf_path.write_text(conf, encoding="utf-8")
    out = tmp_path / "out"
    code = mig.main(["--config", str(conf_path), "--out", str(out), "--non-interactive", "--force", *args])
    return Result(code, out)
