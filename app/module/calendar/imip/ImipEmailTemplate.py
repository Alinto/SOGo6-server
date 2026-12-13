"""What a mail client shows of an iMIP email besides the invitation: its text and its HTML."""
from __future__ import annotations

import html
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from app.module.calendar.CalendarConst import (
    IMIP_TEXT_ALL_DAY,
    IMIP_TEXT_ATTENDEES_LABEL,
    IMIP_TEXT_CANCEL,
    IMIP_TEXT_PROPOSAL,
    IMIP_TEXT_PROPOSAL_DECLINE,
    IMIP_TEXT_FILES_LABEL,
    IMIP_TEXT_FILES_LEFT_OUT_LABEL,
    IMIP_TEXT_ORGANIZER_LABEL,
    IMIP_TEXT_REPLY,
    IMIP_TEXT_REQUEST,
    IMIP_TEXT_WHEN_LABEL,
    IMIP_TEXT_WHERE_LABEL,
)
from app.module.calendar.imip.ImipMethod import ImipMethod
from app.module.calendar.serializer.CalEventSerializerDict import CalEventSerializerDict
from app.utils.strings import readable_size

if TYPE_CHECKING:
    from app.module.calendar.imip.ImipMessage import ImipMessage
    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.model.CalEventFile import CalEventFile

_TEXT: dict[ImipMethod, str] = {
    ImipMethod.REQUEST: IMIP_TEXT_REQUEST,
    ImipMethod.REPLY: IMIP_TEXT_REPLY,
    ImipMethod.CANCEL: IMIP_TEXT_CANCEL,
    ImipMethod.COUNTER: IMIP_TEXT_PROPOSAL,
    ImipMethod.DECLINECOUNTER: IMIP_TEXT_PROPOSAL_DECLINE,
}
# The messages of an attendee, which carry its answer and name it as their only attendee
_FROM_ATTENDEE: frozenset[ImipMethod] = frozenset({ImipMethod.REPLY, ImipMethod.COUNTER})
_UTC: str = "UTC"
_DAY: str = "%Y-%m-%d"
_TIME: str = "%H:%M"

# Inline styles only: most mail clients drop the <style> of a message
_PAGE: str = (
    '<div style="font-family:-apple-system,\'Segoe UI\',Helvetica,Arial,sans-serif;max-width:560px;'
    'margin:0 0 24px;border:1px solid #d0d7de;border-radius:8px;padding:20px;color:#1f2328">'
    '<p style="margin:0 0 4px;color:#57606a;font-size:13px">{headline}</p>'
    '<h1 style="margin:0 0 16px;font-size:20px;font-weight:600">{title}</h1>'
    '<table style="border-collapse:collapse;font-size:14px">{rows}</table>{description}</div>'
)
_ROW: str = (
    '<tr><td style="padding:4px 16px 4px 0;color:#57606a;vertical-align:top">{label}</td>'
    '<td style="padding:4px 0">{value}</td></tr>'
)
_DESCRIPTION: str = '<p style="margin:16px 0 0;white-space:pre-wrap;font-size:14px">{description}</p>'

_dict_serializer: CalEventSerializerDict = CalEventSerializerDict()


