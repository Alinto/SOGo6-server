"""Unit tests for the files of the events in ModuleCalendar: written by the organizer, read by whoever sees the event."""

import dataclasses
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from app.manager.storage.ClientStorage import ClientStorage
from app.module.calendar.CalendarConst import MAX_EVENT_FILES
from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.module.calendar.file.EventFileProcessor import EventFileProcessor
from app.module.calendar.model.CalAttachment import CalAttachment
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalEventFile import CalEventFile
from app.module.calendar.model.CalEventSyncMeta import CalEventSyncMeta
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.module.calendar.rrule.RecurrenceScopeEngine import EventAction
from app.module.calendar.source.CalendarSource import CalendarSource
from app.utils import errors as err
from app.utils.exceptions import RequestException
from tests.test_calendar.fake_storage import FakeStorage

PREFIX = ClientStorage.REFERENCE_PREFIX
_START = datetime(2026, 6, 1, 9, tzinfo=timezone.utc)
_ALICE = "alice@example.com"


class FakeSource(CalendarSource):
    """Calendar of Alice holding the rows of the events by key."""

    def __init__(self, events, failing=False):
        super().__init__(CalCalendar(key="cal", user_uid=_ALICE, name="Cal"))
        self.rows = {event.key: event for event in events}
        self.failing = failing
        self.inserted = []
        self.deleted_uids = []
        self.deleted_occurrence_keys = []

    def _fetch_events(self, start, end, search=None, object_names=None):
        return list(self.rows.values())

    def get_event(self, event_key):
        return self.rows.get(event_key)

    def get_master_event_by_uid(self, uid):
        return next((e for e in self.rows.values() if e.uid == uid and e.recurrence_id is None), None)

    def get_all_occurrences_by_uid(self, uid):
        return [e for e in self.rows.values() if e.uid == uid and e.recurrence_id is not None]

    def get_event_by_recurrence_id(self, uid, recurrence_id):
        return next((e for e in self.rows.values() if e.uid == uid and e.recurrence_id == recurrence_id), None)

    def insert_event(self, event):
        event.key = event.key or f"new-{len(self.inserted)}"
        event.db_id = "id"
        self.rows[event.key] = event
        self.inserted.append(event)
        return event

    def update_event(self, event):
        if self.failing:
            raise RuntimeError("database down")
        self.rows[event.key] = event

    def split_event(self, uid, until, from_dt):
        return []

    def delete_event(self, uid):
        self.deleted_uids.append(uid)

    def delete_occurrence(self, occurrence):
        self.deleted_occurrence_keys.append(occurrence.key)

    def get_sync_metadata(self, with_files=False):
        return [
            CalEventSyncMeta(
                db_id=1, key=e.key, uid=e.uid, recurrence_id=e.recurrence_id, sequence=e.sequence, updated_at=None,
                files=e.files, organizer=e.organizer,
            )
            for e in self.rows.values()
        ]


class FreshSource(FakeSource):
    """Calendar answering copies of its rows, as the database does."""

    def get_event(self, event_key):
        event = super().get_event(event_key)
        return dataclasses.replace(event) if event else None

    def get_master_event_by_uid(self, uid):
        event = super().get_master_event_by_uid(uid)
        return dataclasses.replace(event) if event else None

    def get_all_occurrences_by_uid(self, uid):
        return [dataclasses.replace(event) for event in super().get_all_occurrences_by_uid(uid)]

    def update_event(self, event):
        super().update_event(dataclasses.replace(event))


def _user(mail=_ALICE):
    user = MagicMock()
    user.uid = mail
    user.mail = mail
    return CalendarUser(user=user, owner=user)


def _event(key="m", organizer=_ALICE, **kwargs):
    return CalEvent(
        uid="u",
        key=key,
        date_start=_START,
        date_end=_START,
        organizer=CalOrganizer(email=organizer) if organizer else None,
        **kwargs,
    )


def _build(events, failing=False, source_class=FakeSource):
    source = source_class(events, failing=failing)
    module = object.__new__(ModuleCalendar)
    # The processors of the module are built with all its attributes
    module._agent = None
    module._db = MagicMock()
    module._cache = MagicMock()
    module._acl = MagicMock()
    module._acl.sanitize_events.side_effect = lambda events, permissions: events
    module._sources = MagicMock()

    def _require_event(uid, event_key):
        event = source.get_event(event_key)
        if event is None:
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_NOT_FOUND)
        return source, event

    module._sources.require_event.side_effect = _require_event
    module._sources.get_by_key.side_effect = lambda uid, key: source
    module._sources.find_by_uid.return_value = None
    module._sources.get_all.return_value = [source]
    module._sources.get_all_owned.return_value = [source]
    storage = FakeStorage()
    module._files = EventFileProcessor(storage, sources=module._sources, acl=module._acl)
    return module, source, storage


