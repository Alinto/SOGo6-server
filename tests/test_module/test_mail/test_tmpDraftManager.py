"""Unit tests for TmpDraftManager: the rows of the tmp_draft table and the lock of a draft, held in Redis."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.manager.cache import RedisLock
from app.module.mail.model.TmpDraftManager import TmpDraftManager
from app.utils import errors as err
from app.utils.exceptions import RequestException
from tests._redis_fakes import FakeLockCache

KEY = "a" * 32
LOCK = f"lock:draft:{KEY}"


@pytest.fixture
def cache(monkeypatch):
    """In-memory Redis, and a clock that does not make the tests wait."""
    fake = FakeLockCache()
    monkeypatch.setattr("app.service.sogo_cache", lambda: fake)
    clock = {"now": 0.0}
    def sleep(seconds):
        clock["now"] += seconds
    monkeypatch.setattr(RedisLock, "time", SimpleNamespace(monotonic=lambda: clock["now"], sleep=sleep))
    return fake


def _manager(rows=None, user="alice"):
    """Manager on a fake database whose select returns rows."""
    db = MagicMock()
    db.select_from_table.return_value = list(rows if rows is not None else [("alice", "42")])
    db.insert_in_table.return_value = 1
    db.update_in_table.return_value = 1
    return TmpDraftManager(db, user), db


def test_locked_existing_draft(cache):
    manager, _ = _manager()
    with manager.locked(KEY) as (key, mail_server_uid):
        assert (key, mail_server_uid) == (KEY, "42")
        assert manager.is_locked(KEY) is True
    assert manager.is_locked(KEY) is False


def test_locked_draft_not_yet_on_the_mail_server(cache):
    manager, _ = _manager(rows=[("alice", "")])
    with manager.locked(KEY) as (_key, mail_server_uid):
        assert mail_server_uid is None


def test_locked_new_draft_inserts_its_row(cache):
    manager, db = _manager()
    with manager.locked(None) as (key, mail_server_uid):
        assert len(key) == 32 and mail_server_uid is None
        assert cache.exists_each([f"lock:draft:{key}"]) == [True]
    row = db.insert_in_table.call_args.args[2][0]
    assert row[:4] == [key, "alice", "", False]   # lock_state always False now


def test_locked_released_on_error(cache):
    manager, _ = _manager()
    with pytest.raises(RuntimeError):
        with manager.locked(KEY):
            raise RuntimeError("imap down")
    assert cache.locks == {}


def test_draft_locked_by_another_request(cache):
    cache.hold(LOCK)
    manager, db = _manager()
    with pytest.raises(RequestException) as raised:
        with manager.locked(KEY):
            pytest.fail("entered a locked draft")
    assert raised.value.error == err.ERROR_TMP_DRAFT_LOCKED
    assert cache.acquire_calls == 1          # save_draft fails at once
    db.select_from_table.assert_not_called()


def test_upload_waits_for_the_lock(cache):
    cache.hold(LOCK)
    manager, _ = _manager()
    with pytest.raises(RequestException):
        with manager.locked(KEY, wait_if_locked=True):
            pass
    assert cache.acquire_calls > 1            # retried during LOCK_WAIT


def test_locked_draft_of_another_user(cache):
    manager, _ = _manager(rows=[("bob", "42")])
    with pytest.raises(RequestException) as raised:
        with manager.locked(KEY):
            pass
    assert raised.value.error == err.ERROR_TMP_DRAFT_OWNER_MISMATCH
    assert cache.locks == {}


def test_locked_unknown_draft(cache):
    manager, _ = _manager(rows=[])
    with pytest.raises(RequestException) as raised:
        with manager.locked(KEY):
            pass
    assert raised.value.error == err.ERROR_TMP_DRAFT_NOT_FOUND


def test_list_all_reads_the_locks_in_redis(cache):
    manager, _ = _manager(rows=[(KEY, "42", 100), ("b" * 32, "", 200)])
    cache.hold(LOCK)
    assert manager.list_all() == [
        {"key": KEY, "mail_server_uid": "42", "locked": True, "last_updated": 100},
        {"key": "b" * 32, "mail_server_uid": "", "locked": False, "last_updated": 200},
    ]


def test_set_mail_server_uid(cache):
    manager, db = _manager()
    manager.set_mail_server_uid(KEY, "43")
    columns, values = db.update_in_table.call_args.args[1:3]
    assert columns == ("mail_server_uid", "last_updated") and values[0] == "43"


@pytest.mark.parametrize("bad_key", ["", "a" * 31, "a" * 33, "A" * 32, "g" * 32, "../" + "a" * 29, "a" * 31 + ":"])
def test_key_of_another_form_is_refused_before_any_query(cache, bad_key):
    """The key comes from the URL: anything else than what generate_key makes is 404, before SQL or Redis."""
    manager, db = _manager()
    for call in (lambda: manager.fetch_row(bad_key), lambda: manager.fetch_headers(bad_key),
                 lambda: manager.delete(bad_key), lambda: manager.is_locked(bad_key)):
        with pytest.raises(RequestException) as raised:
            call()
        assert raised.value.error == err.ERROR_TMP_DRAFT_NOT_FOUND
    with pytest.raises(RequestException):
        with manager.locked(bad_key):
            pass
    db.select_from_table.assert_not_called()
    db.delete_row_in_table.assert_not_called()
    assert cache.acquire_calls == 0


def test_generated_keys_pass_the_check():
    manager, _ = _manager()
    manager.check_key(manager.generate_key())


def _module_mail(db, user="alice"):
    """ModuleMail with only what locked_draft_for_send needs (user and database)."""
    from app.module.mail.ModuleMail import ModuleMail  # pylint: disable=import-outside-toplevel
    module = object.__new__(ModuleMail)
    module.user = SimpleNamespace(uid=user)
    module._get_db = lambda: db  # pylint: disable=protected-access
    return module


def test_send_holds_the_draft_lock_until_the_end(cache):
    _, db = _manager()
    module = _module_mail(db)
    with module.locked_draft_for_send(KEY):
        assert cache.exists_each([LOCK]) == [True]
        with pytest.raises(RequestException) as raised:   # a save arriving mid-send
            with TmpDraftManager(db, "alice").locked(KEY):
                pytest.fail("saved a draft being sent")
        assert raised.value.error == err.ERROR_TMP_DRAFT_LOCKED
    assert cache.locks == {}


def test_send_of_a_draft_locked_by_another_request(cache):
    cache.hold(LOCK)
    _, db = _manager()
    with pytest.raises(RequestException) as raised:
        with _module_mail(db).locked_draft_for_send(KEY):
            pytest.fail("sent a locked draft")
    assert raised.value.error == err.ERROR_TMP_DRAFT_LOCKED


def test_send_of_a_draft_of_another_user(cache):
    _, db = _manager(rows=[("bob", "42")])
    with pytest.raises(RequestException):
        with _module_mail(db).locked_draft_for_send(KEY):
            pytest.fail("sent the draft of another user")
    assert cache.locks == {}
