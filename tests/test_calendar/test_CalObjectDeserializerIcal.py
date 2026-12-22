"""Unit tests for CalObjectDeserializerIcal - the VCALENDAR of one event and its occurrences, or of one task."""

from dataclasses import replace
from datetime import datetime, timezone

import pytest

from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalConferenceData import CalConferenceData
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.module.calendar.model.enums.ShowAs import ShowAs
from app.module.calendar.serializer.CalEventDeserializerIcal import CalEventDeserializerIcal
from app.module.calendar.serializer.CalEventsDeserializerIcal import CalEventsDeserializerIcal
from app.module.calendar.serializer.CalObjectDeserializerIcal import CalObjectDeserializerIcal
from app.utils import errors as err
from app.utils.exceptions import BugException, RequestException

_UTC = timezone.utc
_RRULE = "RRULE:FREQ=DAILY;COUNT=5"


def _at(day, hour=9):
    return datetime(2026, 12, day, hour, tzinfo=_UTC)


def _component(name, uid, *lines, start=_at(1)):
    stamp = start.strftime("%Y%m%dT%H%M%SZ")
    end = start.replace(hour=start.hour + 1).strftime("%Y%m%dT%H%M%SZ")
    dates = [f"DTSTART:{stamp}", f"DTEND:{end}"] if name == "VEVENT" else [f"DTSTART:{stamp}"]
    return "\r\n".join([f"BEGIN:{name}", f"UID:{uid}", *dates, *lines, f"END:{name}"])


def _ics(*components):
    return "\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Test//EN", *components, "END:VCALENDAR", ""])


def _occurrence(uid, day, *lines):
    return _component("VEVENT", uid, f"RECURRENCE-ID:{_at(day).strftime('%Y%m%dT%H%M%SZ')}", *lines, start=_at(day))


def _deserializer():
    return CalObjectDeserializerIcal(CalEventsDeserializerIcal(CalEventDeserializerIcal(default_timezone="UTC")))


SERIES = CalEvent(
    key="k-series",
    calendar_key="k-cal",
    object_name="series.ics",
    uid="series@example.org",
    title="Series",
    component_type=ComponentType.EVENT,
    date_start=_at(1),
    date_end=_at(1, 10),
    recurrence_rule=CalRecurrenceRule(frequency=RecurrenceFrequency.DAILY, count=5),
    conference_data=CalConferenceData(type="meet", url="https://meet.example.org/a"),
)
DETACHED = replace(
    SERIES,
    key="k-detached",
    title="Moved",
    date_start=_at(3, 11),
    date_end=_at(3, 12),
    recurrence_rule=None,
    recurrence_id=_at(3),
)


# ========== Tests for deserialize ==========


def test_event():
    (event,) = _deserializer().deserialize(_ics(_component("VEVENT", "a@example.org", "SUMMARY:A")))
    assert (event.uid, event.title, event.component_type) == ("a@example.org", "A", ComponentType.EVENT)


def test_series_first_then_occurrences_by_recurrence_id():
    ics = _ics(
        _occurrence("s@example.org", 4),
        _occurrence("s@example.org", 2),
        _component("VEVENT", "s@example.org", _RRULE),
    )
    events = _deserializer().deserialize(ics)
    assert [event.recurrence_id for event in events] == [None, _at(2), _at(4)]


@pytest.mark.parametrize(
    "ics, error",
    [
        ("not iCalendar", err.ERROR_CALENDAR_ICS_PARSE_FAILED),
        (_ics(), err.ERROR_CALENDAR_ICS_PARSE_FAILED),
        (_ics(_component("VEVENT", "")), err.ERROR_CALENDAR_ICS_PARSE_FAILED),
        (_ics(_component("VEVENT", "a", "SUMMARY:a\x00b")), err.ERROR_CALENDAR_ICS_PARSE_FAILED),
        (_ics(_component("VEVENT", "a"), _component("VEVENT", "b")), err.ERROR_CALENDAR_ICS_EVENTS_INVALID),
        (_ics(_component("VEVENT", "a"), _component("VTODO", "a")), err.ERROR_CALENDAR_ICS_EVENTS_INVALID),
        (_ics(_component("VEVENT", "a", _RRULE), _component("VEVENT", "a")), err.ERROR_CALENDAR_ICS_EVENTS_INVALID),
        (
            _ics(_component("VEVENT", "a", _RRULE), _occurrence("a", 2), _occurrence("a", 2)),
            err.ERROR_CALENDAR_ICS_EVENTS_INVALID,
        ),
        (_ics(_occurrence("a", 2)), err.ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED),
        (_ics(_component("VEVENT", "a"), _occurrence("a", 2)), err.ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED),
        (
            _ics(_component("VTODO", "a", _RRULE), _component("VTODO", "a", "RECURRENCE-ID:20261202T090000Z")),
            err.ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED,
        ),
    ],
)
def test_refused(ics, error):
    with pytest.raises(RequestException) as ex:
        _deserializer().deserialize(ics)
    assert ex.value.error is error