def _stored(storage, key="s1", data=b"old"):
    storage.blobs[key] = (data, "text/plain")
    return CalEventFile(key=key, filename="old.txt", mime_type="text/plain", size=len(data))


# ========== add / replace / remove ==========


def test_add_file_by_organizer():
    master = _event(sequence=1)
    occurrence = _event(key="o", recurrence_id=_START)
    module, source, storage = _build([master, occurrence])
    result, file = module.create_event_file(_user(), "o", b"pdf", filename="a.pdf", mime_type="application/pdf")
    assert result is master
    assert master.files == [file] and occurrence.files == [file]
    assert master.sequence == 1
    assert storage.load(PREFIX + file.key) == (b"pdf", "application/pdf")
    scope = module._sources.propagate.call_args.kwargs["scope_result"]
    assert scope.touched == [(master, EventAction.UPDATE), (occurrence, EventAction.UPDATE)]


def test_add_file_by_attendee_refused():
    module, _, storage = _build([_event(organizer="bob@example.com")])
    with pytest.raises(RequestException) as exc:
        module.create_event_file(_user(), "m", b"pdf", filename="a.pdf", mime_type="application/pdf")
    assert exc.value.error == err.ERROR_CALENDAR_NOT_ORGANIZER
    assert storage.blobs == {}


def test_add_file_without_modify_refused():
    module, _, storage = _build([_event()])
    module._acl.check_permission.side_effect = RequestException(error=err.ERROR_CALENDAR_ACCESS_DENIED)
    with pytest.raises(RequestException) as exc:
        module.create_event_file(_user(), "m", b"pdf", filename="a.pdf", mime_type="application/pdf")
    assert exc.value.error == err.ERROR_CALENDAR_ACCESS_DENIED
    assert storage.blobs == {}


def test_add_file_too_many():
    files = [CalEventFile(key=f"f{i}", filename="a", mime_type="text/plain", size=1) for i in range(MAX_EVENT_FILES)]
    module, _, storage = _build([_event(files=files)])
    with pytest.raises(RequestException) as exc:
        module.create_event_file(_user(), "m", b"pdf", filename="a.pdf", mime_type="application/pdf")
    assert exc.value.error == err.ERROR_CALENDAR_EVENT_FILES_TOO_MANY
    assert storage.blobs == {}


def test_add_file_write_failure_deletes_blob():
    module, _, storage = _build([_event()], failing=True)
    with pytest.raises(RequestException) as exc:
        module.create_event_file(_user(), "m", b"pdf", filename="a.pdf", mime_type="application/pdf")
    assert exc.value.error == err.ERROR_CALENDAR_EVENT_UPDATE_FAILED
    assert storage.blobs == {}
    module._sources.propagate.assert_not_called()


def test_add_file_propagation_failure_keeps_blob():
    module, source, storage = _build([_event()])
    module._sources.propagate.side_effect = RuntimeError("attendee calendar down")
    with pytest.raises(RequestException) as exc:
        module.create_event_file(_user(), "m", b"pdf", filename="a.pdf", mime_type="application/pdf")
    assert exc.value.error == err.ERROR_CALENDAR_EVENT_UPDATE_FAILED
    assert [PREFIX + f.key for f in source.rows["m"].files] == [PREFIX + key for key in storage.blobs]


def test_replace_file_new_key_old_blob_deleted():
    module, source, storage = _build([])
    old = _stored(storage)
    source.rows["m"] = _event(files=[old])
    result, file = module.update_event_file(_user(), "m", "s1", b"new", filename="b.txt", mime_type="text/plain")
    assert file.key != "s1"
    assert result.files == [file]
    assert list(storage.blobs) == [file.key]


def test_remove_file_deletes_blob():
    module, source, storage = _build([])
    source.rows["m"] = _event(files=[_stored(storage)])
    result = module.delete_event_file(_user(), "m", "s1")
    assert result.files == []
    assert storage.blobs == {}
    module._sources.propagate.assert_called_once()


def test_remove_unknown_key_not_found():
    module, _, _ = _build([_event()])
    with pytest.raises(RequestException) as exc:
        module.delete_event_file(_user(), "m", "s1")
    assert exc.value.error == err.ERROR_CALENDAR_EVENT_FILE_NOT_FOUND


