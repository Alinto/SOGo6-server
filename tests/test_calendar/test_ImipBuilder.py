"""Unit tests for ImipBuilder."""
from dataclasses import replace
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from app.config.settings.DomainSettings import CalendarContactSettingsObj
from app.module.calendar.imip.ImipBuilder import ImipBuilder
from app.module.calendar.imip.ImipMethod import ImipMethod
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.CalEventFile import CalEventFile
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.module.calendar.model.enums.ScheduleAgent import ScheduleAgent
from tests.test_calendar.fake_sources import FakeSources
from tests.test_calendar.fake_storage import FakeStorage

_UTC = timezone.utc


def _make_event(**kwargs):
    defaults = dict(
        uid="evt@example.com",
        key="evt-key",
        title="Meeting",
        date_start=datetime(2026, 6, 1, 9, tzinfo=_UTC),
        date_end=datetime(2026, 6, 1, 10, tzinfo=_UTC),
    )
    defaults.update(kwargs)
    return CalEvent(**defaults)


def _organizer(email="alice@example.com"):
    return CalOrganizer(email=email, name="Alice")


def _attendee(email="bob@example.com", status=AttendeeStatus.NEEDS_ACTION):
    return CalAttendee(email=email, name="Bob", status=status)


def _fake_user(uid="bob@example.com"):
    user = MagicMock()
    user.uid = uid
    user.mail = uid
    return CalendarUser(user=user, owner=user)


# ========== Tests for ImipBuilder.build_request ==========


def _request(event, calendar_user):
    """Return the only REQUEST of a single component, None when none goes."""
    messages = ImipBuilder(FakeStorage(), FakeSources(event)).build_request(
        calendar_user, event.key, CalendarContactSettingsObj()
    )
    return messages[0] if messages else None


def test_build_request_returns_message():
    event = _make_event(organizer=_organizer(), attendees=[_attendee()])
    msg = _request(event, _fake_user("alice@example.com"))
    assert msg is not None
    assert msg.method == ImipMethod.REQUEST
    assert msg.from_email == "alice@example.com"
    assert "bob@example.com" in msg.to_emails
    assert "METHOD:REQUEST" in msg.ical_content


def _stored(storage, key, size):
    storage.blobs[key] = (b"x" * size, "application/pdf")
    return CalEventFile(key=key, filename=f"{key}.pdf", mime_type="application/pdf", size=size)


def _settings(**settings):
    return CalendarContactSettingsObj(settings)


def test_build_request_of_a_meeting_moved_between_two_calendars():
    """The client of the organizer moves the meeting between two of its calendars (see
    CalendarSources.reaches_copies): its attendees hold it, no invitation goes."""
    event = _make_event(organizer=_organizer(), attendees=[_attendee()], calendar_key="new-k")
    sources = FakeSources(event)
    sources.moved = [event.uid]
    messages = ImipBuilder(FakeStorage(), sources).build_request(
        _fake_user("alice@example.com"), event.key, CalendarContactSettingsObj()
    )
    assert messages == []


def test_build_request_cites_its_files():
    """The files a REQUEST attaches are cited by their Content-ID, the ones beyond the limit are not."""
    storage = FakeStorage()
    files = [_stored(storage, "f0", 3), _stored(storage, "f1", 2 * 1024 * 1024)]
    event = _make_event(organizer=_organizer(), attendees=[_attendee()], files=files)
    (msg,) = ImipBuilder(storage, FakeSources(event)).build_request(
        _fake_user("alice@example.com"), event.key, _settings(SOGO_D_CALENDAR_INVITATION_FILES_SIZE_LIMIT_MB=1)
    )
    unfolded = msg.ical_content.replace("\r\n ", "")
    attach = [line for line in unfolded.split("\r\n") if line.startswith("ATTACH")]
    assert attach == ["ATTACH;FILENAME=f0.pdf;FMTTYPE=application/pdf;SIZE=3:cid:f0@example.com"]
    assert [(file.file.key, file.data) for file in msg.files.attached] == [("f0", b"xxx")]
    assert [file.key for file in msg.files.left_out] == ["f1"]