def test_too_many_occurrences(monkeypatch):
    monkeypatch.setattr("app.module.calendar.serializer.CalObjectDeserializerIcal.MAX_EVENT_ICS_OCCURRENCES", 1)
    ics = _ics(_component("VEVENT", "a", _RRULE), _occurrence("a", 2), _occurrence("a", 3))
    with pytest.raises(RequestException) as ex:
        _deserializer().deserialize(ics)
    assert ex.value.error is err.ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED


# ========== Tests for deserialize_with_update ==========


def test_update_keeps_what_icalendar_does_not_hold():
    ics = _ics(_component("VEVENT", "series@example.org", _RRULE, "SUMMARY:Renamed"))
    (series,) = _deserializer().deserialize_with_update([SERIES], ics)
    assert series.title == "Renamed"
    assert (series.key, series.calendar_key, series.object_name) == ("k-series", "k-cal", "series.ics")
    assert series.conference_data == SERIES.conference_data


def test_update_keeps_organizer_not_named():
    stored = replace(SERIES, organizer=CalOrganizer(email="alice@example.org"))
    (series,) = _deserializer().deserialize_with_update([stored], _ics(_component("VEVENT", "series@example.org")))
    assert series.organizer == stored.organizer


def test_update_keeps_last_answers_of_attendees():
    answered = CalAttendee(
        email="bob@example.org", status=AttendeeStatus.ACCEPTED, reply_sequence=2, reply_dtstamp=_at(1, 8)
    )
    stored = replace(SERIES, attendees=[answered])
    ics = _ics(_component("VEVENT", "series@example.org", _RRULE, "ATTENDEE;PARTSTAT=ACCEPTED:mailto:bob@example.org"))
    (series,) = _deserializer().deserialize_with_update([stored], ics)
    assert series.attendees == [answered]


def test_update_keeps_last_answers_of_attendees_written_in_another_case():
    answered = CalAttendee(
        email="Bob@Example.org", status=AttendeeStatus.ACCEPTED, reply_sequence=2, reply_dtstamp=_at(1, 8)
    )
    stored = replace(SERIES, attendees=[answered])
    ics = _ics(_component("VEVENT", "series@example.org", _RRULE, "ATTENDEE;PARTSTAT=ACCEPTED:mailto:bob@example.org"))
    (series,) = _deserializer().deserialize_with_update([stored], ics)
    assert (series.attendees[0].reply_sequence, series.attendees[0].reply_dtstamp) == (2, _at(1, 8))


def test_update_takes_transparency():
    ics = _ics(_component("VEVENT", "series@example.org", _RRULE, "TRANSP:TRANSPARENT"))
    (series,) = _deserializer().deserialize_with_update([SERIES], ics)
    assert series.show_as == ShowAs.FREE


def test_update_occurrences_on_their_components():
    ics = _ics(
        _component("VEVENT", "series@example.org", _RRULE),
        _occurrence("series@example.org", 3, "SUMMARY:Moved again"),
        _occurrence("series@example.org", 4, "SUMMARY:New"),
    )
    series, detached, new = _deserializer().deserialize_with_update([SERIES, DETACHED], ics)
    assert (series.key, series.recurrence_id) == ("k-series", None)
    assert (detached.key, detached.recurrence_id, detached.title) == ("k-detached", _at(3), "Moved again")
    # A new occurrence is a change of the series for its slot, as "this occurrence" of the REST API
    assert (new.key, new.recurrence_id, new.title) == ("k-series", _at(4), "New")


def test_update_occurrence_keeps_exceptions_of_its_series():
    # The database keeps the EXDATE of its series in a detached occurrence, which is not served
    detached = replace(DETACHED, recurrence_exceptions=[_at(2)])
    ics = _ics(_component("VEVENT", "series@example.org", _RRULE), _occurrence("series@example.org", 3))
    _, occurrence = _deserializer().deserialize_with_update([SERIES, detached], ics)
    assert occurrence.recurrence_exceptions == [_at(2)]


def test_update_keeps_slots_of_detached_occurrences():
    # The database keeps the slot of a detached occurrence in the EXDATE of its series, which is not served
    stored = replace(SERIES, recurrence_exceptions=[_at(3), _at(2)])
    ics = _ics(
        _component("VEVENT", "series@example.org", _RRULE, "EXDATE:20261202T090000Z"),
        _occurrence("series@example.org", 3),
    )
    series, _ = _deserializer().deserialize_with_update([stored, DETACHED], ics)
    # Same slots: the order stored is kept, another order being a change of the recurrence
    assert series.recurrence_exceptions == [_at(3), _at(2)]