# ========== get ==========


def test_get_file():
    module, source, storage = _build([])
    old = _stored(storage)
    source.rows["m"] = _event(files=[old])
    assert module.get_event_file(_user(), "m", "s1") == (old, b"old")


def test_get_file_of_another_event_not_found():
    module, source, storage = _build([_event(key="other")])
    source.rows["m"] = _event(files=[_stored(storage)])
    with pytest.raises(RequestException) as exc:
        module.get_event_file(_user(), "other", "s1")
    assert exc.value.error == err.ERROR_CALENDAR_EVENT_FILE_NOT_FOUND


def test_get_file_masked_event_not_found():
    module, source, storage = _build([])
    source.rows["m"] = _event(files=[_stored(storage)])
    module._acl.sanitize_events.side_effect = lambda events, permissions: [
        dataclasses.replace(event, files=[]) for event in events
    ]
    with pytest.raises(RequestException) as exc:
        module.get_event_file(_user("bob@example.com"), "m", "s1")
    assert exc.value.error == err.ERROR_CALENDAR_EVENT_FILE_NOT_FOUND


def test_get_file_blob_gone():
    module, source, _ = _build([])
    source.rows["m"] = _event(files=[CalEventFile(key="gone", filename="a", mime_type="text/plain", size=1)])
    with pytest.raises(RequestException) as exc:
        module.get_event_file(_user(), "m", "gone")
    assert exc.value.error == err.ERROR_CALENDAR_EVENT_FILE_GONE


def test_attendee_reads_file_of_their_copy():
    module, source, storage = _build([])
    attendee = [CalAttendee(email="bob@example.com")]
    source.rows["m"] = _event(files=[_stored(storage)], attendees=attendee)
    assert module.get_event_file(_user("bob@example.com"), "m", "s1")[1] == b"old"


# ========== writes of the events ==========

_PDF = CalAttachment(data=b"pdf", filename="a.pdf", mime_type="application/pdf")


def _new_event(organizer=_ALICE, **kwargs):
    return CalEvent(
        uid="new",
        date_start=_START,
        date_end=_START + timedelta(hours=1),
        organizer=CalOrganizer(email=organizer),
        **kwargs,
    )


def _timed(**kwargs):
    return dataclasses.replace(_event(**kwargs), date_end=_START + timedelta(hours=1))


def test_create_ignores_files_received():
    module, _, storage = _build([])
    forged = CalEventFile(key="someone-else", filename="a", mime_type="text/plain", size=1)
    created = module.create_event(_user(), "cal", _new_event(files=[forged]), organizer=CalOrganizer(email=_ALICE))
    assert created.files == []


def test_create_stores_inline_attachment():
    module, _, storage = _build([])
    created = module.create_event(_user(), "cal", _new_event(attachments=[_PDF]), organizer=CalOrganizer(email=_ALICE))
    assert created.attachments == []
    assert [(f.filename, f.mime_type, f.size) for f in created.files] == [("a.pdf", "application/pdf", 3)]
    assert storage.load(PREFIX + created.files[0].key) == (b"pdf", "application/pdf")


def test_create_by_attendee_drops_inline():
    module, _, storage = _build([])
    event = _new_event(organizer="bob@example.com", attachments=[_PDF])
    created = module.create_event(_user(), "cal", event, organizer=CalOrganizer(email=_ALICE))
    assert created.attachments == [] and created.files == []
    assert storage.blobs == {}


def test_update_keeps_stored_files():
    module, source, storage = _build([])
    old = _stored(storage)
    source.rows["m"] = _timed(files=[old])
    module.update_event(
        _user(),
        "m",
        dataclasses.replace(source.rows["m"], title="Moved", files=[]),
        organizer=CalOrganizer(email=_ALICE),
    )
    assert source.rows["m"].title == "Moved"
    assert source.rows["m"].files == [old]


def test_update_ignores_files_received():
    module, source, storage = _build([])
    old = _stored(storage)
    source.rows["m"] = _timed(files=[old])
    forged = CalEventFile(key="someone-else", filename="a", mime_type="text/plain", size=1)
    update = dataclasses.replace(source.rows["m"], title="Moved", files=[forged])
    module.update_event(_user(), "m", update, organizer=CalOrganizer(email=_ALICE))
    assert source.rows["m"].files == [old]


