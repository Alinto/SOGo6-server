from __future__ import annotations

import re
import secrets
import time
from contextlib import contextmanager
from typing import TYPE_CHECKING, Generator

from app.config.db.tables import (
    COL_DRAFT_HEADERS,
    COL_DRAFT_KEY,
    COL_DRAFT_LAST_UPDATED,
    COL_DRAFT_LOCK_STATE,
    COL_DRAFT_MAIL_SERVER_UID,
    COL_DRAFT_OWNER,
    TABLE_DRAFT_STATE,
)
from app.manager.cache.RedisLock import held_locks, redis_lock
from app.utils import constants as cs
from app.utils import redis_keys as rk
from app.utils import errors as err
from app.utils.db.Condition import EqualCondition
from app.utils.exceptions import RequestException

if TYPE_CHECKING:
    from app.manager.db.ClientSQL import ClientSQL

_KEY_RE = re.compile(rf"[0-9a-f]{{{cs.TMP_DRAFT_KEY_SIZE}}}")


class TmpDraftManager:
    """
    Manages the tmp_draft DB table (lookup, limit check) and the lock of a draft.

    The lock is held in Redis (``lock:draft:<key>``, see RedisLock) by the request changing the draft, so two
    requests never write it at the same time, and it expires by itself if the request dies. The lock_state
    column is not used anymore (always False): it stays only because older databases have it NOT NULL.
    """

    #: Seconds a request waits for a draft locked by another one (upload_attachment), before giving up (409).
    LOCK_WAIT: float = 2.0
    #: Seconds the lock of a draft lives if its holder dies: longer than the IMAP save of a draft with attachments.
    LOCK_TTL: float = 120.0
    #: Redis key prefix of the lock of a draft: lock:draft:<tmp_draft key>
    LOCK_KEY_PREFIX: str = rk.LOCK_DRAFT

    def __init__(self, db: ClientSQL, user_uid: str) -> None:
        self._db = db
        self._user_uid = user_uid

    @staticmethod
    def check_key(key: str) -> None:
        """Raise 404 unless *key* has the form of a key made by generate_key (lowercase hex, TMP_DRAFT_KEY_SIZE long).

        The key comes from the request: checked before it is used in a query or in a Redis key.
        """
        if not isinstance(key, str) or not _KEY_RE.fullmatch(key):
            raise RequestException(err.ERROR_TMP_DRAFT_NOT_FOUND.m, error=err.ERROR_TMP_DRAFT_NOT_FOUND)

    @classmethod
    def lock_key(cls, key: str) -> str:
        """Redis key of the lock of the draft *key*."""
        cls.check_key(key)
        return f"{cls.LOCK_KEY_PREFIX}{key}"

    def fetch_row(self, key: str) -> tuple[str, str]:
        """Return ``(owner, mail_server_uid)`` or raise 404."""
        self.check_key(key)
        rows = list(self._db.select_from_table(
            TABLE_DRAFT_STATE,
            [COL_DRAFT_OWNER, COL_DRAFT_MAIL_SERVER_UID],
            EqualCondition(COL_DRAFT_KEY.name, key),
        ))
        if not rows:
            raise RequestException(err.ERROR_TMP_DRAFT_NOT_FOUND.m, error=err.ERROR_TMP_DRAFT_NOT_FOUND)
        return rows[0]  # type: ignore[return-value]

    def fetch_owned(self, key: str) -> str:
        """Return the mail_server_uid of the draft *key*, after checking it belongs to the current user (404, 403)."""
        row_owner, mail_server_uid = self.fetch_row(key)
        self.check_owner(row_owner)
        return mail_server_uid

    def fetch_headers(self, key: str) -> dict:
        """Return the RFC 5322 headers dict stored for *key*, or an empty dict if absent.

        :param key: The tmp_draft key to look up.
        :type key: str
        :return: Dict of headers (e.g. ``{"In-Reply-To": "...", "References": "..."}``)
            or an empty dict when the column is NULL.
        :rtype: dict
        :raises RequestException: 404 if the key does not exist.
        """
        self.check_key(key)
        rows = list(self._db.select_from_table(
            TABLE_DRAFT_STATE,
            [COL_DRAFT_HEADERS],
            EqualCondition(COL_DRAFT_KEY.name, key),
        ))
        if not rows:
            raise RequestException(err.ERROR_TMP_DRAFT_NOT_FOUND.m, error=err.ERROR_TMP_DRAFT_NOT_FOUND)
        headers = rows[0][0]
        return headers if isinstance(headers, dict) else {}

    def check_owner(self, row_owner: str) -> None:
        """Raise 403 if *row_owner* does not match the current user."""
        if row_owner != self._user_uid:
            raise RequestException(err.ERROR_TMP_DRAFT_OWNER_MISMATCH.m, error=err.ERROR_TMP_DRAFT_OWNER_MISMATCH)

    def is_locked(self, key: str) -> bool:
        """Tell if a request holds the lock of the draft right now (a hint: it may change just after)."""
        return held_locks([self.lock_key(key)])[0]

    def generate_key(self) -> str:
        """Return a new random hex key (does **not** write to DB)."""
        return secrets.token_hex(cs.TMP_DRAFT_KEY_SIZE // 2)

    def insert(self, key: str, mail_server_uid: str = "") -> None:
        """Insert a new row (mail_server_uid empty while the draft is not on the mail server yet)."""
        inserted = self._db.insert_in_table(
            TABLE_DRAFT_STATE.name,
            (COL_DRAFT_KEY.name, COL_DRAFT_OWNER.name, COL_DRAFT_MAIL_SERVER_UID.name, COL_DRAFT_LOCK_STATE.name, COL_DRAFT_LAST_UPDATED.name),
            [[key, self._user_uid, mail_server_uid, False, int(time.time())]],
        )
        if inserted != 1:
            raise RequestException(err.ERROR_TMP_DRAFT_INSERT_FAILED.m, error=err.ERROR_TMP_DRAFT_INSERT_FAILED)

    def insert_with_headers(self, key: str, mail_server_uid: str, headers: dict) -> None:
        """Insert a new row with a known mail_server_uid and RFC 5322 threading headers.

        Used by reply/forward flows where the empty IMAP draft is created before the
        tmp_draft row and the threading headers (``In-Reply-To``, ``References``) must
        be persisted so the send layer can inject them later.

        :param key: Opaque unique key for this tmp_draft entry.
        :type key: str
        :param mail_server_uid: UID of the empty draft already appended to Drafts.
        :type mail_server_uid: str
        :param headers: Dict of RFC 5322 headers to store, e.g.
            ``{"In-Reply-To": "<id@host>", "References": "<prev@host> <id@host>"}``.
        :type headers: dict
        :raises RequestException: If the DB insert fails.
        """
        inserted = self._db.insert_in_table(
            TABLE_DRAFT_STATE.name,
            (
                COL_DRAFT_KEY.name,
                COL_DRAFT_OWNER.name,
                COL_DRAFT_MAIL_SERVER_UID.name,
                COL_DRAFT_LOCK_STATE.name,
                COL_DRAFT_HEADERS.name,
                COL_DRAFT_LAST_UPDATED.name,
            ),
            [[key, self._user_uid, mail_server_uid, False, headers, int(time.time())]],
        )
        if inserted != 1:
            raise RequestException(err.ERROR_TMP_DRAFT_INSERT_FAILED.m, error=err.ERROR_TMP_DRAFT_INSERT_FAILED)

    def set_mail_server_uid(self, key: str, new_mail_server_uid: str) -> None:
        """Store the uid of the new version of the draft on the mail server, and the time of the change."""
        updated = self._db.update_in_table(
            TABLE_DRAFT_STATE.name,
            (COL_DRAFT_MAIL_SERVER_UID.name, COL_DRAFT_LAST_UPDATED.name),
            [new_mail_server_uid, int(time.time())],
            EqualCondition(COL_DRAFT_KEY.name, key),
        )
        if updated != 1:
            raise RequestException(err.ERROR_TMP_DRAFT_UPDATE_FAILED.m, error=err.ERROR_TMP_DRAFT_UPDATE_FAILED)

    def list_all(self) -> list[dict]:
        """Return all tmp_draft rows owned by the current user.

        :return: List of dicts with keys ``key``, ``mail_server_uid``, ``locked``, ``last_updated``.
        :rtype: list[dict]
        """
        rows = list(self._db.select_from_table(
            TABLE_DRAFT_STATE,
            [COL_DRAFT_KEY, COL_DRAFT_MAIL_SERVER_UID, COL_DRAFT_LAST_UPDATED],
            EqualCondition(COL_DRAFT_OWNER.name, self._user_uid),
        ))
        locked: list[bool] = held_locks([self.lock_key(row[0]) for row in rows])
        return [
            {"key": row[0], "mail_server_uid": row[1], "locked": is_locked, "last_updated": row[2]}
            for row, is_locked in zip(rows, locked)
        ]

    def delete(self, key: str) -> None:
        """Delete the tmp_draft row identified by *key*.

        :param key: The tmp_draft key to delete.
        :type key: str
        :raises RequestException: If the deletion fails.
        """
        self.check_key(key)
        deleted = self._db.delete_row_in_table(
            TABLE_DRAFT_STATE.name,
            EqualCondition(COL_DRAFT_KEY.name, key),
            expected_row=1,
        )
        if deleted != 1:
            raise RequestException(err.ERROR_TMP_DRAFT_DELETE_FAILED.m, error=err.ERROR_TMP_DRAFT_DELETE_FAILED)

    @contextmanager
    def locked(
        self,
        key: str | None,
        wait_if_locked: bool = False,
    ) -> Generator[tuple[str, str | None], None, None]:
        """Hold the lock of a draft for the block, released when it ends (exception or not).

        With a *key*, the draft must exist and belong to the current user (404, 403); it is read once the
        lock is held, so the block sees the last version saved. Without a key, a new draft row is created.

        :param key: Existing tmp_draft key, or *None* to create a new one.
        :param wait_if_locked: If *True*, wait up to LOCK_WAIT seconds for a draft locked by another request
            (used by ``upload_attachment``). If *False*, fail at once (used by ``save_draft``).
        :raises RequestException: ERROR_TMP_DRAFT_LOCKED (409) if another request holds the draft.
        :return: ``(resolved_key, mail_server_uid)`` where *mail_server_uid* is *None* while the draft is
            not on the mail server yet.
        """
        resolved_key: str = key if key is not None else self.generate_key()
        with redis_lock(self.lock_key(resolved_key), ttl=self.LOCK_TTL, wait=self.LOCK_WAIT if wait_if_locked else 0,
                        error=err.ERROR_TMP_DRAFT_LOCKED):
            if key is None:
                self.insert(resolved_key)
                yield resolved_key, None
            else:
                mail_server_uid: str = self.fetch_owned(resolved_key)
                yield resolved_key, mail_server_uid or None
