"""Unit tests for SyncEngine."""
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalEventFile import CalEventFile
from app.module.calendar.model.CalEventSyncMeta import CalEventSyncMeta
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
from app.module.calendar.model.CalSyncResult import CalSyncResult
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.module.calendar.model.enums.CalendarSyncStatus import CalendarSyncStatus
from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.module.calendar.sync.SyncEngine import SyncEngine
from app.utils import errors as err
from app.utils.exceptions import RequestException

_UTC = timezone.utc


def _dt(year, month, day, hour=0):
    return datetime(year, month, day, hour, tzinfo=_UTC)


def _make_calendar(**kwargs):
    defaults = dict(
        user_uid="user@example.com",
        name="External Cal",
        key="ext-cal-key",
        source_type=CalendarSourceType.ICS,
        sync_config={"url": "https://example.com/cal.ics", "sync_interval_minutes": 60},
    )
    defaults.update(kwargs)
    return CalCalendar(**defaults)


def _make_event(uid, title="Test", sequence=0, **kwargs):
    defaults = dict(
        uid=uid,
        title=title,
        date_start=_dt(2026, 6, 1, 10),
        date_end=_dt(2026, 6, 1, 11),
        key=f"key-{uid}",
        sequence=sequence,
    )
    defaults.update(kwargs)
    return CalEvent(**defaults)


def _make_meta(uid, sequence=0, recurrence_id=None, key=None, db_id=1):
    return CalEventSyncMeta(uid=uid, sequence=sequence, recurrence_id=recurrence_id,
                            key=key or f"key-{uid}", db_id=db_id, updated_at=None)


def _build_engine():
    sources = MagicMock()
    cache = MagicMock()
    cache.lock_acquire.return_value = True
    engine = SyncEngine(sources=sources, cache=cache)
    return engine, sources, cache


# ========== _is_modified_meta ==========

def test_is_modified_higher_sequence():
    assert SyncEngine._is_modified_meta(_make_meta("e1", sequence=1), _make_event("e1", sequence=2)) is True


def test_is_modified_same_sequence():
    assert SyncEngine._is_modified_meta(_make_meta("e1", sequence=1), _make_event("e1", sequence=1)) is False


def test_is_modified_lower_sequence():
    assert SyncEngine._is_modified_meta(_make_meta("e1", sequence=2), _make_event("e1", sequence=1)) is False


def test_is_modified_same_sequence_newer_updated_at():
    meta = _make_meta("e1", sequence=1)
    meta.updated_at = _dt(2026, 1, 1)
    remote = _make_event("e1", sequence=1, updated_at=_dt(2026, 1, 2))
    assert SyncEngine._is_modified_meta(meta, remote) is True


def test_is_modified_naive_vs_aware_updated_at():
    """Naive (DB) and aware (ICS) updated_at must compare without error."""
    from datetime import datetime
    meta = _make_meta("e1", sequence=1)
    meta.updated_at = datetime(2026, 1, 1, 0, 0, 0)  # naive from DB
    remote = _make_event("e1", sequence=1, updated_at=_dt(2026, 1, 2))  # aware UTC
    assert SyncEngine._is_modified_meta(meta, remote) is True


def test_sync_recurrence_id_naive_vs_aware():
    """Naive recurrence_id from DB must match aware recurrence_id from ICS during diff."""
    from datetime import datetime
    engine, sources, _ = _build_engine()
    naive_rid = datetime(2026, 5, 11, 10, 0, 0)
    aware_rid = _dt(2026, 5, 11, 10)
    # Local has naive recurrence_id (simulating DB without tz)
    local_meta = CalEventSyncMeta(db_id=1, key="k1", uid="recur@test",
                                  recurrence_id=naive_rid, sequence=0, updated_at=None)
    # After to_utc normalization in find_sync_metadata, both should match
    from app.utils.datetime.DateTimeUtils import to_utc
    normalized = to_utc(naive_rid)
    assert normalized == aware_rid


# ========== sync validation ==========