def test_update_stores_inline_attachment():
    module, source, storage = _build([])
    old = _stored(storage)
    source.rows["m"] = _timed(files=[old])
    update = dataclasses.replace(source.rows["m"], attachments=[_PDF])
    module.update_event(_user(), "m", update, organizer=CalOrganizer(email=_ALICE))
    files = source.rows["m"].files
    assert files[0] == old and files[1].filename == "a.pdf"
    assert source.rows["m"].attachments == []


def test_split_series_copies_files():
    module, source, storage = _build([])
    old = _stored(storage, data=b"abc")
    rule = CalRecurrenceRule(frequency=RecurrenceFrequency.DAILY)
    source.rows["m"] = _timed(files=[old], recurrence_rule=rule)
    split = _START + timedelta(days=2)
    update = dataclasses.replace(
        source.rows["m"],
        title="New",
        recurrence_id=split,
        recurrence_range="THISANDFUTURE",
        date_start=split,
        date_end=split + timedelta(hours=1),
    )
    result = module.update_event(_user(), "m", update, organizer=CalOrganizer(email=_ALICE))
    assert result.uid != "u"
    assert len(result.files) == 1 and result.files[0].key != old.key
    assert storage.load(PREFIX + result.files[0].key)[0] == b"abc"
    assert source.rows["m"].files == [old]
    assert source.rows[result.key].files == result.files


def test_delete_by_organizer_deletes_blobs():
    module, source, storage = _build([])
    source.rows["m"] = _event(files=[_stored(storage)])
    module.delete_event(_user(), "m")
    assert storage.blobs == {}


def test_delete_by_attendee_keeps_blobs():
    module, source, storage = _build([])
    source.rows["m"] = _event(organizer="bob@example.com", files=[_stored(storage)])
    module.delete_event(_user(), "m")
    assert list(storage.blobs) == ["s1"]


def test_delete_occurrence_keeps_blobs():
    module, source, storage = _build([])
    source.rows["o"] = _event(key="o", recurrence_id=_START, files=[_stored(storage)])
    module.delete_event(_user(), "o")
    assert source.deleted_occurrence_keys == ["o"]
    assert list(storage.blobs) == ["s1"]


def test_import_keeps_files_of_replaced_events():
    module, _, _ = _build([])
    calendar_source = MagicMock()
    calendar_source.calendar = CalCalendar(key="cal", user_uid=_ALICE, name="Cal")
    module._sources.get_by_key.side_effect = lambda uid, key: calendar_source
    with patch("app.module.calendar.transfer.CalendarImportExportProcessor.SyncEngine") as engine:
        module.apply_import(_user().user, "cal", "BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n")
    assert engine.return_value.apply_ics.call_args.kwargs["keep_files"] is True


# ========== series, revisions and failures ==========


def test_add_file_on_occurrence_keeps_series_files():
    module, source, storage = _build([])
    series_file = _stored(storage, key="K")
    source.rows["m"] = _event(files=[series_file])
    source.rows["o"] = _event(key="o", recurrence_id=_START)
    _, added = module.create_event_file(_user(), "o", b"pdf", filename="a.pdf", mime_type="application/pdf")
    assert source.rows["m"].files == [series_file, added]
    assert "K" in storage.blobs


def test_create_occurrence_gets_series_files():
    module, source, storage = _build([])
    series_file = _stored(storage, key="K")
    rule = CalRecurrenceRule(frequency=RecurrenceFrequency.DAILY)
    source.rows["m"] = dataclasses.replace(_timed(files=[series_file], recurrence_rule=rule), uid="new")
    occurrence = _new_event(recurrence_id=_START + timedelta(days=1))
    created = module.create_event(_user(), "cal", occurrence, organizer=CalOrganizer(email=_ALICE))
    assert created.files == [series_file]


def test_update_inline_returns_the_row_written():
    module, source, storage = _build([], source_class=FreshSource)
    source.rows["m"] = _timed(sequence=3)
    update = dataclasses.replace(source.rows["m"], attachments=[_PDF])
    result = module.update_event(_user(), "m", update, organizer=CalOrganizer(email=_ALICE))
    assert result.sequence == source.rows["m"].sequence == 3
    assert [f.filename for f in result.files] == ["a.pdf"]


def test_inline_file_on_occurrence_keeps_series_revision():
    module, source, storage = _build([], source_class=FreshSource)
    source.rows["m"] = _timed(sequence=4)
    source.rows["o"] = dataclasses.replace(_timed(sequence=2), key="o", recurrence_id=_START)
    update = dataclasses.replace(source.rows["o"], attachments=[_PDF])
    module.update_event(_user(), "o", update, organizer=CalOrganizer(email=_ALICE))
    assert (source.rows["m"].sequence, source.rows["o"].sequence) == (4, 2)
    assert [f.filename for f in source.rows["m"].files] == ["a.pdf"]


