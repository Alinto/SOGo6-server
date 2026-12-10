"""
Unit tests for the selection and the execution of the database updates
"""
import importlib

import pytest
from packaging.version import Version

import app.update
from app.update import get_versions_to_update, run_update
from app.utils.exceptions import AggravatedException
from tests.test_update.scripts import update_6_1

TEST_SCRIPTS = "tests.test_update.scripts"


@pytest.mark.parametrize("stored, current, expected", [
    ("6.0.0", "6.0.5", []),               # patch: no update
    ("6.0.0", "6.1.0", ["6.1"]),
    ("6.0.5", "6.1.3", ["6.1"]),          # stored version is not in the list
    ("6.1.0", "6.1.5", []),               # stored version is the last update
    ("6.1.0", "6.2.0", ["6.2"]),          # stored version is in the list: take the next one
    ("6.1.5", "6.2.0", ["6.2"]),          # update_6_1 was already applied
    ("6.0.0", "7.0.0", ["6.1", "6.2", "7.0"]),
    ("6.0.0", "6.2.0", ["6.1", "6.2"]),   # later versions are not applied
    ("7.0.0", "7.1.0", []),
    ("6.0.0a2", "6.1.0", ["6.1"]),
    ("6.0.0", "6.1.0a1", ["6.1"]),        # a pre-release needs the update of its version
    ("6.0.0", "6.1.0rc1", ["6.1"]),
    ("6.1.0rc1", "6.1.0", []),            # already applied by the pre-release
    ("6.1", "6.1.0", []),                 # stored after an update, right before the current version
])
def test_get_versions_to_update(monkeypatch, stored, current, expected):
    # Not in order on purpose
    monkeypatch.setattr(app.update, "LIST_UPDATE_VERSIONS", [Version("7.0"), Version("6.1"), Version("6.2")])
    assert get_versions_to_update(Version(stored), Version(current)) == [Version(v) for v in expected]


def _check_update_versions() -> None:
    """Only major and minor versions, each one with its script in the update package"""
    for version in app.update.LIST_UPDATE_VERSIONS:
        assert version == Version(f"{version.major}.{version.minor}")
        module = importlib.import_module(f"{app.update.UPDATE_PACKAGE}.update_{version.major}_{version.minor}")
        assert callable(module.update)


def test_list_update_versions_is_consistent():
    _check_update_versions()


def test_check_update_versions_with_test_scripts(monkeypatch):
    monkeypatch.setattr(app.update, "LIST_UPDATE_VERSIONS", [Version("6.1")])
    monkeypatch.setattr(app.update, "UPDATE_PACKAGE", TEST_SCRIPTS)
    _check_update_versions()
    monkeypatch.setattr(app.update, "LIST_UPDATE_VERSIONS", [Version("6.2")])
    with pytest.raises(ModuleNotFoundError):
        _check_update_versions()


def test_run_update(monkeypatch):
    monkeypatch.setattr(app.update, "UPDATE_PACKAGE", TEST_SCRIPTS)
    monkeypatch.setattr(update_6_1, "CALLS", [])
    run_update(Version("6.1"))
    assert update_6_1.CALLS == ["update"]


def test_run_update_missing_script():
    with pytest.raises(AggravatedException, match="version 99.1 failed"):
        run_update(Version("99.1"))
