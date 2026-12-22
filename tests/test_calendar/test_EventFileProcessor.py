"""Unit tests for EventFileProcessor: the files of the events, kept in the file storage."""

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from app.manager.storage.ClientStorage import ClientStorage
from app.module.calendar.CalendarConst import MAX_EVENT_FILES
from app.module.calendar.file.EventFileProcessor import EventFileProcessor
from app.module.calendar.model.CalAttachment import CalAttachment
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalEventFile import CalEventFile
from app.module.calendar.model.CalEventSyncMeta import CalEventSyncMeta
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.rrule.RecurrenceScopeProcessor import EventAction
from app.module.calendar.source.CalendarSource import CalendarSource
from app.utils import errors as err
from app.utils.exceptions import RequestException
from tests.test_calendar.fake_storage import FakeStorage

PREFIX = ClientStorage.REFERENCE_PREFIX
_START = datetime(2026, 6, 1, 9, tzinfo=timezone.utc)


class FakeSource(CalendarSource):
    """Calendar holding the rows of a series: its master and its detached occurrences."""

    def __init__(self, events):
        super().__init__(CalCalendar(key="cal", user_uid="alice@example.com", name="Cal"))
        self.rows = {event.key: event for event in events}
        self.updated = []

    def _fetch_events(self, start, end, search=None, object_names=None):
        return list(self.rows.values())

    def get_master_event_by_uid(self, uid):
        return next((e for e in self.rows.values() if e.uid == uid and e.recurrence_id is None), None)

    def get_all_occurrences_by_uid(self, uid):
        return [e for e in self.rows.values() if e.uid == uid and e.recurrence_id is not None]

    def update_event(self, event):
        self.rows[event.key] = event
        self.updated.append(event)


@pytest.fixture
def storage():
    return FakeStorage()


@pytest.fixture
def processor(storage):
    return EventFileProcessor(storage, sources=MagicMock(), acl=MagicMock())


def _event(**kwargs):
    return CalEvent(uid="u", key="m", date_start=_START, date_end=_START, **kwargs)


def _user(mail="alice@example.com"):
    user = MagicMock()
    user.uid = mail
    user.mail = mail
    return CalendarUser(user=user, owner=user)


_USER = _user()


def _stored(storage, data, key="s1"):
    storage.blobs[key] = (data, "text/plain")
    return CalEventFile(key=key, filename="a.txt", mime_type="text/plain", size=len(data))


# ========== store ==========


def test_store_cleans_name_and_type(processor, storage):
    stored = processor.store(b"abc", filename="../../etc/pass\x07wd", mime_type="Application/PDF; charset=x")
    assert (stored.filename, stored.mime_type, stored.size) == ("passwd", "application/pdf", 3)
    assert storage.load(PREFIX + stored.key) == (b"abc", "application/pdf")


@pytest.mark.parametrize(
    "name, expected",
    [
        ("", "attachment"),
        ("a\\b\\c.txt", "c.txt"),
        ("x" * 300, "x" * 255),
        ("invoice\u202egpj.exe", "invoicegpj.exe"),
        ("a\u0085b\u200b.txt", "ab.txt"),
    ],
)
def test_store_name(processor, name, expected):
    assert processor.store(b"x", filename=name, mime_type="text/plain").filename == expected


@pytest.mark.parametrize("value", ["", "pdf", "a/b/c", "text/" + "x" * 130, "<script>/x"])
def test_store_invalid_type_is_octet_stream(processor, value):
    assert processor.store(b"x", filename="a", mime_type=value).mime_type == "application/octet-stream"


# ========== take_received ==========


def test_take_received_stores_binary_attachments(processor, storage):
    link = CalAttachment(url="https://example.com/a.pdf")
    event = _event(attachments=[link, CalAttachment(data=b"pdf", filename="a.pdf", mime_type="application/pdf")])
    stored = processor.take_received(event, calendar_user=_USER, keep=True)
    assert [(f.filename, f.mime_type, f.size) for f in stored] == [("a.pdf", "application/pdf", 3)]
    assert event.files == stored
    assert event.attachments == [link]
    assert storage.load(PREFIX + stored[0].key) == (b"pdf", "application/pdf")


def test_take_received_skips_content_already_stored(processor, storage):
    present = _stored(storage, b"same")
    event = _event(files=[present], attachments=[CalAttachment(data=b"same", filename="b.txt")])
    assert processor.take_received(event, calendar_user=_USER, keep=True) == []
    assert event.files == [present]
    assert event.attachments == []
    assert len(storage.blobs) == 1


def test_take_received_drops_without_keep(processor, storage):
    event = _event(attachments=[CalAttachment(data=b"pdf", filename="a.pdf")])
    assert processor.take_received(event, calendar_user=_USER, keep=False) == []
    assert event.attachments == [] and event.files == []
    assert storage.blobs == {}