def test_create_propagation_failure_keeps_blob():
    module, source, storage = _build([])
    module._sources.propagate.side_effect = RuntimeError("attendee calendar down")
    with pytest.raises(RequestException) as exc:
        module.create_event(_user(), "cal", _new_event(attachments=[_PDF]), organizer=CalOrganizer(email=_ALICE))
    assert exc.value.error == err.ERROR_CALENDAR_EVENT_INSERT_FAILED
    assert [f.key for f in source.inserted[0].files] == list(storage.blobs)


def _series_split(source, storage, title):
    old = _stored(storage, data=b"abc")
    source.rows["m"] = _timed(files=[old], recurrence_rule=CalRecurrenceRule(frequency=RecurrenceFrequency.DAILY))
    split = _START + timedelta(days=2)
    return old, dataclasses.replace(
        source.rows["m"],
        title=title,
        recurrence_id=split,
        recurrence_range="THISANDFUTURE",
        date_start=split,
        date_end=split + timedelta(hours=1),
    )


def test_split_copy_failure_writes_nothing():
    module, source, storage = _build([])
    old, update = _series_split(source, storage, title="New")
    storage.failing = True
    with pytest.raises(RequestException) as exc:
        module.update_event(_user(), "m", update, organizer=CalOrganizer(email=_ALICE))
    assert exc.value.error == err.ERROR_CALENDAR_EVENT_UPDATE_FAILED
    assert source.inserted == []
    assert list(storage.blobs) == [old.key]


def test_split_without_new_series_deletes_copies():
    module, source, storage = _build([])
    old, update = _series_split(source, storage, title=None)
    module.update_event(
        _user(),
        "m",
        dataclasses.replace(update, date_start=_START, date_end=_START + timedelta(hours=1)),
        organizer=CalOrganizer(email=_ALICE),
    )
    assert source.inserted == []
    assert list(storage.blobs) == [old.key]


def test_update_failure_deletes_inline_files():
    module, source, storage = _build([])
    source.rows["m"] = _timed()
    update = dataclasses.replace(
        source.rows["m"], attachments=[_PDF], recurrence_id=_START, recurrence_range="THISANDFUTURE"
    )
    with pytest.raises(RequestException) as exc:
        module.update_event(_user(), "m", update, organizer=CalOrganizer(email=_ALICE))
    assert exc.value.error == err.ERROR_CALENDAR_EVENT_NOT_RECURRING
    assert storage.blobs == {}


def test_create_task_ignores_files_received():
    module, _, _ = _build([])
    forged = CalEventFile(key="someone-else", filename="a", mime_type="text/plain", size=1)
    task = CalEvent(uid="task", date_start=_START, files=[forged])
    assert module.create_task(_user(), "cal", task).files == []


def test_remove_file_storage_failure_after_write():
    module, source, storage = _build([])
    source.rows["m"] = _event(files=[_stored(storage)])
    storage.failing_delete = True
    result = module.delete_event_file(_user(), "m", "s1")
    assert result.files == []
    assert list(storage.blobs) == ["s1"]


def test_delete_event_storage_failure_after_write():
    module, source, storage = _build([])
    source.rows["m"] = _event(files=[_stored(storage)])
    storage.failing_delete = True
    assert module.delete_event(_user(), "m") is not None
    assert source.deleted_uids == ["u"]


# ========== files cited by MANAGED-ID, storage failures ==========


def _cited(key):
    return CalEventFile(key=key, filename="client.pdf", mime_type="text/html", size=99)


def test_create_copies_file_cited_by_an_event_copied():
    module, source, storage = _build([])
    original = _stored(storage, key="K", data=b"abc")
    source.rows["other"] = dataclasses.replace(_event(key="other", files=[original]), uid="other")
    created = module.create_event(
        _user(), "cal", _new_event(files_cited=[_cited("K")]), organizer=CalOrganizer(email=_ALICE)
    )
    assert len(created.files) == 1 and created.files[0].key != "K"
    assert created.files[0].filename == "old.txt"
    assert storage.load(PREFIX + created.files[0].key)[0] == b"abc"
    assert source.rows["other"].files == [original]


