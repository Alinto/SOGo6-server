"""Unit tests for ImipEmailBuilder (ImipMessage -> RFC 6047 email)."""
from app.module.calendar.imip.ImipEmailBuilder import ImipEmailBuilder
from app.module.calendar.imip.ImipFile import ImipFile
from app.module.calendar.imip.ImipFiles import ImipFiles
from app.module.calendar.imip.ImipMessage import ImipMessage
from app.module.calendar.imip.ImipMethod import ImipMethod
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalEventFile import CalEventFile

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


def _with_files():
    message = _msg()
    file = CalEventFile(key="f0", filename="compte rendu é.pdf", mime_type="application/pdf", size=3)
    message.files = ImipFiles(attached=[ImipFile(file=file, data=b"pdf", content_id="f0@example.org")])
    return ImipEmailBuilder.build_email(message)


def test_files_attached_after_the_invitation():
    """The files follow the invitation in a multipart/mixed, each with the Content-ID its ATTACH cites."""
    email = _with_files()
    assert email.get_content_type() == "multipart/mixed"
    invitation, file = list(email.iter_parts())
    assert [part.get_content_type() for part in invitation.iter_parts()] == [
        "text/plain", "text/html", "text/calendar"
    ]
    assert (file.get_content_type(), file["Content-ID"]) == ("application/pdf", "<f0@example.org>")
    assert (file.get_content_disposition(), file.get_filename()) == ("attachment", "compte rendu é.pdf")
    assert file.get_content() == b"pdf"


def test_calendar_part_unnamed_with_files():
    """The webmail reads an invitation only from a part without a name (ModuleMail.get_mail_detail)."""
    assert _part(_with_files(), "text/calendar").get_filename() is None


def test_mail_attached_as_bytes():
    """A mail stored as a file goes as bytes: a message/rfc822 part cannot be encoded in base64."""
    message = _msg()
    file = CalEventFile(key="f0", filename="old.eml", mime_type="message/rfc822", size=3)
    message.files = ImipFiles(attached=[ImipFile(file=file, data=b"eml", content_id="f0@example.org")])
    attached = list(ImipEmailBuilder.build_email(message).iter_parts())[1]
    assert (attached.get_content_type(), attached.get_content()) == ("application/octet-stream", b"eml")


def test_subject_of_a_counter():
    assert ImipEmailBuilder.build_email(_msg(ImipMethod.COUNTER))["Subject"] == "New time proposed: Team sync"


def test_subject_of_a_declinecounter():
    assert ImipEmailBuilder.build_email(_msg(ImipMethod.DECLINECOUNTER))["Subject"] == "New time declined: Team sync"
