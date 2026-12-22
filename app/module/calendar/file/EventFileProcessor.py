from __future__ import annotations

import re
import unicodedata
from dataclasses import replace
from typing import TYPE_CHECKING, ClassVar
from urllib.parse import urlsplit

from app.manager.storage.ClientStorage import ClientStorage
from app.module.calendar.CalendarConst import MAX_EVENT_FILES
from app.module.calendar.model.CalAttachment import CalAttachment
from app.module.calendar.model.CalEventFile import CalEventFile
from app.module.calendar.model.enums.CalendarPermissionAction import CalendarPermissionAction
from app.module.calendar.rrule.RecurrenceScopeProcessor import EventAction, RecurrenceScopeProcessor, ScopeResult
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_calendar
from app.utils.strings import lower_addresses

if TYPE_CHECKING:
    from app.module.calendar.acl.CalendarAclEngine import CalendarAclEngine
    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.model.CalEventSyncMeta import CalEventSyncMeta
    from app.module.calendar.model.CalendarUser import CalendarUser
    from app.module.calendar.source.CalendarSource import CalendarSource
    from app.module.calendar.source.CalendarSources import CalendarSources


class EventFileProcessor:
    """Files of the events (RFC 8607 managed attachments), kept in the file storage.

    A file belongs to a whole series: its master and its detached occurrences carry it, and the copies of its attendees
    get it by propagation, all under the same key. Two events never share a key. Only the organizer writes them, with
    the right to modify the event: one by one (create_file, update_file, delete_file), or with the event it writes,
    whose inline files are stored and whose files cited by MANAGED-ID are resolved (see take_received).
    """

    _DEFAULT_FILENAME: ClassVar[str] = "attachment"
    _DEFAULT_MIME_TYPE: ClassVar[str] = "application/octet-stream"
    _FILENAME_MAX_LENGTH: ClassVar[int] = 255
    # The content_type column of the database storage holds 128 characters
    _MIME_TYPE_MAX_LENGTH: ClassVar[int] = 127
    _MIME_TYPE: ClassVar[re.Pattern[str]] = re.compile(r"[a-z0-9!#$&^_.+-]+/[a-z0-9!#$&^_.+-]+")
    # Unicode categories removed from a name: control characters, and format ones, as a bidirectional override that
    # would show "exe.pdf" for "fdp.exe"
    _REMOVED_CATEGORIES: ClassVar[frozenset[str]] = frozenset({"Cc", "Cf"})

    def __init__(self, storage: ClientStorage, sources: CalendarSources, acl: CalendarAclEngine) -> None:
        self._storage: ClientStorage = storage
        self._sources: CalendarSources = sources
        self._acl: CalendarAclEngine = acl

    def create_file(
        self, calendar_user: CalendarUser, event_key: str, data: bytes, filename: str, mime_type: str
    ) -> tuple[CalEvent, CalEventFile]:
        """Store a file and add it to the series of an event, propagated to its attendees (see write_series).

        :param calendar_user: The organizer of the event, or the user acting on their calendar
        :param event_key: Key of the event or of one of its detached occurrences: the file belongs to the whole series
        :param data: The bytes of the file
        :param filename: Its name as the client gave it, cleaned before it is stored
        :param mime_type: Its type as the client gave it, application/octet-stream when not a media type
        :return: The master of the series written and the file added
        :raises RequestException: those of _require_file_owner, ERROR_CALENDAR_EVENT_FILES_TOO_MANY beyond
            MAX_EVENT_FILES, ERROR_CALENDAR_EVENT_UPDATE_FAILED when the file or the series cannot be written
        """
        source, event = self._require_file_owner(calendar_user, event_key)
        files: list[CalEventFile] = self._series_files(source, event)
        stored: CalEventFile = self._store_file(files, data=data, filename=filename, mime_type=mime_type)
        master: CalEvent = self._write_files(source=source, event=event, files=files + [stored], stored=[stored])
        return master, stored

    def update_file(
        self, calendar_user: CalendarUser, event_key: str, file_key: str, data: bytes, filename: str, mime_type: str
    ) -> tuple[CalEvent, CalEventFile]:
        """Replace the content of a file of an event by a new file, under a new key (RFC 8607 section 3.5); the former
        one is removed from the storage once the series is written.

        :return: The master of the series written and the new file
        :raises RequestException: those of create_file, ERROR_CALENDAR_EVENT_FILE_NOT_FOUND for a key the event does
            not have
        """
        source, event = self._require_file_owner(calendar_user, event_key)
        series: list[CalEventFile] = self._series_files(source, event)
        former: CalEventFile = self._find(series, file_key)
        others: list[CalEventFile] = [file for file in series if file.key != file_key]
        stored: CalEventFile = self._store_file(others, data=data, filename=filename, mime_type=mime_type)
        files: list[CalEventFile] = [stored if file.key == file_key else file for file in series]
        master: CalEvent = self._write_files(source=source, event=event, files=files, stored=[stored])
        self.delete_stored([former])
        return master, stored

    def delete_file(self, calendar_user: CalendarUser, event_key: str, file_key: str) -> CalEvent:
        """Remove a file from the series of an event, then from the storage.

        :return: The master of the series written
        :raises RequestException: those of _require_file_owner, ERROR_CALENDAR_EVENT_FILE_NOT_FOUND for a key the
            event does not have, ERROR_CALENDAR_EVENT_UPDATE_FAILED when the series cannot be written
        """
        source, event = self._require_file_owner(calendar_user, event_key)
        series: list[CalEventFile] = self._series_files(source, event)
        former: CalEventFile = self._find(series, file_key)
        files: list[CalEventFile] = [file for file in series if file.key != file_key]
        master: CalEvent = self._write_files(source=source, event=event, files=files, stored=[])
        self.delete_stored([former])
        return master

    def get_file(self, event: CalEvent, file_key: str) -> tuple[CalEventFile, bytes]:
        """Return a file of an event as the user reads it, with its bytes: an event shown masked has none.

        :raises RequestException: ERROR_CALENDAR_EVENT_FILE_NOT_FOUND for a key the event does not show,
            ERROR_CALENDAR_EVENT_FILE_GONE when its bytes are no longer stored
        """
        file: CalEventFile = self._find(event.files, file_key)
        return file, self.read(file)

    @staticmethod
    def init_files(source: CalendarSource, event: CalEvent) -> None:
        """Give a new event the files it starts with: the ones of its series for a new occurrence, none else. The files
        it lists are never taken as they are: a key given with an event would reach the file of another one."""
        series: CalEvent | None = (
            source.get_master_event_by_uid(event.require_uid) if event.recurrence_id is not None else None
        )
        event.files = list(series.files) if series is not None else []

    @staticmethod
    def involves(event: CalEvent) -> bool:
        """Return whether an event has files or brings some: inline (binary ATTACH) or cited by MANAGED-ID. An event
        that does not is written without the processor."""
        return (
            bool(event.files)
            or bool(event.files_cited)
            or any(attachment.data is not None for attachment in event.attachments)
        )

    def process_create(self, source: CalendarSource, event: CalEvent, calendar_user: CalendarUser) -> CalEvent:
        """Insert a new event, its files initialized (see init_files), with the files it brings when the user organizes
        it (see take_received). The files stored for it are deleted when it cannot be inserted."""
        stored: list[CalEventFile] = self.take_received(
            event, calendar_user=calendar_user, keep=calendar_user.organizes(event)
        )
        try:
            return source.insert_event(event)
        except Exception:
            self.delete_stored(stored)
            raise

    def process_update(
        self,
        source: CalendarSource,
        original: CalEvent,
        event_update: CalEvent,
        calendar_user: CalendarUser,
        keep_occurrence_times: bool = False,
    ) -> ScopeResult:
        """Apply an update of the organizer (RecurrenceScopeProcessor.process, with keep_occurrence_times). The update
        keeps the files of the event whatever it lists, and the files it brings (see take_received) join those of the
        series, whether it changed anything else or not, the update comparing no files. A new series split from it gets
        a copy of its files, made before it is written, so that two events never share a key. The files stored for the
        update are deleted when it cannot be written."""
        event_update.files = original.files
        stored: list[CalEventFile] = self.take_received(event_update, calendar_user=calendar_user, keep=True)
        split: bool = RecurrenceScopeProcessor.splits_series(original, event_update)
        copies: list[CalEventFile] = []
        try:
            if split:
                copies = self.copy(original.files)
            event_update.files = copies if split else original.files
            scope_result: ScopeResult = RecurrenceScopeProcessor.process(
                source=source,
                original=original,
                event_update=event_update,
                keep_occurrence_times=keep_occurrence_times,
            )
        except Exception:
            self.delete_stored(stored + copies)
            raise
        result: CalEvent = scope_result.result
        if split and result.uid == original.uid:
            # The series was only cut short: no new series took the copies
            self.delete_stored(copies)
        if stored:
            written: ScopeResult = self.write_series(source=source, event=result, files=result.files + stored)
            scope_result.touched.extend(written.touched)
            # The row written holds the files added: the result read before write_series does not
            scope_result.result = next((row for row, _ in written.touched if row.key == result.key), result)
        return scope_result

    def delete_with_event(self, event: CalEvent, by_organizer: bool) -> None:
        """Remove from the storage the files of an event just deleted when they go with it: its whole series deleted by
        its organizer, or by the owner of an event without organizer; a copy still asking for them gets 410. An
        occurrence deleted alone, or the copy of an attendee, leaves them."""
        if event.files and event.recurrence_id is None and (event.organizer is None or by_organizer):
            self.delete_stored(event.files)

    def take_received(self, event: CalEvent, calendar_user: CalendarUser, keep: bool) -> list[CalEventFile]:
        """Take out of an event received the files it brings: its inline files (binary ATTACH), the files it cites by
        MANAGED-ID, and the links to them or to one of its files, which a client sends back with or without their
        MANAGED-ID. When kept, the inline files are stored, and the files cited it does not have are copied from the
        events the user organizes (see _cited_files), but one with the content of a file the event has: each component
        of a series a client copies cites the same files. All are added to its files. Else they are dropped, the links
        to the files cited staying: a file of another server is only a link.

        :return: the files stored
        :raises RequestException: before storing anything, ERROR_CALENDAR_EVENT_FILE_UNKNOWN for a file cited the user
            does not organize, ERROR_CALENDAR_EVENT_FILES_TOO_MANY for more files than MAX_EVENT_FILES
        """
        received: list[CalAttachment] = event.attachments
        cited: list[str] = sorted({file.key for file in event.files_cited} - {file.key for file in event.files})
        designated: list[CalEventFile] = event.files + event.files_cited if keep else event.files
        event.attachments = [
            attachment
            for attachment in received
            if attachment.data is None and not self._designates(attachment, designated)
        ]
        event.files_cited = []
        if not keep:
            return []
        added: list[CalAttachment] = []
        for attachment in received:
            if (
                attachment.data is not None
                and not self._holds(event.files, attachment.data)
                and all(attachment.data != other.data for other in added)
            ):
                added.append(attachment)
        copied: list[CalEventFile] = [
            file
            for file in (self._cited_files(calendar_user, cited) if cited else [])
            if not self._holds_content_of(event.files, file)
        ]
        stored: list[CalEventFile] = self._store_all(event.files, inline=added, copied=copied)
        event.files = event.files + stored
        return stored

    def store(self, data: bytes, filename: str, mime_type: str) -> CalEventFile:
        """Store the bytes of a file under a new key, with its name and its type cleaned (RFC 6266 section 4.3)."""
        content_type: str = self._clean_mime_type(mime_type)
        reference: str = self._storage.save(data, content_type)
        return CalEventFile(
            key=ClientStorage.reference_key(reference),
            filename=self._clean_filename(filename),
            mime_type=content_type,
            size=len(data),
        )

    def copy(self, files: list[CalEventFile]) -> list[CalEventFile]:
        """Store the bytes of each file again under a new key: a new event never shares the key of another one. A file
        whose bytes are no longer stored is left out."""
        copies: list[CalEventFile] = []
        try:
            for file in files:
                payload: tuple[bytes, str] | None = self._storage.load(ClientStorage.make_reference(file.key))
                if payload is not None:
                    reference: str = self._storage.save(payload[0], file.mime_type)
                    copies.append(replace(file, key=ClientStorage.reference_key(reference)))
        except Exception:
            self.delete_stored(copies)
            raise
        return copies

    def read(self, file: CalEventFile) -> bytes:
        """Return the bytes of a file.

        :raises RequestException: ERROR_CALENDAR_EVENT_FILE_GONE when they are no longer stored
        """
        payload: tuple[bytes, str] | None = self._storage.load(ClientStorage.make_reference(file.key))
        if payload is None:
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_FILE_GONE)
        return payload[0]

    def delete_stored(self, files: list[CalEventFile]) -> None:
        """Remove the bytes of the files from the storage, as far as it goes: it follows a write already done, or the
        failure of one, that a blob left behind must not turn into an error (it only takes space)."""
        for file in files:
            try:
                self._storage.delete(ClientStorage.make_reference(file.key))
            # Any backend error: the database storage does not wrap the ones of its driver
            except Exception as exc:  # pylint: disable=broad-exception-caught
                logger_calendar.error("Could not delete the file %s of an event: %s", file.key, exc)

    @staticmethod
    def write_series(source: CalendarSource, event: CalEvent, files: list[CalEventFile]) -> ScopeResult:
        """Write the files of the series of an event on each of its rows, its master and its detached occurrences. The
        attendees of the server get them by propagation of the result, the others by the invitation the interface
        sends again with the files, under the same revision (SEQUENCE): a new one would make the answers of the
        external attendees obsolete."""
        master: CalEvent = source.get_master_event_by_uid(event.require_uid) or event
        rows: list[CalEvent] = [master] + [
            occurrence
            for occurrence in source.get_all_occurrences_by_uid(event.require_uid)
            if occurrence.key != master.key
        ]
        for row in rows:
            row.files = list(files)
            source.update_event(row)
        return ScopeResult(result=master, touched=[(row, EventAction.UPDATE) for row in rows])

    def _require_file_owner(self, calendar_user: CalendarUser, event_key: str) -> tuple[CalendarSource, CalEvent]:
        """Return an event and its calendar for a user who may write its files: its organizer, allowed to modify it.
        An event without organizer is the owner's (see ModuleCalendar.update_event).

        :raises RequestException: ERROR_CALENDAR_EVENT_NOT_FOUND for an unknown event, ERROR_CALENDAR_ACCESS_DENIED
            without the right to modify it, ERROR_CALENDAR_NOT_ORGANIZER for an attendee
        """
        source, event = self._sources.require_event(calendar_user.owner.uid, event_key)
        self._acl.check_permission(
            self._acl.get_permissions(source.calendar, calendar_user),
            CalendarPermissionAction.MODIFY,
            event=event,
            calendar_user=calendar_user,
        )
        if event.organizer is not None and not calendar_user.organizes(event):
            raise RequestException(error=err.ERROR_CALENDAR_NOT_ORGANIZER)
        return source, event

    def _write_files(
        self, source: CalendarSource, event: CalEvent, files: list[CalEventFile], stored: list[CalEventFile]
    ) -> CalEvent:
        """Write the files of the series of an event and propagate them to its attendees. The files just stored are
        removed when the series cannot be written, the event keeping its former ones; once written, they stay.

        :raises RequestException: ERROR_CALENDAR_EVENT_UPDATE_FAILED when the series cannot be written or propagated
        """
        try:
            scope_result: ScopeResult = self.write_series(source=source, event=event, files=files)
        except Exception as exc:
            self.delete_stored(stored)
            if isinstance(exc, RequestException):
                raise
            logger_calendar.exception("Unexpected error writing the files of event %s", event.key)
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_UPDATE_FAILED) from exc
        try:
            self._sources.propagate(scope_result=scope_result, owner_uid=source.calendar.user_uid)
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Unexpected error propagating the files of event %s", event.key)
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_UPDATE_FAILED) from exc
        return scope_result.result

    def _store_file(self, files: list[CalEventFile], data: bytes, filename: str, mime_type: str) -> CalEventFile:
        """Store a file sent alone for an event holding the given files (see _store_all).

        :raises RequestException: ERROR_CALENDAR_EVENT_FILES_TOO_MANY, ERROR_CALENDAR_EVENT_UPDATE_FAILED when the
            storage fails
        """
        try:
            inline: CalAttachment = CalAttachment(data=data, filename=filename, mime_type=mime_type)
            return self._store_all(files, inline=[inline], copied=[])[0]
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Unexpected error storing a file of an event")
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_UPDATE_FAILED) from exc

    def _store_all(
        self, files: list[CalEventFile], inline: list[CalAttachment], copied: list[CalEventFile]
    ) -> list[CalEventFile]:
        """Store the files added to an event holding the given files, all or none: the inline ones (see store), then a
        copy of the others (see copy). Every file added to an event goes through here.

        :raises RequestException: ERROR_CALENDAR_EVENT_FILES_TOO_MANY before storing anything, for more files than
            MAX_EVENT_FILES
        """
        self._check_room(files, added=len(inline) + len(copied))
        stored: list[CalEventFile] = []
        try:
            for attachment in inline:
                if attachment.data is not None:
                    stored.append(
                        self.store(
                            attachment.data, filename=attachment.filename or "", mime_type=attachment.mime_type or ""
                        )
                    )
            stored += self.copy(copied)
        except Exception:
            self.delete_stored(stored)
            raise
        return stored

    def _cited_files(self, calendar_user: CalendarUser, keys: list[str]) -> list[CalEventFile]:
        """Return the files of the given keys among the events the acting user organizes in their own calendars: only
        the one who stored a file reuses it (RFC 8607 section 3.12.2), as when a client copies or moves an event. An
        event of their calendars without organizer is theirs. Read only when an event cites a file it does not have.

        :raises RequestException: ERROR_CALENDAR_EVENT_FILE_UNKNOWN for a key none of them has
        """
        organized: dict[str, CalEventFile] = {}
        # The user organizes under any of its addresses (see CalendarUser.organizes)
        addresses: frozenset[str] = lower_addresses(calendar_user.user.mail, *calendar_user.user.extra_mail)
        for source in self._sources.get_all_owned(calendar_user.user.uid):
            metas: list[CalEventSyncMeta] = source.get_sync_metadata(with_files=True)
            for meta in metas:
                if meta.organizer is None or meta.organizer.email.lower() in addresses:
                    organized.update({file.key: file for file in meta.files})
        if any(key not in organized for key in keys):
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_FILE_UNKNOWN)
        return [organized[key] for key in keys]

    def _holds(self, files: list[CalEventFile], data: bytes) -> bool:
        """Return whether one of the files has the given content."""
        return any(self._storage.matches(ClientStorage.make_reference(file.key), data) for file in files)

    def _holds_content_of(self, files: list[CalEventFile], file: CalEventFile) -> bool:
        """Return whether one of the files has the content of another file, false when it is no longer stored."""
        payload: tuple[bytes, str] | None = self._storage.load(ClientStorage.make_reference(file.key))
        return payload is not None and self._holds(files, payload[0])

    @staticmethod
    def _series_files(source: CalendarSource, event: CalEvent) -> list[CalEventFile]:
        """Return the files of the series of an event, the ones of its master: a detached occurrence may lack them."""
        master: CalEvent | None = source.get_master_event_by_uid(event.require_uid)
        return (master or event).files

    @staticmethod
    def _designates(attachment: CalAttachment, files: list[CalEventFile]) -> bool:
        """Return whether a link is the URL of one of the files, which a server writes under the calendar object, the
        key last (see CalEventFileSerializerIcal)."""
        if attachment.url is None:
            return False
        name: str = urlsplit(attachment.url).path.rstrip("/").rsplit("/", 1)[-1]
        return any(file.key == name for file in files)

    @staticmethod
    def _find(files: list[CalEventFile], key: str) -> CalEventFile:
        """Return the file of the given key.

        :raises RequestException: ERROR_CALENDAR_EVENT_FILE_NOT_FOUND when none has it
        """
        for file in files:
            if file.key == key:
                return file
        raise RequestException(error=err.ERROR_CALENDAR_EVENT_FILE_NOT_FOUND)

    @staticmethod
    def _check_room(files: list[CalEventFile], added: int) -> None:
        """Refuse to go beyond MAX_EVENT_FILES files.

        :raises RequestException: ERROR_CALENDAR_EVENT_FILES_TOO_MANY
        """
        if len(files) + added > MAX_EVENT_FILES:
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_FILES_TOO_MANY)

    @classmethod
    def _clean_filename(cls, filename: str) -> str:
        """Keep the last segment of a name a client sent, without control or format characters, bounded."""
        name: str = re.split(r"[/\\]", filename)[-1]
        name = "".join(c for c in name if unicodedata.category(c) not in cls._REMOVED_CATEGORIES)
        name = name.strip()[: cls._FILENAME_MAX_LENGTH]
        return name or cls._DEFAULT_FILENAME

    @classmethod
    def _clean_mime_type(cls, mime_type: str) -> str:
        """Keep the media type of a Content-Type a client sent, lower case and without parameters, or
        application/octet-stream for one that is not a type or too long to be stored."""
        media_type: str = mime_type.split(";", 1)[0].strip().lower()
        if len(media_type) > cls._MIME_TYPE_MAX_LENGTH or cls._MIME_TYPE.fullmatch(media_type) is None:
            return cls._DEFAULT_MIME_TYPE
        return media_type