def test_create_with_file_cited_unknown_refused():
    module, source, storage = _build([])
    with pytest.raises(RequestException) as exc:
        module.create_event(_user(), "cal", _new_event(files_cited=[_cited("K")]), organizer=CalOrganizer(email=_ALICE))
    assert exc.value.error == err.ERROR_CALENDAR_EVENT_FILE_UNKNOWN
    assert source.inserted == [] and storage.blobs == {}


def test_create_file_of_an_event_of_another_organizer_refused():
    module, source, storage = _build([])
    source.rows["other"] = _event(key="other", organizer="bob@example.com", files=[_stored(storage, key="K")])
    with pytest.raises(RequestException) as exc:
        module.create_event(_user(), "cal", _new_event(files_cited=[_cited("K")]), organizer=CalOrganizer(email=_ALICE))
    assert exc.value.error == err.ERROR_CALENDAR_EVENT_FILE_UNKNOWN


def test_update_sending_back_its_files_writes_no_revision():
    module, source, storage = _build([], source_class=FreshSource)
    old = _stored(storage)
    source.rows["m"] = _timed(files=[old], sequence=3)
    lost = CalAttachment(url="https://dav.example.org/SOGo/dav/alice/Calendar/personal/abc.ics/s1")
    update = dataclasses.replace(source.rows["m"], files_cited=[_cited("s1")], attachments=[lost])
    result = module.update_event(_user(), "m", update, organizer=CalOrganizer(email=_ALICE))
    assert result.sequence == source.rows["m"].sequence == 3
    assert source.rows["m"].files == [old] and source.rows["m"].attachments == []
    assert list(storage.blobs) == ["s1"]


def test_create_event_file_storage_failure():
    module, source, storage = _build([_event()])
    storage.failing = True
    with pytest.raises(RequestException) as exc:
        module.create_event_file(_user(), "m", b"pdf", filename="a.pdf", mime_type="application/pdf")
    assert exc.value.error == err.ERROR_CALENDAR_EVENT_UPDATE_FAILED
    assert source.rows["m"].files == []
    module._sources.propagate.assert_not_called()


def test_create_storage_failure_writes_nothing():
    module, source, storage = _build([])
    storage.failing = True
    with pytest.raises(RequestException) as exc:
        module.create_event(_user(), "cal", _new_event(attachments=[_PDF]), organizer=CalOrganizer(email=_ALICE))
    assert exc.value.error == err.ERROR_CALENDAR_EVENT_INSERT_FAILED
    assert source.inserted == []


def test_attendee_sending_back_the_files_of_their_copy():
    module, source, storage = _build([])
    attendee = CalAttendee(email="bob@example.com")
    source.rows["m"] = _timed(organizer="carol@example.com", files=[_stored(storage)], attendees=[attendee])
    lost = CalAttachment(url="https://dav.example.org/SOGo/dav/bob/Calendar/personal/abc.ics/s1")
    update = dataclasses.replace(source.rows["m"], files_cited=[_cited("s1")], attachments=[lost])
    module.update_event(_user("bob@example.com"), "m", update, organizer=CalOrganizer(email="bob@example.com"))
    assert source.rows["m"].attachments == []
    assert [f.key for f in source.rows["m"].files] == ["s1"]


def test_series_copied_with_its_occurrence_gets_one_copy_of_its_file():
    module, source, storage = _build([])
    source.rows["other"] = dataclasses.replace(_event(key="other", files=[_stored(storage, key="K")]), uid="other")
    rule = CalRecurrenceRule(frequency=RecurrenceFrequency.DAILY)
    series = _new_event(recurrence_rule=rule, files_cited=[_cited("K")])
    created = module.create_event(_user(), "cal", series, organizer=CalOrganizer(email=_ALICE))
    slot = _START + timedelta(days=1)
    occurrence = dataclasses.replace(
        created,
        title="Moved",
        recurrence_rule=None,
        recurrence_id=slot,
        date_start=slot + timedelta(hours=2),
        date_end=slot + timedelta(hours=3),
        files_cited=[_cited("K")],
    )
    module.update_event(_user(), created.key, occurrence, organizer=CalOrganizer(email=_ALICE))
    assert len(source.rows[created.key].files) == 1
    assert len(storage.blobs) == 2


def test_files_propagated_with_the_owner_of_the_calendar():
    """The owner of the calendar of the meeting gets no copy of it (see CalendarSources.propagate)."""
    module, source, _ = _build([_event()])
    module.create_event_file(_user(), "m", b"pdf", filename="a.pdf", mime_type="application/pdf")
    assert module._sources.propagate.call_args.kwargs["owner_uid"] == source.calendar.user_uid