def test_take_received_too_many(processor, storage):
    files = [CalEventFile(key=f"f{i}", filename="a", mime_type="text/plain", size=1) for i in range(MAX_EVENT_FILES)]
    event = _event(files=files, attachments=[CalAttachment(data=b"pdf", filename="a.pdf")])
    with pytest.raises(RequestException) as exc:
        processor.take_received(event, calendar_user=_USER, keep=True)
    assert exc.value.error == err.ERROR_CALENDAR_EVENT_FILES_TOO_MANY
    assert storage.blobs == {}


# ========== copy / read / delete_stored ==========


def test_copy_gives_new_keys(processor, storage):
    present = _stored(storage, b"abc")
    missing = CalEventFile(key="gone", filename="b", mime_type="text/plain", size=1)
    copies = processor.copy([present, missing])
    assert len(copies) == 1
    assert copies[0].key != present.key and copies[0].filename == present.filename
    assert storage.load(PREFIX + copies[0].key)[0] == b"abc"


def test_read(processor, storage):
    assert processor.read(_stored(storage, b"abc")) == b"abc"


def test_read_missing_blob_is_gone(processor):
    with pytest.raises(RequestException) as exc:
        processor.read(CalEventFile(key="gone", filename="b", mime_type="text/plain", size=1))
    assert exc.value.error == err.ERROR_CALENDAR_EVENT_FILE_GONE


def test_delete_stored(processor, storage):
    present = _stored(storage, b"abc")
    processor.delete_stored([present])
    assert storage.blobs == {}


def test_delete_stored_failure_only_logged(processor, storage, caplog):
    present = _stored(storage, b"abc")
    storage.failing_delete = True
    processor.delete_stored([present, present])
    assert list(storage.blobs) == ["s1"]
    assert caplog.text.count("Could not delete the file s1") == 2


# ========== write_series ==========


def test_write_series_updates_master_and_occurrences_without_revision(processor):
    master = _event(sequence=2)
    occurrence = CalEvent(uid="u", key="o", date_start=_START, date_end=_START, recurrence_id=_START, sequence=1)
    source = FakeSource([master, occurrence])
    files = [CalEventFile(key="k1", filename="a", mime_type="text/plain", size=1)]
    result = processor.write_series(source, occurrence, files)
    assert result.result is master
    assert result.touched == [(master, EventAction.UPDATE), (occurrence, EventAction.UPDATE)]
    assert master.files == files and occurrence.files == files
    # No new revision: the attendees of the server get the files by propagation, the iMIP does not carry them
    assert (master.sequence, occurrence.sequence) == (2, 1)
    assert source.updated == [master, occurrence]


def test_get_file_unknown_key(processor):
    with pytest.raises(RequestException) as exc:
        processor.get_file(_event(), "k1")
    assert exc.value.error == err.ERROR_CALENDAR_EVENT_FILE_NOT_FOUND


def test_take_received_up_to_the_limit(processor, storage):
    files = [CalEventFile(key=f"f{i}", filename="a", mime_type="text/plain", size=1) for i in range(MAX_EVENT_FILES)]
    event = _event(files=files[:-1], attachments=[CalAttachment(data=b"pdf", filename="a.pdf")])
    assert len(processor.take_received(event, calendar_user=_USER, keep=True)) == 1
    assert len(event.files) == MAX_EVENT_FILES


# ========== take_received: files cited by MANAGED-ID and links to the files ==========


def _with_organized(storage, organizer="alice@example.com", files=None):
    """Processor whose user organizes, in their own calendar, an event holding the given files."""
    meta = CalEventSyncMeta(
        db_id=1, key="other", uid="other", recurrence_id=None, sequence=0, updated_at=None,
        files=files or [], organizer=CalOrganizer(email=organizer) if organizer else None,
    )
    owned = MagicMock()
    owned.get_sync_metadata.return_value = [meta]
    sources = MagicMock()
    sources.get_all_owned.return_value = [owned]
    return EventFileProcessor(storage, sources=sources, acl=MagicMock()), sources


def _cited(key):
    return CalEventFile(key=key, filename="client.pdf", mime_type="text/html", size=99)


def test_take_received_cited_file_of_the_event_kept(storage):
    present = _stored(storage, b"abc")
    processor, sources = _with_organized(storage)
    event = _event(files=[present], files_cited=[_cited("s1")])
    assert processor.take_received(event, calendar_user=_USER, keep=True) == []
    assert event.files == [present] and event.files_cited == []
    sources.get_all_owned.assert_not_called()


def test_take_received_cited_file_of_another_event_copied(storage):
    other = _stored(storage, b"abc", key="K")
    processor, sources = _with_organized(storage, files=[other])
    event = _event(files_cited=[_cited("K")])
    stored = processor.take_received(event, calendar_user=_USER, keep=True)
    assert len(stored) == 1 and stored[0].key != "K"
    assert (stored[0].filename, stored[0].mime_type) == (other.filename, other.mime_type)
    assert event.files == stored
    assert storage.load(PREFIX + stored[0].key)[0] == b"abc"
    sources.get_all_owned.assert_called_once_with("alice@example.com")