def test_update_gives_back_slot_of_occurrence_removed():
    stored = replace(SERIES, recurrence_exceptions=[_at(3)])
    (series,) = _deserializer().deserialize_with_update(
        [stored, DETACHED], _ics(_component("VEVENT", "series@example.org", _RRULE))
    )
    assert series.recurrence_exceptions == []


INVITATION = replace(
    SERIES,
    organizer=CalOrganizer(email="alice@example.org"),
    attendees=[CalAttendee(email="bob@example.org", status=AttendeeStatus.ACCEPTED)],
    recurrence_exceptions=[_at(3)],
)
# The occurrence the server detached for an answer of bob to it alone, at its slot
ANSWERED = replace(
    INVITATION,
    key="k-answered",
    date_start=_at(3),
    date_end=_at(3, 10),
    recurrence_rule=None,
    recurrence_exceptions=[],
    recurrence_id=_at(3),
    sequence=1,
    attendees=[CalAttendee(email="bob@example.org", status=AttendeeStatus.DECLINED)],
)


def test_update_series_moved_with_its_occurrences():
    """A client moving a series names its detached occurrences at their slots moved as much (RFC 5545 section
    3.8.4.4), each one written at the time it gives, on its stored row; the slots out of the series move with it."""
    stored = replace(SERIES, recurrence_exceptions=[_at(3)])
    ics = _ics(
        _component("VEVENT", "series@example.org", _RRULE, start=_at(1, 10)),
        _component("VEVENT", "series@example.org", "RECURRENCE-ID:20261203T100000Z", start=_at(3, 11)),
    )
    series, occurrence = _deserializer().deserialize_with_update([stored, DETACHED], ics)
    assert (series.date_start, series.recurrence_exceptions) == (_at(1, 10), [_at(3, 10)])
    assert (occurrence.key, occurrence.recurrence_id, occurrence.date_start) == ("k-detached", _at(3, 10), _at(3, 11))


def test_update_series_moved_with_an_occurrence_at_its_former_slot_refused():
    ics = _ics(
        _component("VEVENT", "series@example.org", _RRULE, start=_at(1, 10)),
        _occurrence("series@example.org", 3),
    )
    with pytest.raises(RequestException) as raised:
        _deserializer().deserialize_with_update([SERIES, DETACHED], ics)
    assert raised.value.error == err.ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED


def test_update_keeps_an_occurrence_of_answers_not_read():
    """A client writing the series it read before an attendee answered one occurrence alone keeps it: its slot stays
    out of the series, which no reinstated occurrence reschedules, and the answer stays."""
    ics = _ics(_component("VEVENT", "series@example.org", _RRULE, "ORGANIZER:mailto:alice@example.org"))
    series, occurrence = _deserializer().deserialize_with_update([INVITATION, ANSWERED], ics)
    assert series.recurrence_exceptions == [_at(3)]
    answer = occurrence.attendance_status_for("bob@example.org")
    assert (occurrence.key, answer) == ("k-answered", AttendeeStatus.DECLINED)


def test_update_series_moved_moves_its_occurrences_of_answers():
    """An occurrence detached for answers alone is one of the series: moved with it, the client sending it at the time
    it had; an occurrence the organizer changed keeps the time the client gives."""
    ics = _ics(
        _component("VEVENT", "series@example.org", _RRULE, "ORGANIZER:mailto:alice@example.org", start=_at(1, 10)),
        _component(
            "VEVENT",
            "series@example.org",
            "RECURRENCE-ID:20261203T100000Z",
            "ORGANIZER:mailto:alice@example.org",
            "ATTENDEE;PARTSTAT=DECLINED:mailto:bob@example.org",
            start=_at(3),
        ),
    )
    _, occurrence = _deserializer().deserialize_with_update([INVITATION, ANSWERED], ics)
    assert (occurrence.date_start, occurrence.date_end) == (_at(3, 10), _at(3, 11))


# The database keeps in a detached occurrence the EXDATE of its series when it was detached
INVITATION_WITH_EXDATE = replace(INVITATION, recurrence_exceptions=[_at(2), _at(3)])
ANSWERED_AFTER_EXDATE = replace(ANSWERED, recurrence_exceptions=[_at(2)])


