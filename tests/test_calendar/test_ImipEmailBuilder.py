"""Unit tests for ImipEmailBuilder (ImipMessage -> RFC 6047 email)."""
from app.module.calendar.imip.ImipEmailBuilder import ImipEmailBuilder
from app.module.calendar.imip.ImipMessage import ImipMessage
from app.module.calendar.imip.ImipMethod import ImipMethod
from app.module.calendar.model.CalEvent import CalEvent

_ICAL = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nMETHOD:REQUEST\r\nBEGIN:VEVENT\r\nUID:evt-1\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"


def _msg(method=ImipMethod.REQUEST, title="Team sync"):
    event = CalEvent(title=title, uid="evt-1")
    return ImipMessage(
        method=method, event=event, from_email="org@example.org",
        to_emails=["a@example.org", "b@example.org"], ical_content=_ICAL,
    )


def test_headers():
    email = ImipEmailBuilder.build_email(_msg())
    assert email["From"] == "org@example.org"
    assert email["To"] == "a@example.org, b@example.org"
    assert email["Subject"] == "Invitation: Team sync"


def _part(email, content_type):
    return next(part for part in email.walk() if part.get_content_type() == content_type)


def test_body_carries_method_and_ical():
    calendar = _part(ImipEmailBuilder.build_email(_msg()), "text/calendar")
    assert calendar.get_param("method") == "REQUEST"
    assert calendar.get_param("component") == "VEVENT"
    assert "BEGIN:VCALENDAR" in calendar.get_content()


def test_body_is_text_and_calendar():
    email = ImipEmailBuilder.build_email(_msg())
    assert email.get_content_type() == "multipart/alternative"
    assert [part.get_content_type() for part in email.iter_parts()] == ["text/plain", "text/html", "text/calendar"]


def test_subject_prefix_per_method():
    assert ImipEmailBuilder.build_email(_msg(ImipMethod.CANCEL))["Subject"] == "Cancelled: Team sync"
    assert ImipEmailBuilder.build_email(_msg(ImipMethod.REPLY))["Subject"] == "Re: Team sync"


def test_subject_falls_back_to_uid_without_title():
    assert ImipEmailBuilder.build_email(_msg(title=None))["Subject"] == "Invitation: evt-1"


def test_calendar_part_without_file_name():
    calendar = _part(ImipEmailBuilder.build_email(_msg()), "text/calendar")
    assert calendar.get_filename() is None