def test_take_received_cited_file_of_an_event_organized_through_an_alias_copied(storage):
    other = _stored(storage, b"abc", key="K")
    processor, _ = _with_organized(storage, organizer="Al@example.com", files=[other])
    calendar_user = _user()
    calendar_user.user.extra_mail = ["al@example.com"]
    event = _event(files_cited=[_cited("K")])
    assert len(processor.take_received(event, calendar_user=calendar_user, keep=True)) == 1


@pytest.mark.parametrize("organizer, in_event", [("bob@example.com", True), ("alice@example.com", False)])
def test_take_received_cited_file_unknown(storage, organizer, in_event):
    other = _stored(storage, b"abc", key="K")
    processor, _ = _with_organized(storage, organizer=organizer, files=[other] if in_event else [])
    event = _event(files_cited=[_cited("K")], attachments=[CalAttachment(data=b"pdf", filename="a.pdf")])
    with pytest.raises(RequestException) as exc:
        processor.take_received(event, calendar_user=_USER, keep=True)
    assert exc.value.error == err.ERROR_CALENDAR_EVENT_FILE_UNKNOWN
    assert list(storage.blobs) == ["K"]


def test_take_received_cited_file_of_an_event_without_organizer_copied(storage):
    other = _stored(storage, b"abc", key="K")
    processor, _ = _with_organized(storage, organizer=None, files=[other])
    assert len(processor.take_received(_event(files_cited=[_cited("K")]), calendar_user=_USER, keep=True)) == 1


def test_take_received_cited_file_without_its_bytes_dropped(storage):
    gone = CalEventFile(key="K", filename="a", mime_type="text/plain", size=1)
    processor, _ = _with_organized(storage, files=[gone])
    event = _event(files_cited=[_cited("K")])
    assert processor.take_received(event, calendar_user=_USER, keep=True) == []
    assert event.files == []


def test_take_received_cited_file_without_keep_dropped(storage):
    processor, sources = _with_organized(storage)
    event = _event(files_cited=[_cited("K")])
    assert processor.take_received(event, calendar_user=_USER, keep=False) == []
    assert event.files_cited == [] and event.files == []
    sources.get_all_owned.assert_not_called()


def test_take_received_link_to_a_file_dropped(processor, storage):
    present = _stored(storage, b"abc")
    lost = CalAttachment(url="https://dav.example.org/SOGo/dav/alice/Calendar/personal/abc.ics/s1")
    link = CalAttachment(url="https://example.org/s2")
    event = _event(files=[present], attachments=[lost, link])
    processor.take_received(event, calendar_user=_USER, keep=False)
    assert event.attachments == [link]


def test_take_received_link_of_a_file_cited_stays_without_keep(processor):
    external = CalAttachment(url="https://caldav.example.net/attachments/K")
    event = _event(files_cited=[_cited("K")], attachments=[external])
    processor.take_received(event, calendar_user=_USER, keep=False)
    assert event.attachments == [external] and event.files_cited == []


def test_take_received_link_of_a_file_cited_dropped_when_copied(storage):
    other = _stored(storage, b"abc", key="K")
    processor, _ = _with_organized(storage, files=[other])
    event = _event(files_cited=[_cited("K")], attachments=[CalAttachment(url="https://h/x.ics/K")])
    processor.take_received(event, calendar_user=_USER, keep=True)
    assert event.attachments == [] and len(event.files) == 1


def test_take_received_cited_file_already_copied_not_copied_again(storage):
    other = _stored(storage, b"abc", key="K")
    processor, _ = _with_organized(storage, files=[other])
    copy = _stored(storage, b"abc", key="K1")
    event = _event(files=[copy], files_cited=[_cited("K")])
    assert processor.take_received(event, calendar_user=_USER, keep=True) == []
    assert event.files == [copy]
    assert sorted(storage.blobs) == ["K", "K1"]


class FakeSlotSource(FakeSource):
    """Series whose detached occurrences keep their times when it moves."""

    def move_detached_slots(self, uid, old_start, new_start):
        self.slots_moved = (uid, old_start, new_start)


def test_process_update_keeping_occurrence_times_moves_their_slots(processor):
    master = _event()
    source = FakeSlotSource([master])
    later = datetime(2026, 6, 1, 10, tzinfo=timezone.utc)
    moved = CalEvent(uid="u", key="m", date_start=later, date_end=later)
    processor.process_update(
        source=source, original=master, event_update=moved, calendar_user=_USER, keep_occurrence_times=True
    )
    assert source.slots_moved == ("u", _START, later)