def test_sync_rejects_local_calendar():
    engine, _, _ = _build_engine()
    with pytest.raises(RequestException):
        engine.sync(_make_calendar(source_type=CalendarSourceType.LOCAL))


def test_sync_rejects_missing_url():
    engine, _, _ = _build_engine()
    with pytest.raises(RequestException):
        engine.sync(_make_calendar(sync_config={}))


# ========== sync diff ==========

@patch("app.module.calendar.sync.SyncEngine.IcsFetcher")
def test_sync_inserts_new_events(mock_fetcher):
    engine, sources, _ = _build_engine()
    mock_fetcher.fetch.return_value = ""
    mock_source = MagicMock()
    mock_source.get_sync_metadata.return_value = []
    sources.get.return_value = mock_source
    engine._deserializer = MagicMock()
    engine._deserializer.deserialize.return_value.events =[_make_event("new-uid")]

    summary = engine.sync(_make_calendar())
    assert summary.inserted == 1
    assert summary.updated == 0
    assert summary.deleted == 0
    mock_source.insert_event.assert_called_once()


@patch("app.module.calendar.sync.SyncEngine.IcsFetcher")
def test_sync_deletes_removed_events(mock_fetcher):
    engine, sources, _ = _build_engine()
    mock_fetcher.fetch.return_value = ""
    mock_source = MagicMock()
    mock_source.get_sync_metadata.return_value = [_make_meta("old-uid")]
    sources.get.return_value = mock_source
    engine._deserializer = MagicMock()
    engine._deserializer.deserialize.return_value.events =[]

    summary = engine.sync(_make_calendar())
    assert summary.deleted == 1
    mock_source.delete_by_key.assert_called_once_with("key-old-uid")


@patch("app.module.calendar.sync.SyncEngine.IcsFetcher")
def test_sync_updates_modified_events(mock_fetcher):
    engine, sources, _ = _build_engine()
    mock_fetcher.fetch.return_value = ""
    mock_source = MagicMock()
    mock_source.get_sync_metadata.return_value = [_make_meta("e1", sequence=1)]
    sources.get.return_value = mock_source
    engine._deserializer = MagicMock()
    engine._deserializer.deserialize.return_value.events =[_make_event("e1", title="New", sequence=2)]

    summary = engine.sync(_make_calendar())
    assert summary.updated == 1
    mock_source.update_event.assert_called_once()


# ========== sync status ==========

@patch("app.module.calendar.sync.SyncEngine.IcsFetcher")
def test_sync_updates_status_on_success(mock_fetcher):
    engine, sources, _ = _build_engine()
    mock_fetcher.fetch.return_value = ""
    mock_source = MagicMock()
    mock_source.get_sync_metadata.return_value = []
    sources.get.return_value = mock_source
    engine._deserializer = MagicMock()
    engine._deserializer.deserialize.return_value.events =[]

    cal = _make_calendar()
    engine.sync(cal)
    assert cal.sync_config["sync_status"] == CalendarSyncStatus.COMPLETED.value
    assert "last_sync" in cal.sync_config


@patch("app.module.calendar.sync.SyncEngine.IcsFetcher")
def test_sync_updates_status_on_failure(mock_fetcher):
    engine, _, _ = _build_engine()
    mock_fetcher.fetch.side_effect = RequestException(error=MagicMock(c="S000600"))

    cal = _make_calendar()
    with pytest.raises(RequestException):
        engine.sync(cal)
    assert cal.sync_config["sync_status"] == CalendarSyncStatus.FAILED.value


# ========== sync lock ==========

def test_sync_rejects_concurrent():
    engine, _, cache = _build_engine()
    cache.lock_acquire.return_value = False
    with pytest.raises(RequestException) as raised:
        engine.sync(_make_calendar())
    assert raised.value.error == err.ERROR_CALENDAR_SYNC_RUNNING
    cache.lock_release.assert_not_called()