@pytest.mark.parametrize("enabled, gone, attached", [(False, False, []), (True, True, [])])
def test_build_request_without_files(enabled, gone, attached):
    """No file when the domain turns them off; a file no longer stored is only named."""
    storage = FakeStorage()
    file = _stored(storage, "f0", 3)
    if gone:
        del storage.blobs["f0"]
    event = _make_event(organizer=_organizer(), attendees=[_attendee()], files=[file])
    (msg,) = ImipBuilder(storage, FakeSources(event)).build_request(
        _fake_user("alice@example.com"), event.key, _settings(SOGO_D_CALENDAR_INVITATION_FILES_ENABLED=enabled)
    )
    assert msg.files.attached == attached
    assert [file.key for file in msg.files.left_out] == (["f0"] if gone else [])


def test_build_request_storage_failure_leaves_the_file_out():
    """A storage that fails to read a file leaves it out: the invitation goes, the event being written already."""
    storage = FakeStorage()
    file = _stored(storage, "f0", 3)
    storage.load = MagicMock(side_effect=OSError("storage down"))
    event = _make_event(organizer=_organizer(), attendees=[_attendee()], files=[file])
    (msg,) = ImipBuilder(storage, FakeSources(event)).build_request(
        _fake_user("alice@example.com"), event.key, _settings()
    )
    assert (msg.files.attached, [left.key for left in msg.files.left_out]) == ([], ["f0"])


def test_build_request_one_message_per_set_of_components():
    """Each attendee gets one REQUEST with the components it attends, each one citing the files: read on the
    occurrence that invites when the series has no attendee."""
    storage = FakeStorage()
    files = [_stored(storage, "f0", 3)]
    series = _make_event(
        key="s", organizer=_organizer(), attendees=[_attendee(), _attendee("carol@example.com")], files=files
    )
    occurrence = _make_event(
        key="o",
        organizer=_organizer(),
        attendees=[_attendee(), _attendee("dave@example.com")],
        recurrence_id=datetime(2026, 6, 8, 9, tzinfo=_UTC),
        files=files,
    )
    messages = ImipBuilder(storage, FakeSources(series, occurrence)).build_request(
        _fake_user("alice@example.com"), "o", _settings()
    )
    sent = {tuple(msg.to_emails): msg for msg in messages}
    assert sorted(sent) == [("bob@example.com",), ("carol@example.com",), ("dave@example.com",)]
    assert sent[("bob@example.com",)].ical_content.count("BEGIN:VEVENT") == 2
    assert sent[("carol@example.com",)].ical_content.count("RECURRENCE-ID") == 0
    assert sent[("dave@example.com",)].ical_content.count("RECURRENCE-ID") == 1
    for msg in messages:
        assert msg.ical_content.count("cid:f0@example.com") == msg.ical_content.count("BEGIN:VEVENT")
    uninvited = replace(series, attendees=[])
    (only,) = ImipBuilder(storage, FakeSources(uninvited, occurrence)).build_request(
        _fake_user("alice@example.com"), "s", _settings()
    )
    assert [file.file.key for file in only.files.attached] == ["f0"]


def test_build_request_by_an_attendee_is_empty():
    series = _make_event(organizer=_organizer(), attendees=[_attendee()])
    assert ImipBuilder(FakeStorage(), FakeSources(series)).build_request(
        _fake_user("bob@example.com"), series.key, _settings()
    ) == []


def test_build_request_of_an_event_not_found_is_empty():
    """The event written is read again; one no longer found sends nothing, the write standing."""
    assert ImipBuilder(FakeStorage(), FakeSources()).build_request(
        _fake_user("alice@example.com"), "gone", _settings()
    ) == []


def test_build_request_no_organizer_returns_none():
    event = _make_event(attendees=[_attendee()])
    assert _request(event, _fake_user("alice@example.com")) is None


def test_build_request_no_attendees_returns_none():
    event = _make_event(organizer=_organizer())
    assert _request(event, _fake_user("alice@example.com")) is None


def test_build_request_multiple_attendees_all_in_to():
    attendees = [_attendee("b@x.com"), _attendee("c@x.com")]
    event = _make_event(organizer=_organizer(), attendees=attendees)
    msg = _request(event, _fake_user("alice@example.com"))
    assert set(msg.to_emails) == {"b@x.com", "c@x.com"}


