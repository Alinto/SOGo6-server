from unittest.mock import MagicMock, patch

from app.module.calendar.imip.ImipEmailBuilder import ImipEmailBuilder
from app.module.calendar.imip.ImipMessage import ImipMessage
from app.module.calendar.imip.ImipMethod import ImipMethod
from app.module.calendar.imip.ImipSender import ImipSender
from app.module.calendar.model.CalEvent import CalEvent


def _message():
    return ImipMessage(
        method=ImipMethod.REQUEST,
        event=CalEvent(uid="evt-1", title="Sync"),
        from_email="org@example.org",
        to_emails=["a@example.org", "b@example.org"],
        ical_content="BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n",
    )


def test_one_mail_per_recipient_built_once():
    """Each attendee gets their own mail, the mail being built and its files encoded once."""
    outgoing = MagicMock()
    sent = []
    outgoing.send_raw_message.side_effect = lambda account, email: sent.append(email["To"])
    with patch.object(ImipEmailBuilder, "build_email", wraps=ImipEmailBuilder.build_email) as build:
        ImipSender.send(outgoing, _message())
    assert sent == ["a@example.org", "b@example.org"]
    assert build.call_count == 1


def test_failure_of_one_recipient_does_not_stop_the_others():
    outgoing = MagicMock()
    outgoing.send_raw_message.side_effect = [OSError("refused"), None]
    ImipSender.send(outgoing, _message())
    assert outgoing.send_raw_message.call_count == 2
