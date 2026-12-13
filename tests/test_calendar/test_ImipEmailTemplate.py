"""Unit tests for ImipEmailTemplate (the text and the HTML of an iMIP email)."""
from datetime import datetime, timezone

from app.module.calendar.imip.ImipEmailTemplate import ImipEmailTemplate
from app.module.calendar.imip.ImipFile import ImipFile
from app.module.calendar.imip.ImipFiles import ImipFiles
from app.module.calendar.imip.ImipMessage import ImipMessage
from app.module.calendar.imip.ImipMethod import ImipMethod
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalEventFile import CalEventFile
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus


def _msg(method=ImipMethod.REQUEST, **event_fields):
    fields = {
        "title": "Team sync",
        "uid": "evt-1",
        "date_start": datetime(2026, 12, 15, 9, tzinfo=timezone.utc),
        "date_end": datetime(2026, 12, 15, 10, tzinfo=timezone.utc),
        "timezone": "Europe/Paris",
        "organizer": CalOrganizer(email="org@example.org"),
        "attendees": [CalAttendee(email="a@example.org"), CalAttendee(email="b@example.org", name="Bob")],
    }
    fields.update(event_fields)
    return ImipMessage(
        method=method, event=CalEvent(**fields), from_email="org@example.org", to_emails=["a@example.org"]
    )


def test_text_of_an_invitation():
    text = ImipEmailTemplate.text(_msg(location="Room 1", description="Agenda\nItem"), title="Team sync")
    assert text.splitlines() == [
        "org@example.org invites you to: Team sync",
        "",
        "When: 2026-12-15 10:00 - 11:00 (Europe/Paris)",
        "Where: Room 1",
        "Organizer: org@example.org",
        "Attendees: a@example.org, Bob <b@example.org>",
        "",
        "Agenda",
        "Item",
    ]


def test_when_in_utc_without_time_zone():
    text = ImipEmailTemplate.text(_msg(timezone=None), title="Team sync")
    assert "When: 2026-12-15 09:00 - 10:00 (UTC)" in text.splitlines()


def test_when_over_several_days():
    text = ImipEmailTemplate.text(_msg(date_end=datetime(2026, 12, 16, 10, tzinfo=timezone.utc)), title="Team sync")
    assert "When: 2026-12-15 10:00 - 2026-12-16 11:00 (Europe/Paris)" in text.splitlines()


def test_when_all_day():
    # Its days in UTC, as its iCalendar writes them, whatever its time zone; the end excluded
    message = _msg(
        all_day=True,
        timezone="America/New_York",
        date_start=datetime(2026, 12, 15, tzinfo=timezone.utc),
        date_end=datetime(2026, 12, 17, tzinfo=timezone.utc),
    )
    assert "When: 2026-12-15 - 2026-12-16 (all day)" in ImipEmailTemplate.text(message, title="Team sync").splitlines()


def test_text_of_a_reply():
    message = _msg(ImipMethod.REPLY, attendees=[CalAttendee(email="org@example.org", status=AttendeeStatus.ACCEPTED)])
    assert ImipEmailTemplate.text(message, title="Team sync").splitlines()[0] == (
        "org@example.org answered (accepted): Team sync"
    )


def test_html_of_an_invitation():
    page = ImipEmailTemplate.html(_msg(location="Room 1"), title="Team sync")
    assert "org@example.org invites you to" in page
    assert ">Team sync</h1>" in page
    assert "2026-12-15 10:00 - 11:00 (Europe/Paris)" in page
    assert "Room 1" in page


def test_html_escapes_the_event():
    page = ImipEmailTemplate.html(_msg(location="<b>Room</b>", description="a & b"), title="<script>x</script>")
    assert "<script>" not in page and "<b>Room" not in page
    assert "&lt;script&gt;x&lt;/script&gt;" in page
    assert "a &amp; b" in page


def test_files_listed():
    """The files a mail attaches are listed, and the ones it leaves out named with their size."""
    attached = CalEventFile(key="f0", filename="plan<1>.pdf", mime_type="application/pdf", size=2048)
    left = CalEventFile(key="f1", filename="big.zip", mime_type="application/zip", size=9 * 1024 * 1024)
    message = _msg()
    message.files = ImipFiles(attached=[ImipFile(file=attached, data=b"", content_id="f0@x")], left_out=[left])
    text = ImipEmailTemplate.text(message=message, title="Team sync")
    assert "Files: plan<1>.pdf (2.0 KB)" in text
    assert "Not attached: big.zip (9.0 MB)" in text
    assert "plan&lt;1&gt;.pdf (2.0 KB)" in ImipEmailTemplate.html(message=message, title="Team sync")


def test_text_of_a_counter():
    """A proposal names its answer and the time proposed, without the attendees."""
    proposing = CalAttendee(email="org@example.org", status=AttendeeStatus.TENTATIVE)
    message = _msg(ImipMethod.COUNTER, attendees=[proposing])
    lines = ImipEmailTemplate.text(message, title="Team sync").splitlines()
    assert lines[0] == "org@example.org proposes a new time (tentative): Team sync"
    assert not any(line.startswith("Attendees") for line in lines)


def test_text_of_a_declinecounter():
    lines = ImipEmailTemplate.text(_msg(ImipMethod.DECLINECOUNTER), title="Team sync").splitlines()
    assert lines[0] == "org@example.org declined the new time proposed for: Team sync"