@pytest.mark.parametrize(
    "organizer, sent",
    [
        ("bob@example.com", True),
        ("carol@example.com", True),
        # An invitation bob has received, already sent by its organizer
        ("alice@example.com", False),
    ],
)
def test_build_request_by_owner_or_acting_user(organizer, sent):
    calendar_user = CalendarUser(user=_fake_user("carol@example.com").user, owner=_fake_user("bob@example.com").owner)
    event = _make_event(organizer=_organizer(organizer), attendees=[_attendee("guest@example.com")])
    assert (_request(event, calendar_user) is not None) is sent


def _attendee_lines(ical_content):
    return [line for line in ical_content.replace("\r\n ", "").splitlines() if line.startswith("ATTENDEE")]


def test_build_request_rsvp():
    # Apple Calendar writes no RSVP: without it Outlook accepts and sends the organizer no reply
    attendees = [_attendee("bob@example.com"), _attendee("carol@example.com", status=AttendeeStatus.ACCEPTED)]
    event = _make_event(organizer=_organizer(), attendees=attendees)
    lines = _attendee_lines(_request(event, _fake_user("alice@example.com")).ical_content)
    assert ["RSVP=TRUE" in line for line in lines] == [True, False]
    assert [attendee.rsvp for attendee in event.attendees] == [False, False]


# ========== Tests for ImipBuilder.build_cancel ==========

def test_build_cancel_returns_message():
    event = _make_event(organizer=_organizer(), attendees=[_attendee()])
    msg = ImipBuilder.build_cancel(event)
    assert msg is not None
    assert msg.method == ImipMethod.CANCEL
    assert "METHOD:CANCEL" in msg.ical_content


@pytest.mark.parametrize(
    "removed, recipients",
    [
        (_attendee("carol@example.com"), ["carol@example.com"]),
        (replace(_attendee("carol@example.com"), schedule_agent=ScheduleAgent.CLIENT), None),
        (None, None),
    ],
)
def test_build_removal_cancel(removed, recipients):
    """The attendees the organizer takes off get a CANCEL listing them alone (RFC 6638 section 3.2.1.2), but the ones
    the server does not schedule; the attendees kept get none."""
    written = _make_event(organizer=_organizer(), attendees=[_attendee()], sequence=1)
    stored = replace(written, attendees=[_attendee(), *([removed] if removed else [])], sequence=0)
    messages = ImipBuilder.build_removal_cancels([(stored, written)])
    msg = messages[0] if messages else None
    assert (msg and msg.to_emails) == recipients
    if msg is not None:
        listed = [line.rsplit(":", 1)[-1] for line in _attendee_lines(msg.ical_content)]
        assert (msg.method, listed) == (ImipMethod.CANCEL, ["carol@example.com"])


def test_build_removal_cancels_one_message_per_attendee():
    """An attendee taken off a series and one of its detached occurrences gets a single CANCEL holding both."""
    series = _make_event(organizer=_organizer(), attendees=[_attendee()], sequence=1)
    occurrence = replace(
        series,
        key="occ-key",
        recurrence_id=datetime(2026, 6, 8, 9, tzinfo=_UTC),
        date_start=datetime(2026, 6, 8, 11, tzinfo=_UTC),
        date_end=datetime(2026, 6, 8, 12, tzinfo=_UTC),
    )
    taken_off = [_attendee(), _attendee("carol@example.com")]
    components = [(replace(component, attendees=taken_off), component) for component in (series, occurrence)]
    (msg,) = ImipBuilder.build_removal_cancels(components)
    assert (msg.to_emails, msg.ical_content.count("BEGIN:VEVENT")) == (["carol@example.com"], 2)


def test_build_removal_cancels_without_status():
    """A CANCEL taking off some attendees carries no STATUS (RFC 5546 section 3.2.5), the event going on for the
    others."""
    written = _make_event(organizer=_organizer(), attendees=[_attendee()], sequence=1)
    stored = replace(written, attendees=[_attendee(), _attendee("carol@example.com")])
    (msg,) = ImipBuilder.build_removal_cancels([(stored, written)])
    assert "METHOD:CANCEL" in msg.ical_content
    assert "STATUS:" not in msg.ical_content


def test_build_cancel_no_organizer_returns_none():
    event = _make_event(attendees=[_attendee()])
    assert ImipBuilder.build_cancel(event) is None