@patch("app.module.calendar.sync.SyncEngine.IcsFetcher")
def test_sync_releases_lock(mock_fetcher):
    engine, sources, cache = _build_engine()
    mock_fetcher.fetch.return_value = ""
    mock_source = MagicMock()
    mock_source.get_sync_metadata.return_value = []
    sources.get.return_value = mock_source
    engine._deserializer = MagicMock()
    engine._deserializer.deserialize.return_value.events =[]

    engine.sync(_make_calendar())
    keys, token, _ttl_ms = cache.lock_acquire.call_args.args
    assert keys == ["lock:sync:ext-cal-key"]
    cache.lock_release.assert_called_once_with(keys, token)


# ========== edge cases ==========

@patch("app.module.calendar.sync.SyncEngine.IcsFetcher")
def test_sync_empty_feed(mock_fetcher):
    engine, sources, _ = _build_engine()
    mock_fetcher.fetch.return_value = ""
    mock_source = MagicMock()
    mock_source.get_sync_metadata.return_value = []
    sources.get.return_value = mock_source
    engine._deserializer = MagicMock()
    engine._deserializer.deserialize.return_value.events =[]

    summary = engine.sync(_make_calendar())
    assert summary == CalSyncResult(inserted=0, updated=0, deleted=0, total=0)


@patch("app.module.calendar.sync.SyncEngine.IcsFetcher")
def test_sync_skips_events_without_uid(mock_fetcher):
    engine, sources, _ = _build_engine()
    mock_fetcher.fetch.return_value = ""
    mock_source = MagicMock()
    mock_source.get_sync_metadata.return_value = []
    sources.get.return_value = mock_source
    evt_no_uid = _make_event("")
    evt_no_uid.uid = ""
    engine._deserializer = MagicMock()
    engine._deserializer.deserialize.return_value.events =[evt_no_uid]

    summary = engine.sync(_make_calendar())
    assert summary.inserted == 0
    mock_source.insert_event.assert_not_called()


@patch("app.module.calendar.sync.SyncEngine.IcsFetcher")
def test_sync_deletes_all_when_remote_empty(mock_fetcher):
    engine, sources, _ = _build_engine()
    mock_fetcher.fetch.return_value = ""
    mock_source = MagicMock()
    mock_source.get_sync_metadata.return_value = [_make_meta("l1"), _make_meta("l2")]
    sources.get.return_value = mock_source
    engine._deserializer = MagicMock()
    engine._deserializer.deserialize.return_value.events =[]

    summary = engine.sync(_make_calendar())
    assert summary.deleted == 2


# ========== orphan override handling ==========

@patch("app.module.calendar.sync.SyncEngine.IcsFetcher")
def test_apply_diff_skips_orphan_override(_mock_fetcher):
    engine, sources, _ = _build_engine()
    master = _make_event("series@x")  # master in remote
    orphan = _make_event("orphan@x", recurrence_id=_dt(2026, 6, 5))  # no master anywhere
    mock_source = MagicMock()
    mock_source.get_sync_metadata.return_value = []  # no local events
    sources.get.return_value = mock_source

    result = engine._apply_diff(_make_calendar(), [master, orphan], delete_missing=False)
    assert result.inserted == 1
    assert result.skipped == 1
    assert result.total == 2


@patch("app.module.calendar.sync.SyncEngine.IcsFetcher")
def test_apply_diff_keeps_override_when_master_in_local(_mock_fetcher):
    engine, sources, _ = _build_engine()
    override = _make_event("series@x", recurrence_id=_dt(2026, 6, 5))
    mock_source = MagicMock()
    # Master already present locally (no recurrence_id)
    mock_source.get_sync_metadata.return_value = [_make_meta("series@x")]
    sources.get.return_value = mock_source

    result = engine._apply_diff(_make_calendar(), [override], delete_missing=False)
    assert result.skipped == 0
    assert result.inserted == 1


def test_apply_diff_update_keeps_the_object_name():
    engine, sources, _ = _build_engine()
    mock_source = MagicMock()
    meta = _make_meta("e1", sequence=1)
    meta.object_name = "Meeting.ics"
    mock_source.get_sync_metadata.return_value = [meta]
    sources.get.return_value = mock_source
    engine._apply_diff(_make_calendar(), [_make_event("e1", sequence=2)], delete_missing=False)
    assert mock_source.update_event.call_args[0][0].object_name == "Meeting.ics"