class ImipEmailTemplate:
    """Writes the text and the HTML of an iMIP email: who sends what, then the title, the time of the event in its time
    zone (from dates_with_tz, UTC without one), its place, organizer, attendees, the files the mail attaches and the
    ones it leaves out, and its description. Untranslated English,
    as the subjects; the values of the event are escaped in the HTML."""

    @staticmethod
    def text(message: ImipMessage, title: str) -> str:
        """Return the text/plain part of an iMIP email."""
        lines: list[str] = [f"{ImipEmailTemplate._headline(message)}: {title}", ""]
        lines += [f"{label}: {value}" for label, value in ImipEmailTemplate._rows(message)]
        if message.event.description:
            lines += ["", message.event.description]
        return "\n".join(lines) + "\n"

    @staticmethod
    def html(message: ImipMessage, title: str) -> str:
        """Return the text/html part of an iMIP email."""
        rows: str = "".join(
            _ROW.format(label=html.escape(label), value=html.escape(value))
            for label, value in ImipEmailTemplate._rows(message)
        )
        description: str = (
            _DESCRIPTION.format(description=html.escape(message.event.description))
            if message.event.description
            else ""
        )
        return _PAGE.format(
            headline=html.escape(ImipEmailTemplate._headline(message)),
            title=html.escape(title),
            rows=rows,
            description=description,
        )

    @staticmethod
    def _headline(message: ImipMessage) -> str:
        """Return who sends what, with the answer of a reply or of a proposal."""
        answer: str = ""
        if message.method in _FROM_ATTENDEE and message.event.attendees:
            answer = f" ({message.event.attendees[0].status.value})"
        return f"{message.from_email} {_TEXT[message.method]}{answer}"

    @staticmethod
    def _rows(message: ImipMessage) -> list[tuple[str, str]]:
        """Return the label and the value of each detail the event has, the time proposed for a proposal; the
        attendees of a reply or of a proposal are its sender."""
        event: CalEvent = message.event
        rows: list[tuple[str, str]] = []
        when: str | None = ImipEmailTemplate._when(event)
        if when is not None:
            rows.append((IMIP_TEXT_WHEN_LABEL, when))
        if event.location:
            rows.append((IMIP_TEXT_WHERE_LABEL, event.location))
        if event.organizer is not None:
            rows.append((IMIP_TEXT_ORGANIZER_LABEL, event.organizer.email))
        if event.attendees and message.method not in _FROM_ATTENDEE:
            attendees: list[str] = [
                f"{attendee.name} <{attendee.email}>" if attendee.name else attendee.email
                for attendee in event.attendees
            ]
            rows.append((IMIP_TEXT_ATTENDEES_LABEL, ", ".join(attendees)))
        if message.files.attached:
            attached: list[CalEventFile] = [file.file for file in message.files.attached]
            rows.append((IMIP_TEXT_FILES_LABEL, ImipEmailTemplate._files(attached)))
        if message.files.left_out:
            rows.append((IMIP_TEXT_FILES_LEFT_OUT_LABEL, ImipEmailTemplate._files(message.files.left_out)))
        return rows

    @staticmethod
    def _files(files: list[CalEventFile]) -> str:
        """Return the names of files with their size."""
        return ", ".join(f"{file.filename} ({readable_size(file.size)})" for file in files)

    @staticmethod
    def _when(event: CalEvent) -> str | None:
        """Return the time of an event in its time zone, read in its dates_with_tz, else in UTC: the start and the
        end, the date of the end only when it is another day. The days of an event on the day are the ones of its UTC
        dates, as its iCalendar writes them (see CalEventSerializerIcal), its end excluded."""
        if event.date_start is None or event.date_end is None:
            return None
        if event.all_day:
            last: datetime = event.date_end - timedelta(days=1)
            days: str = (
                event.date_start.strftime(_DAY)
                if last.date() <= event.date_start.date()
                else f"{event.date_start:{_DAY}} - {last:{_DAY}}"
            )
            return f"{days} ({IMIP_TEXT_ALL_DAY})"
        dates: dict[str, str | None] = _dict_serializer.serialize(event)["dates_with_tz"]
        start_text: str | None = dates["date_start_tz_event"]
        end_text: str | None = dates["date_end_tz_event"]
        zone: str = event.timezone or _UTC
        start: datetime = datetime.fromisoformat(start_text) if start_text else event.date_start
        end: datetime = datetime.fromisoformat(end_text) if end_text else event.date_end
        if start_text is None or end_text is None:
            zone = _UTC
        end_format: str = _TIME if end.date() == start.date() else f"{_DAY} {_TIME}"
        return f"{start:{_DAY} {_TIME}} - {end:{end_format}} ({zone})"