def test_build_cancel_occurrence_includes_recurrence_id():
    recid = datetime(2026, 6, 8, 9, tzinfo=_UTC)
    event = _make_event(
        organizer=_organizer(),
        attendees=[_attendee()],
        recurrence_id=recid,
    )
    msg = ImipBuilder.build_cancel(event)
    assert msg is not None
    assert "RECURRENCE-ID" in msg.ical_content


# ========== Tests for ImipBuilder.build_reply ==========

def test_build_reply_matching_attendee():
    attendee = _attendee("bob@example.com", AttendeeStatus.ACCEPTED)
    event = _make_event(organizer=_organizer("alice@example.com"), attendees=[attendee])
    msg = ImipBuilder.build_reply(event, _fake_user("bob@example.com"))
    assert msg is not None
    assert msg.method == ImipMethod.REPLY
    assert msg.from_email == "bob@example.com"
    assert msg.to_emails == ["alice@example.com"]
    # REPLY must contain only the replying attendee, not the full attendee list
    assert "METHOD:REPLY" in msg.ical_content


def test_build_reply_not_attendee_returns_none():
    event = _make_event(organizer=_organizer(), attendees=[_attendee("bob@example.com")])
    assert ImipBuilder.build_reply(event, _fake_user("carol@example.com")) is None


def test_build_reply_no_organizer_returns_none():
    event = _make_event(attendees=[_attendee("bob@example.com")])
    assert ImipBuilder.build_reply(event, _fake_user("bob@example.com")) is None


def test_build_reply_organizer_replying_to_self_returns_none():
    event = _make_event(organizer=_organizer("alice@example.com"), attendees=[_attendee("alice@example.com")])
    assert ImipBuilder.build_reply(event, _fake_user("alice@example.com")) is None


def test_build_reply_none_for_the_organizer_whose_account_writes_another_case():
    event = _make_event(organizer=_organizer("alice@example.com"), attendees=[_attendee("alice@example.com")])
    assert ImipBuilder.build_reply(event, _fake_user("Alice@Example.com")) is None


def test_build_reply_delegated_replies_for_owner_not_acting_user():
    # A delegate (carol) responds on the owner (bob)'s calendar - bob is the invitee.
    owner = MagicMock(uid="bob@example.com", mail="bob@example.com")
    actor = MagicMock(uid="carol@example.com", mail="carol@example.com")
    event = _make_event(
        organizer=_organizer("alice@example.com"),
        attendees=[_attendee("bob@example.com", AttendeeStatus.ACCEPTED)],
    )
    msg = ImipBuilder.build_reply(event, CalendarUser(user=actor, owner=owner))
    assert msg is not None
    assert msg.from_email == "bob@example.com"      # the owner (invitee), not the acting delegate
    assert msg.to_emails == ["alice@example.com"]


# ========== Tests for SCHEDULE-AGENT (RFC 6638 section 7.1) ==========

def test_build_request_skips_client_attendees():
    attendees = [
        _attendee(),
        CalAttendee(email="carol@example.com", schedule_agent=ScheduleAgent.CLIENT),
        CalAttendee(email="dave@example.com", schedule_agent=ScheduleAgent.NONE),
    ]
    event = _make_event(organizer=_organizer(), attendees=attendees)
    msg = _request(event, _fake_user("alice@example.com"))
    assert msg.to_emails == ["bob@example.com"]
    # Never in a scheduling message
    assert "SCHEDULE-AGENT" not in msg.ical_content


def test_build_request_and_cancel_all_by_client():
    attendees = [CalAttendee(email="carol@example.com", schedule_agent=ScheduleAgent.CLIENT)]
    event = _make_event(organizer=_organizer(), attendees=attendees)
    assert _request(event, _fake_user("alice@example.com")) is None
    assert ImipBuilder.build_cancel(event) is None


def test_build_reply_by_client():
    organizer = CalOrganizer(email="alice@example.com", schedule_agent=ScheduleAgent.CLIENT)
    event = _make_event(organizer=organizer, attendees=[_attendee(status=AttendeeStatus.ACCEPTED)])
    assert ImipBuilder.build_reply(event, _fake_user("bob@example.com")) is None