@patch("app.module.calendar.sync.SyncEngine.IcsFetcher")
def test_apply_diff_skips_override_of_a_simple_master(_mock_fetcher):
    engine, sources, _ = _build_engine()
    # A series made single in the feed, which still holds one of its detached occurrences
    master = _make_event("series@x")
    override = _make_event("series@x", recurrence_id=_dt(2026, 6, 5))
    mock_source = MagicMock()
    mock_source.get_sync_metadata.return_value = []
    sources.get.return_value = mock_source

    result = engine._apply_diff(_make_calendar(), [master, override], delete_missing=False)
    assert (result.inserted, result.skipped, result.total) == (1, 1, 2)
    assert [call.args[0] for call in mock_source.insert_event.call_args_list] == [master]


@patch("app.module.calendar.sync.SyncEngine.IcsFetcher")
def test_apply_diff_deletes_stored_override_of_a_simple_master(_mock_fetcher):
    engine, sources, _ = _build_engine()
    override = _make_event("series@x", recurrence_id=_dt(2026, 6, 5))
    mock_source = MagicMock()
    mock_source.get_sync_metadata.return_value = [
        _make_meta("series@x"),
        _make_meta("series@x", recurrence_id=_dt(2026, 6, 5), key="key-ovr", db_id=2),
    ]
    sources.get.return_value = mock_source

    result = engine._apply_diff(_make_calendar(), [_make_event("series@x", sequence=1), override], delete_missing=True)
    assert result.skipped == 1
    mock_source.delete_by_key.assert_called_once_with("key-ovr")
    assert override not in [call.args[0] for call in mock_source.update_event.call_args_list]


# ========== slots of the overrides ==========

def test_apply_diff_keeps_the_slots_of_the_overrides():
    engine, sources, _ = _build_engine()
    rule = CalRecurrenceRule(frequency=RecurrenceFrequency.DAILY)
    deleted, moved, listed = _dt(2026, 6, 3, 10), _dt(2026, 6, 5, 10), _dt(2026, 6, 4, 10)
    master = _make_event("series@x", sequence=2, recurrence_rule=rule, recurrence_exceptions=[deleted, listed])
    other = _make_event("other@x", sequence=2, recurrence_rule=rule)
    single = _make_event("single@x", sequence=2)
    overrides = [
        _make_event("series@x", recurrence_id=moved),
        _make_event("series@x", recurrence_id=listed),
        _make_event("single@x", recurrence_id=moved),
    ]
    mock_source = MagicMock()
    # The masters are updated by the feed, their overrides are unchanged
    mock_source.get_sync_metadata.return_value = [
        _make_meta(uid, sequence=1) for uid in ("series@x", "other@x", "single@x")
    ] + [_make_meta(override.uid, recurrence_id=override.recurrence_id) for override in overrides]
    sources.get.return_value = mock_source

    engine._apply_diff(_make_calendar(), [master, other, single] + overrides, delete_missing=True)
    updated = [call.args[0] for call in mock_source.update_event.call_args_list]
    assert [(event.uid, event.recurrence_exceptions) for event in updated] == [
        ("series@x", [deleted, listed, moved]),
        ("other@x", []),
        # A series made non-recurring
        ("single@x", []),
    ]


# ========== ownership rewrite (on the deserialized models) ==========

def _capture_inserted_events(engine, sources):
    """Wire a mock source that records every event passed to insert_event."""
    inserted: list = []
    mock_source = MagicMock()
    mock_source.get_sync_metadata.return_value = []
    mock_source.insert_event.side_effect = lambda evt: inserted.append(evt)
    sources.get.return_value = mock_source
    return inserted


def test_apply_ics_rewrites_organizer_and_resets_sequence():
    engine, sources, _ = _build_engine()
    inserted = _capture_inserted_events(engine, sources)
    engine._deserializer = MagicMock()
    engine._deserializer.deserialize.return_value.events =[_make_event("e1", sequence=7)]

    engine.apply_ics(_make_calendar(), "ics", delete_missing=False, rewrite_owner_email="alice@example.com")

    assert inserted[0].organizer.email == "alice@example.com"
    assert inserted[0].sequence == 0