def test_update_series_moved_moves_its_occurrences_of_answers_after_an_exdate():
    ics = _ics(
        _component(
            "VEVENT",
            "series@example.org",
            _RRULE,
            "ORGANIZER:mailto:alice@example.org",
            "EXDATE:20261202T100000Z",
            start=_at(1, 10),
        ),
        _component(
            "VEVENT",
            "series@example.org",
            "RECURRENCE-ID:20261203T100000Z",
            "ORGANIZER:mailto:alice@example.org",
            "ATTENDEE;PARTSTAT=DECLINED:mailto:bob@example.org",
            start=_at(3),
        ),
    )
    _, occurrence = _deserializer().deserialize_with_update([INVITATION_WITH_EXDATE, ANSWERED_AFTER_EXDATE], ics)
    assert (occurrence.date_start, occurrence.date_end) == (_at(3, 10), _at(3, 11))


def test_update_keeps_an_occurrence_of_answers_not_read_after_an_exdate():
    ics = _ics(
        _component(
            "VEVENT", "series@example.org", _RRULE, "ORGANIZER:mailto:alice@example.org", "EXDATE:20261202T090000Z"
        )
    )
    components = _deserializer().deserialize_with_update([INVITATION_WITH_EXDATE, ANSWERED_AFTER_EXDATE], ics)
    assert [component.key for component in components[1:]] == ["k-answered"]


def test_update_removes_an_occurrence_of_answers_excluded():
    # The client cancels the occurrence: it excludes its slot
    ics = _ics(
        _component(
            "VEVENT", "series@example.org", _RRULE, "ORGANIZER:mailto:alice@example.org", "EXDATE:20261203T090000Z"
        )
    )
    (series,) = _deserializer().deserialize_with_update([INVITATION, ANSWERED], ics)
    assert series.recurrence_exceptions == [_at(3)]


@pytest.mark.parametrize(
    "stored, ics, error",
    [
        ([SERIES], _ics(_component("VEVENT", "other@example.org")), err.ERROR_CALENDAR_EVENT_DUPLICATE),
        ([SERIES], _ics(_component("VTODO", "series@example.org")), err.ERROR_CALENDAR_EVENT_TYPE_CHANGED),
        (
            [SERIES, DETACHED],
            _ics(_component("VEVENT", "series@example.org", _RRULE, start=_at(1, 8))),
            err.ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED,
        ),
        ([DETACHED], _ics(_component("VEVENT", "series@example.org")), err.ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED),
    ],
)
def test_update_refused(stored, ics, error):
    with pytest.raises(RequestException) as ex:
        _deserializer().deserialize_with_update(stored, ics)
    assert ex.value.error is error


def test_update_occurrences_without_series():
    # An invitation to some occurrences of a series only: each component on its own
    second = replace(DETACHED, key="k-second", recurrence_id=_at(4), date_start=_at(4), date_end=_at(4, 10))
    ics = _ics(_occurrence("series@example.org", 3, "SUMMARY:Answered"), _occurrence("series@example.org", 4))
    first, fourth = _deserializer().deserialize_with_update([DETACHED, second], ics)
    assert (first.key, first.recurrence_id, first.title) == ("k-detached", _at(3), "Answered")
    assert (fourth.key, fourth.recurrence_id) == ("k-second", _at(4))


def test_update_unknown_occurrence_without_series_refused():
    with pytest.raises(RequestException) as ex:
        _deserializer().deserialize_with_update([DETACHED], _ics(_occurrence("series@example.org", 4)))
    assert ex.value.error is err.ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED


def test_update_without_stored_components():
    with pytest.raises(BugException):
        _deserializer().deserialize_with_update([], _ics(_component("VEVENT", "series@example.org")))


def test_update_by_components_read():
    assert _deserializer().deserialize_with_update([SERIES], [DETACHED]) == [DETACHED]


def test_update_keeps_order_of_attendees():
    # The order of the ATTENDEE properties holds nothing: a client reordering them changes nothing
    attendees = [CalAttendee(email="bob@example.org"), CalAttendee(email="carol@example.org")]
    ics = _ics(
        _component(
            "VEVENT",
            "series@example.org",
            "ATTENDEE;PARTSTAT=NEEDS-ACTION:mailto:dave@example.org",
            "ATTENDEE;PARTSTAT=NEEDS-ACTION:mailto:carol@example.org",
            "ATTENDEE;PARTSTAT=NEEDS-ACTION:mailto:bob@example.org",
        )
    )
    (series,) = _deserializer().deserialize_with_update([replace(SERIES, attendees=attendees)], ics)
    assert [attendee.email for attendee in series.attendees] == [
        "bob@example.org",
        "carol@example.org",
        "dave@example.org",
    ]


def test_update_takes_files_cited():
    ics = _ics(
        _component(
            "VEVENT", "series@example.org", _RRULE, "ATTACH;MANAGED-ID=k1;FILENAME=a.pdf:https://h/series.ics/k1"
        )
    )
    (series,) = _deserializer().deserialize_with_update([SERIES], ics)
    assert [file.key for file in series.files_cited] == ["k1"]