def test_build_request_not_to_the_organizer_among_the_attendees():
    attendees = [_attendee(), CalAttendee(email="alice@example.com")]
    event = _make_event(organizer=_organizer(), attendees=attendees)
    msg = _request(event, _fake_user("alice@example.com"))
    assert msg.to_emails == ["bob@example.com"]


def test_build_decline():
    event = _make_event(organizer=_organizer(), attendees=[_attendee(status=AttendeeStatus.ACCEPTED)])
    msg = ImipBuilder.build_decline(event, _fake_user("bob@example.com"))
    assert (msg.method, msg.to_emails) == (ImipMethod.REPLY, ["alice@example.com"])
    assert "PARTSTAT=DECLINED" in msg.ical_content
    # The event deleted is left as is
    assert event.attendance_status_for("bob@example.com") == AttendeeStatus.ACCEPTED


def test_build_request_not_to_the_organizer_listed_in_another_case():
    attendees = [_attendee(), CalAttendee(email="Alice@Example.com")]
    event = _make_event(organizer=_organizer(), attendees=attendees)
    msg = _request(event, _fake_user("alice@example.com"))
    assert msg.to_emails == ["bob@example.com"]


def test_build_decline_of_an_attendee_whose_account_writes_another_case():
    event = _make_event(organizer=_organizer(), attendees=[_attendee("bob@example.com", AttendeeStatus.ACCEPTED)])
    msg = ImipBuilder.build_decline(event, _fake_user("Bob@Example.com"))
    assert "PARTSTAT=DECLINED" in msg.ical_content


# ========== Tests for ImipBuilder.build_proposal ==========

_PROPOSED = datetime(2026, 6, 1, 11, tzinfo=_UTC)


def _proposed(**kwargs):
    attendees = [
        CalAttendee(email="bob@example.com", status=AttendeeStatus.TENTATIVE, proposed_date_start=_PROPOSED),
        _attendee("carol@example.com"),
    ]
    return _make_event(organizer=_organizer(), attendees=attendees, sequence=2, **kwargs)


def test_build_proposal():
    msg = ImipBuilder.build_proposal(_proposed(), _fake_user("bob@example.com"))
    assert (msg.method, msg.from_email, msg.to_emails) == (ImipMethod.COUNTER, "bob@example.com", ["alice@example.com"])
    assert [a.email for a in msg.event.attendees] == ["bob@example.com"]
    assert (msg.event.date_start, msg.event.date_end, msg.event.sequence) == (
        _PROPOSED,
        datetime(2026, 6, 1, 12, tzinfo=_UTC),
        2,
    )
    assert "METHOD:COUNTER" in msg.ical_content
    assert "PARTSTAT=TENTATIVE" in msg.ical_content
    assert "TO-ALL-PROPOSED-NEW-TIME" not in msg.ical_content


@pytest.mark.parametrize(
    "event, user",
    [
        (_make_event(organizer=_organizer(), attendees=[_attendee()]), "bob@example.com"),
        (
            replace(
                _proposed(), organizer=CalOrganizer(email="alice@example.com", schedule_agent=ScheduleAgent.CLIENT)
            ),
            "bob@example.com",
        ),
        (_proposed(), "alice@example.com"),
    ],
)
def test_build_proposal_none(event, user):
    """Without a proposal, when the client of the attendee schedules, or for the organizer."""
    assert ImipBuilder.build_proposal(event, _fake_user(user)) is None


def test_build_proposal_after_the_last_date():
    """A start proposed at the end of 9999 leaves no room for the duration of the event: no COUNTER, no error."""
    late = datetime(9999, 12, 31, 23, 59, tzinfo=_UTC)
    event = replace(_proposed(), attendees=[replace(_proposed().attendees[0], proposed_date_start=late)])
    assert ImipBuilder.build_proposal(event, _fake_user("bob@example.com")) is None


def test_build_proposal_current_time_for_outlook():
    """Outlook reads the DTSTART of a COUNTER as the time proposed only with the current one of the event
    (X-MS-OLK-ORIGINALSTART and X-MS-OLK-ORIGINALEND), else as the time of the event itself: no proposal to accept."""
    msg = ImipBuilder.build_proposal(_proposed(), _fake_user("bob@example.com"))
    lines = msg.ical_content.replace("\r\n ", "").splitlines()
    assert "DTSTART:20260601T110000Z" in lines
    assert "X-MS-OLK-ORIGINALSTART:20260601T090000Z" in lines
    assert "X-MS-OLK-ORIGINALEND:20260601T100000Z" in lines