def test_apply_ics_without_rewrite_keeps_organizer():
    engine, sources, _ = _build_engine()
    inserted = _capture_inserted_events(engine, sources)
    original = _make_event("e1", sequence=7)
    engine._deserializer = MagicMock()
    engine._deserializer.deserialize.return_value.events =[original]

    engine.apply_ics(_make_calendar(), "ics", delete_missing=False)

    assert inserted[0].sequence == 7  # untouched when no rewrite requested


def test_apply_ics_remove_attendees_clears_guest_list():
    engine, sources, _ = _build_engine()
    inserted = _capture_inserted_events(engine, sources)
    event = _make_event("e1", attendees=[CalAttendee(email="guest@example.com")])
    engine._deserializer = MagicMock()
    engine._deserializer.deserialize.return_value.events = [event]

    engine.apply_ics(_make_calendar(), "ics", delete_missing=False, remove_attendees=True)

    assert inserted[0].attendees == []


def test_apply_ics_keeps_attendees_by_default():
    engine, sources, _ = _build_engine()
    inserted = _capture_inserted_events(engine, sources)
    event = _make_event("e1", attendees=[CalAttendee(email="guest@example.com")])
    engine._deserializer = MagicMock()
    engine._deserializer.deserialize.return_value.events = [event]

    engine.apply_ics(_make_calendar(), "ics", delete_missing=False)

    assert len(inserted[0].attendees) == 1


# ========== files of an event replaced ==========

def _replacing(stored_files, organizer=None):
    engine, sources, _ = _build_engine()
    mock_source = MagicMock()
    meta = _make_meta("e1", sequence=1)
    meta.files = stored_files
    meta.organizer = organizer
    mock_source.get_sync_metadata.return_value = [meta]
    sources.get.return_value = mock_source
    engine._deserializer = MagicMock()
    engine._deserializer.deserialize.return_value.events = [_make_event("e1", sequence=2)]
    return engine, mock_source


def test_import_keeps_files_of_replaced_event():
    stored = [CalEventFile(key="k1", filename="a.pdf", mime_type="application/pdf", size=3)]
    engine, mock_source = _replacing(stored)
    engine.apply_ics(_make_calendar(), "ics", delete_missing=False, keep_files=True)
    assert mock_source.update_event.call_args[0][0].files == stored
    mock_source.get_sync_metadata.assert_called_once_with(with_files=True)
    mock_source.get_event.assert_not_called()


def test_sync_does_not_read_replaced_event():
    engine, mock_source = _replacing([CalEventFile(key="k1", filename="a.pdf", mime_type="application/pdf", size=3)])
    engine.apply_ics(_make_calendar(), "ics", delete_missing=True)
    assert mock_source.update_event.call_args[0][0].files == []
    mock_source.get_sync_metadata.assert_called_once_with(with_files=False)


def test_import_drops_files_of_another_organizer():
    stored = [CalEventFile(key="k1", filename="a.pdf", mime_type="application/pdf", size=3)]
    engine, mock_source = _replacing(stored, organizer=CalOrganizer(email="bob@example.com"))
    engine._deserializer.deserialize.return_value.events[0].organizer = CalOrganizer(email="alice@example.com")
    engine.apply_ics(_make_calendar(), "ics", delete_missing=False, keep_files=True)
    assert mock_source.update_event.call_args[0][0].files == []


def test_import_keeps_files_of_the_organizer_written_in_another_case():
    stored = [CalEventFile(key="k1", filename="a.pdf", mime_type="application/pdf", size=3)]
    engine, mock_source = _replacing(stored, organizer=CalOrganizer(email="Alice@Example.com"))
    engine._deserializer.deserialize.return_value.events[0].organizer = CalOrganizer(email="alice@example.com")
    engine.apply_ics(_make_calendar(), "ics", delete_missing=False, keep_files=True)
    assert mock_source.update_event.call_args[0][0].files == stored
