"""The Redis keys of app/utils/redis_keys.py never overlap: a key built by one feature can't be built by another."""
from itertools import permutations

import pytest

from app.api.v1.admin.schema.adminUser import AdminUserRevokeBodySchema
from app.utils import redis_keys as rk
from app.utils.maths.sogo_hash import generate_uuid, is_uuid

ENTRIES: dict[str, str] = {name: value for name, value in vars(rk).items()
                           if name.isupper() and isinstance(value, str)}


def test_entries_are_found():
    assert "USER_SESSION" in ENTRIES and "LOCK_RESOURCE" in ENTRIES


def test_no_two_entries_with_the_same_value():
    values = list(ENTRIES.values())
    assert len(values) == len(set(values)), sorted(v for v in values if values.count(v) > 1)


@pytest.mark.parametrize("short, long", [
    (short, long) for short, long in permutations(ENTRIES.items(), 2) if long[1].startswith(short[1])
], ids=lambda entry: entry[0])
def test_no_entry_starts_another_one(short, long):
    """If "jobstate:" and "jobstate:index:user:" both existed, a job id "index:user:alice" from a request would
    reach the job index of alice. Only a namespace may start other entries."""
    assert short[1] in rk.NAMESPACES, f"{short[0]}={short[1]!r} is the start of {long[0]}={long[1]!r}"


def test_namespaces_end_with_a_colon_and_have_children():
    for namespace in rk.NAMESPACES:
        assert namespace.endswith(":")
        assert any(value.startswith(namespace) and value != namespace for value in ENTRIES.values()), namespace


@pytest.mark.parametrize("name, value", ENTRIES.items())
def test_locks_and_only_locks_are_under_lock(name, value):
    if value == rk.LOCK:
        return
    assert name.startswith("LOCK_") == value.startswith(rk.LOCK), f"{name}={value!r}"


def test_the_old_overlap_would_be_caught():
    """The check itself: jobstate: was the start of jobstate:index:user: before the indexes moved to jobindex:."""
    assert "jobindex:user:".startswith(rk.JOB_STATE) is False
    assert "jobstate:index:user:".startswith(rk.JOB_STATE) and rk.JOB_STATE not in rk.NAMESPACES


# ---------- ids from requests, checked before they are used in a key ----------

@pytest.mark.parametrize("value, expected", [
    (generate_uuid(), True),
    ("00000000-0000-4000-8000-000000000001", True),
    ("00000000-0000-4000-8000-00000000000A", False),   # generate_uuid is lowercase
    ("00000000000040008000000000000001", False),
    ("index:user:alice@example.org", False),
    ("", False),
    (None, False),
])
def test_is_uuid(value, expected):
    assert is_uuid(value) is expected


@pytest.mark.parametrize("key, valid", [
    (f"user_session:{generate_uuid()}", True),
    ("user_session:abc", False),
    (f"lock:resource:{generate_uuid()}", False),
    (f"jobstate:{generate_uuid()}", False),
    ("celery", False),
])
def test_admin_revokes_only_session_keys(key, valid):
    errors = AdminUserRevokeBodySchema().validate({"redis_key": [key]})
    assert (not errors) is valid