def test_build_proposal_decline():
    msg = ImipBuilder.build_proposal_decline(_proposed(), "bob@example.com")
    assert (msg.method, msg.from_email, msg.to_emails) == (
        ImipMethod.DECLINECOUNTER,
        "alice@example.com",
        ["bob@example.com"],
    )
    assert [a.email for a in msg.event.attendees] == ["bob@example.com"]
    assert "METHOD:DECLINECOUNTER" in msg.ical_content
    assert "TO-ALL-PROPOSED-NEW-TIME" not in msg.ical_content


def test_build_proposal_decline_none_without_the_attendee():
    assert ImipBuilder.build_proposal_decline(_proposed(), "dave@example.com") is None


def test_build_proposal_decline_none_for_the_organizer_listed_in_another_case():
    attendees = [CalAttendee(email="Alice@Example.com", proposed_date_start=_PROPOSED)]
    event = _make_event(organizer=_organizer(), attendees=attendees, sequence=2)
    assert ImipBuilder.build_proposal_decline(event, "alice@example.com") is None


def test_build_proposal_of_a_series_moves_its_exceptions():
    """The occurrences a series excludes move with the start proposed, or they would exclude nothing."""
    series = replace(_proposed(), recurrence_exceptions=[datetime(2026, 6, 8, 9, tzinfo=_UTC)])
    msg = ImipBuilder.build_proposal(series, _fake_user("bob@example.com"))
    assert msg.event.recurrence_exceptions == [datetime(2026, 6, 8, 11, tzinfo=_UTC)]


def test_build_proposal_of_a_series_moves_its_last_occurrence():
    rule = CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY, until=datetime(2026, 6, 15, 9, tzinfo=_UTC))
    msg = ImipBuilder.build_proposal(_proposed(recurrence_rule=rule), _fake_user("bob@example.com"))
    assert msg.event.recurrence_rule.until == datetime(2026, 6, 15, 11, tzinfo=_UTC)


def test_build_proposal_current_time_written_once():
    """A copy holding the current time of another COUNTER among its kept properties gets the one of the event."""
    event = replace(_proposed(), extra_properties={"X-MS-OLK-ORIGINALSTART": "20200101T000000Z"})
    lines = ImipBuilder.build_proposal(event, _fake_user("bob@example.com")).ical_content.splitlines()
    assert [line for line in lines if line.startswith("X-MS-OLK-ORIGINALSTART")] == [
        "X-MS-OLK-ORIGINALSTART:20260601T090000Z"
    ]


# ========== Resources get no iMIP message ==========

def test_build_request_excludes_resources_but_keeps_them_in_the_payload():
    event = _make_event(organizer=_organizer(),
                        attendees=[_attendee("bob@example.com"), _attendee("room1@example.com")])
    [msg] = ImipBuilder(FakeStorage(), FakeSources(event)).build_request(
        _fake_user("alice@example.com"), event.key, CalendarContactSettingsObj(), exclude_emails={"ROOM1@example.com"}
    )
    assert msg.to_emails == ["bob@example.com"]
    assert "room1@example.com" in msg.ical_content.replace("\r\n ", "")  # unfold the 75-octet lines


def test_build_request_only_resources_sends_nothing():
    event = _make_event(organizer=_organizer(), attendees=[_attendee("room1@example.com")])
    assert ImipBuilder(FakeStorage(), FakeSources(event)).build_request(
        _fake_user("alice@example.com"), event.key, CalendarContactSettingsObj(), exclude_emails={"room1@example.com"}
    ) == []


def test_build_cancel_excludes_resources():
    event = _make_event(organizer=_organizer(),
                        attendees=[_attendee("bob@example.com"), _attendee("room1@example.com")])
    assert ImipBuilder.build_cancel(event, exclude_emails={"room1@example.com"}).to_emails == ["bob@example.com"]
    only_room = _make_event(organizer=_organizer(), attendees=[_attendee("room1@example.com")])
    assert ImipBuilder.build_cancel(only_room, exclude_emails={"room1@example.com"}) is None
