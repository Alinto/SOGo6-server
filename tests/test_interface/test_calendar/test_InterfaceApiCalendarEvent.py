"""Unit tests for InterfaceApiCalendarEvent - event CRUD methods."""
from dataclasses import replace
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from app.module.calendar.model.CalendarUser import CalendarUser

import pytest

from app.config.settings.DomainSettings import CalendarContactSettingsObj
from app.interface.calendar.InterfaceApiCalendarEvent import InterfaceApiCalendarEvent
from app.interface.calendar.InterfaceApiCalendarFreeBusy import InterfaceApiCalendarFreeBusy
from app.module.auth.model.UserSourceResource import UserSourceResource
from app.module.calendar.attendance.AttendanceEngine import AttendanceEngine
from app.module.calendar.booking.ResourceBookingException import ResourceBookingException
from app.module.calendar.booking.ResourceConflict import ResourceConflict
from app.module.calendar.imip.ImipBuilder import ImipBuilder
from app.module.calendar.imip.ImipMessage import ImipMessage
from app.module.calendar.imip.ImipMethod import ImipMethod
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.ShowAs import ShowAs
from app.module.calendar.serializer.CalEventDeserializerDict import CalEventDeserializerDict
from app.module.calendar.serializer.CalEventSerializerDict import CalEventSerializerDict
from app.module.calendar.serializer.CalEventsSerializerDict import CalEventsSerializerDict
from app.module.calendar.serializer.CalendarPermissionsSerializerDict import CalendarPermissionsSerializerDict
from app.utils import errors as err
from app.utils.exceptions import RequestException
from tests.test_calendar.fake_sources import FakeSources
from tests.test_calendar.fake_storage import FakeStorage

_UTC = timezone.utc
_ICAL = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nMETHOD:REQUEST\r\nBEGIN:VEVENT\r\nUID:evt-1\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"


def _dt(year, month, day, hour=0):
    return datetime(year, month, day, hour, tzinfo=_UTC)


def _make_event(**kwargs):
    defaults = dict(
        uid="evt@example.com",
        title="Test",
        date_start=_dt(2026, 3, 1, 9),
        date_end=_dt(2026, 3, 1, 10),
        key="evt-key",
    )
    defaults.update(kwargs)
    return CalEvent(**defaults)


def _build_interface(module=None):
    inter = object.__new__(InterfaceApiCalendarEvent)
    inter.user = MagicMock()
    inter.user.uid = "user@example.com"
    inter.user.mail = "user@example.com"
    inter.module = module if module is not None else MagicMock()
    # Owner resolvers short-circuit to owner == acting user (no shared calendars today).
    inter.module.get_calendar.return_value.calendar.user_uid = inter.user.uid
    inter.module.get_event_calendar.return_value.user_uid = inter.user.uid
    inter._mail_outgoing = MagicMock()
    # A domain without resources: no user source is queried for them
    inter._user_source_module = MagicMock()
    inter._user_source_module.has_resource_source.return_value = False
    inter._user_module = MagicMock()
    inter._event_serializer = CalEventSerializerDict()
    inter._event_deserializer = CalEventDeserializerDict()
    inter._events_serializer = CalEventsSerializerDict()
    inter._permissions_serializer = CalendarPermissionsSerializerDict()
    inter.settings = CalendarContactSettingsObj()
    # The REQUEST built as the calendar module builds it, the event written read again by its key
    builder = ImipBuilder(FakeStorage(), _WrittenEvents(inter.module))
    inter.module.build_imip_requests.side_effect = builder.build_request
    # The other messages built as the calendar module builds them, read at the call so that a test can patch them
    inter.module.build_imip_cancel.side_effect = lambda *args: ImipBuilder.build_cancel(*args)
    inter.module.build_imip_removal_cancels.side_effect = lambda *args: ImipBuilder.build_removal_cancels(*args)
    inter.module.build_imip_reply.side_effect = lambda *args: ImipBuilder.build_reply(*args)
    inter.module.build_imip_decline.side_effect = lambda *args: ImipBuilder.build_decline(*args)
    inter.module.build_imip_counter.side_effect = lambda *args: ImipBuilder.build_proposal(*args)
    inter.module.build_imip_decline_counter.side_effect = lambda *args: ImipBuilder.build_proposal_decline(*args)
    # The answers kept and the declines read as the calendar module reads them
    inter.module.keep_answers.side_effect = AttendanceEngine.keep_answers
    inter.module.declined_by_removal.side_effect = AttendanceEngine.declined_by_removal
    return inter


class _WrittenEvents(FakeSources):
    """The events the module of a test creates and updates, read again by key as the calendar module does."""

    def __init__(self, module):
        super().__init__()
        self._module = module

    def require_event(self, user_uid, event_key):
        written = (self._module.create_event.return_value, self._module.update_event.return_value)
        self.events = [event for event in written if isinstance(event, CalEvent)]
        return super().require_event(user_uid, event_key)


# ========== create_event ==========

def test_create_event_success():
    event = _make_event()
    module = MagicMock()
    module.create_event.return_value = event
    inter = _build_interface(module)
    body = {
        "uid": "new@example.com",
        "title": "New event",
        "date_start": "2026-03-01T09:00:00.000Z",
        "date_end": "2026-03-01T10:00:00.000Z",
    }
    response, _ = inter.create_event("cal-key", body)
    assert response["error_code"] == "S000000"
    module.create_event.assert_called_once()


def test_create_event_returns_event_data():
    event = _make_event(title="Meeting")
    module = MagicMock()
    module.create_event.return_value = event
    inter = _build_interface(module)
    body = {
        "title": "Meeting",
        "date_start": "2026-03-01T09:00:00.000Z",
        "date_end": "2026-03-01T10:00:00.000Z",
    }
    response, _ = inter.create_event("cal-key", body)
    assert response["data"]["title"] == "Meeting"


def test_create_event_request_exception_returns_error():
    module = MagicMock()
    module.create_event.side_effect = RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
    inter = _build_interface(module)
    body = {"title": "T", "date_start": "2026-03-01T09:00:00.000Z", "date_end": "2026-03-01T10:00:00.000Z"}
    response, _ = inter.create_event("cal-key", body)
    assert response["error_code"] == err.ERROR_CALENDAR_NOT_FOUND.c


def test_create_event_parse_error_returns_json_parse_failed():
    module = MagicMock()
    inter = _build_interface(module)
    body = {"title": "T", "date_start": "not-a-date", "date_end": "2026-03-01T10:00:00.000Z"}
    response, _ = inter.create_event("cal-key", body)
    assert response["error_code"] == err.ERROR_CALENDAR_JSON_PARSE_FAILED.c


def test_create_event_unexpected_exception_propagates():
    module = MagicMock()
    module.create_event.side_effect = RuntimeError("unexpected")
    inter = _build_interface(module)
    body = {"title": "T", "date_start": "2026-03-01T09:00:00.000Z", "date_end": "2026-03-01T10:00:00.000Z"}
    with pytest.raises(RuntimeError):
        inter.create_event("cal-key", body)


# ========== get_event ==========

def test_get_event_success():
    event = _make_event()
    module = MagicMock()
    module.get_event.return_value = event
    inter = _build_interface(module)
    response, _ = inter.get_event("evt-key")
    assert response["error_code"] == "S000000"
    assert response["data"]["uid"] == "evt@example.com"


def test_get_event_not_found():
    module = MagicMock()
    module.get_event.side_effect = RequestException(error=err.ERROR_CALENDAR_EVENT_NOT_FOUND)
    inter = _build_interface(module)
    response, _ = inter.get_event("missing-key")
    assert response["error_code"] == err.ERROR_CALENDAR_EVENT_NOT_FOUND.c


# ========== patch_event ==========

def test_patch_event_applies_updates():
    existing = _make_event(title="Old title")
    updated = _make_event(title="Updated title")
    module = MagicMock()
    module.get_event.return_value = existing
    module.update_event.return_value = updated
    inter = _build_interface(module)
    response, _ = inter.patch_event("evt-key", {"title": "Updated title"})
    assert response["error_code"] == "S000000"
    assert response["data"]["title"] == "Updated title"


def test_patch_event_not_found_returns_error():
    module = MagicMock()
    module.get_event.side_effect = RequestException(error=err.ERROR_CALENDAR_EVENT_NOT_FOUND)
    inter = _build_interface(module)
    response, _ = inter.patch_event("missing-key", {"title": "X"})
    assert response["error_code"] == err.ERROR_CALENDAR_EVENT_NOT_FOUND.c


def test_patch_event_sends_imip_request_to_attendees():
    module = MagicMock()
    module.get_event.return_value = _make_event()
    # The acting user is the organizer: a content update notifies attendees (REQUEST).
    module.update_event.return_value = _make_event(
        title="Updated", organizer=CalOrganizer(email="user@example.com"), sequence=1
    )
    inter = _build_interface(module)
    message = _imip_message(recipients=("a@example.com", "b@example.com"))
    with patch.object(inter.module, "build_imip_requests", return_value=[message]):
        response, _ = inter.patch_event("evt-key", {"title": "Updated"})
    assert response["error_code"] == "S000000"
    assert inter._mail_outgoing.send_raw_message.call_count == 2


def _organized():
    return _make_event(
        organizer=CalOrganizer(email="user@example.com"), attendees=[CalAttendee(email="guest@example.com")], sequence=2
    )


def test_patch_event_without_new_revision_sends_nothing():
    """The organizer changing only its own reminders or TRANSP writes no new revision: nothing for the attendees."""
    module = MagicMock()
    module.get_event.return_value = _organized()
    module.update_event.return_value = replace(_organized(), show_as=ShowAs.FREE)
    inter = _build_interface(module)
    response, _ = inter.patch_event("evt-key", {"show_as": "free"})
    assert response["error_code"] == "S000000"
    inter._mail_outgoing.send_raw_message.assert_not_called()


def test_patch_event_cancels_the_attendees_taken_off():
    """An attendee the organizer takes off gets a CANCEL (RFC 6638 section 3.2.1.2)."""
    module = MagicMock()
    module.get_event.return_value = replace(
        _organized(), attendees=[CalAttendee(email="guest@example.com"), CalAttendee(email="gone@example.com")]
    )
    module.update_event.return_value = _organized()
    module.build_imip_requests.return_value = []
    inter = _build_interface(module)
    response, _ = inter.patch_event("evt-key", {"attendees": [{"email": "guest@example.com"}]})
    assert response["error_code"] == "S000000"
    ((_, message), _) = inter._mail_outgoing.send_raw_message.call_args
    assert (message["To"], message["Subject"].split(":")[0]) == ("gone@example.com", "Cancelled")


def test_patch_event_following_occurrences_cancel_nothing():
    """The following occurrences changed are a new series: an attendee it leaves out never received it, and the series
    cut before them tells it already."""
    module = MagicMock()
    module.get_event.return_value = replace(
        _organized(), attendees=[CalAttendee(email="guest@example.com"), CalAttendee(email="gone@example.com")]
    )
    module.update_event.return_value = replace(_organized(), uid="split@example.com", sequence=0)
    module.build_imip_requests.return_value = []
    inter = _build_interface(module)
    body = {
        "attendees": [{"email": "guest@example.com"}],
        "recurrence_id": "2026-03-08T09:00:00.000Z",
        "recurrence_range": "THISANDFUTURE",
    }
    response, _ = inter.patch_event("evt-key", body)
    assert response["error_code"] == "S000000"
    subjects = [call.args[1]["Subject"] for call in inter._mail_outgoing.send_raw_message.call_args_list]
    assert not [subject for subject in subjects if subject.startswith("Cancelled")]


def test_patch_event_new_series_sends_requests():
    """The following occurrences changed are a new series, a new object whose revision starts again at 0, and the
    series cut before them a new revision: both are sent."""
    module = MagicMock()
    module.get_event.side_effect = [_organized(), replace(_organized(), sequence=3)]
    module.update_event.return_value = replace(_organized(), uid="split@example.com", sequence=0)
    inter = _build_interface(module)
    body = {"title": "Changed", "recurrence_id": "2026-03-08T09:00:00.000Z", "recurrence_range": "THISANDFUTURE"}
    inter.patch_event("evt-key", body)
    sent = [call.args[1] for call in inter._mail_outgoing.send_raw_message.call_args_list]
    assert [message["To"] for message in sent] == ["guest@example.com", "guest@example.com"]


# ========== delete_event ==========

def test_delete_event_success():
    module = MagicMock()
    module.delete_event.return_value = None
    inter = _build_interface(module)
    response, _ = inter.delete_event("evt-key")
    assert response["error_code"] == "S000000"
    assert response["data"] is None
    module.delete_event.assert_called_once_with(CalendarUser(user=inter.user, owner=inter.user), "evt-key", resources=[])
    inter._mail_outgoing.send_raw_message.assert_not_called()


def test_delete_event_organizer_sends_cancel():
    module = MagicMock()
    module.delete_event.return_value = _make_event()
    inter = _build_interface(module)
    with patch(_BUILD_CANCEL, return_value=_imip_message(recipients=("a@example.com", "b@example.com"))):
        response, _ = inter.delete_event("evt-key")
    assert response["error_code"] == "S000000"
    assert inter._mail_outgoing.send_raw_message.call_count == 2


def test_delete_event_not_found_returns_error():
    module = MagicMock()
    module.delete_event.side_effect = RequestException(error=err.ERROR_CALENDAR_EVENT_NOT_FOUND)
    inter = _build_interface(module)
    response, _ = inter.delete_event("missing-key")
    assert response["error_code"] == err.ERROR_CALENDAR_EVENT_NOT_FOUND.c


def test_delete_event_unexpected_error_propagates():
    module = MagicMock()
    module.delete_event.side_effect = RuntimeError("boom")
    inter = _build_interface(module)
    with pytest.raises(RuntimeError):
        inter.delete_event("evt-key")


# ========== get_events ==========

def test_get_events_defaults_to_today_when_no_filters():
    event = _make_event()
    module = MagicMock()
    module.get_all_events.return_value = [event]
    inter = _build_interface(module)
    response, _ = inter.get_events("cal-key", {})
    assert response["error_code"] == "S000000"
    assert response["data"]["total_count"] == 1
    call_args = module.get_all_events.call_args
    start_arg = call_args[0][1]
    end_arg = call_args[0][2]
    assert start_arg is not None
    assert end_arg is not None


def test_get_events_passes_explicit_dates():
    event = _make_event()
    module = MagicMock()
    module.get_all_events.return_value = [event]
    inter = _build_interface(module)
    query = {"start_date_time": _dt(2026, 1, 1), "end_date_time": _dt(2026, 12, 31)}
    response, _ = inter.get_events("cal-key", query)
    assert response["error_code"] == "S000000"
    call_args = module.get_all_events.call_args
    assert call_args[0][1] == _dt(2026, 1, 1)
    assert call_args[0][2] == _dt(2026, 12, 31)


def test_get_events_error_returns_error():
    module = MagicMock()
    module.get_all_events.side_effect = RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
    inter = _build_interface(module)
    response, _ = inter.get_events("cal-key", {})
    assert response["error_code"] == err.ERROR_CALENDAR_NOT_FOUND.c


# ========== iMIP send on create_event ==========

_BUILD_CANCEL = "app.module.calendar.imip.ImipBuilder.ImipBuilder.build_cancel"
_BUILD_REPLY = "app.module.calendar.imip.ImipBuilder.ImipBuilder.build_reply"
_BODY = {"title": "T", "date_start": "2026-03-01T09:00:00.000Z", "date_end": "2026-03-01T10:00:00.000Z"}


def _imip_message(recipients=("guest@example.com",)):
    event = _make_event(title="Invite")
    return ImipMessage(
        method=ImipMethod.REQUEST, event=event, from_email="org@example.com",
        to_emails=list(recipients), ical_content=_ICAL,
    )


def test_create_event_sends_imip_when_present():
    module = MagicMock()
    module.create_event.return_value = _make_event()
    inter = _build_interface(module)
    with patch.object(inter.module, "build_imip_requests", return_value=[_imip_message()]):
        response, code = inter.create_event("cal-key", _BODY)
    assert response["error_code"] == "S000000"
    assert code == 201
    inter._mail_outgoing.send_raw_message.assert_called_once()
    account_id, message = inter._mail_outgoing.send_raw_message.call_args.args
    assert account_id == "0"
    assert message["To"] == "guest@example.com"
    assert message["Subject"] == "Invitation: Invite"


def test_create_event_sends_one_mail_per_attendee():
    module = MagicMock()
    module.create_event.return_value = _make_event()
    inter = _build_interface(module)
    message = _imip_message(recipients=("a@example.com", "b@example.com"))
    with patch.object(inter.module, "build_imip_requests", return_value=[message]):
        inter.create_event("cal-key", _BODY)
    assert inter._mail_outgoing.send_raw_message.call_count == 2
    sent_to = {call.args[1]["To"] for call in inter._mail_outgoing.send_raw_message.call_args_list}
    assert sent_to == {"a@example.com", "b@example.com"}


def test_create_event_without_attendees_does_not_send():
    module = MagicMock()
    module.create_event.return_value = _make_event()
    inter = _build_interface(module)
    with patch.object(inter.module, "build_imip_requests", return_value=[]):
        inter.create_event("cal-key", _BODY)
    inter._mail_outgoing.send_raw_message.assert_not_called()


@pytest.mark.parametrize("organizer, mails", [("user@example.com", 1), ("organizer@example.com", 0)])
def test_request_sent_by_organizer(organizer, mails):
    event = _make_event(organizer=CalOrganizer(email=organizer), attendees=[CalAttendee(email="guest@example.com")])
    module = MagicMock()
    module.create_event.return_value = event
    module.get_event.return_value = event
    module.update_event.return_value = replace(event, sequence=1)
    inter = _build_interface(module)
    inter.create_event("cal-key", _BODY)
    assert inter._mail_outgoing.send_raw_message.call_count == mails
    inter.patch_event("evt-key", {"title": "Updated"})
    assert inter._mail_outgoing.send_raw_message.call_count == 2 * mails


def test_set_attendance_status_sends_reply_to_organizer():
    module = MagicMock()
    module.set_attendance_status.return_value = _make_event()
    inter = _build_interface(module)
    with patch(_BUILD_REPLY, return_value=_imip_message(recipients=("organizer@example.com",))):
        response, _ = inter.set_attendance_status("evt-key", {"status": "accepted", "sequence": 0})
    assert response["error_code"] == "S000000"
    inter._mail_outgoing.send_raw_message.assert_called_once()


def test_create_event_one_failed_recipient_does_not_block_others():
    module = MagicMock()
    module.create_event.return_value = _make_event()
    inter = _build_interface(module)
    inter._mail_outgoing.send_raw_message.side_effect = [RuntimeError("smtp down"), None]
    message = _imip_message(recipients=("a@example.com", "b@example.com"))
    with patch.object(inter.module, "build_imip_requests", return_value=[message]):
        response, code = inter.create_event("cal-key", _BODY)
    assert response["error_code"] == "S000000"
    assert code == 201
    assert inter._mail_outgoing.send_raw_message.call_count == 2


def test_patch_event_answered_by_an_attendee_sends_reply():
    module = MagicMock()
    module.get_event.return_value = _make_event(attendees=[CalAttendee(email="user@example.com")])
    answered = CalAttendee(email="user@example.com", status=AttendeeStatus.ACCEPTED)
    organizer = CalOrganizer(email="bob@example.com")
    module.update_event.return_value = _make_event(organizer=organizer, attendees=[answered])
    inter = _build_interface(module)
    with patch(_BUILD_REPLY, return_value=_imip_message(recipients=("bob@example.com",))) as build_reply:
        response, _ = inter.patch_event("evt-key", {"title": "Test"})
    assert response["error_code"] == "S000000"
    build_reply.assert_called_once()
    inter._mail_outgoing.send_raw_message.assert_called_once()


def test_propose_new_time_sends_counter():
    proposing = CalAttendee(
        email="user@example.com", status=AttendeeStatus.TENTATIVE, proposed_date_start=_dt(2026, 3, 1, 11)
    )
    module = MagicMock()
    module.propose_new_time.return_value = _make_event(
        organizer=CalOrganizer(email="bob@example.com"), attendees=[proposing]
    )
    inter = _build_interface(module)

    response, _ = inter.propose_new_time("evt-key", {"date_start": _dt(2026, 3, 1, 11), "sequence": 0})

    assert response["error_code"] == "S000000"
    assert module.propose_new_time.call_args.kwargs["date_start"] == _dt(2026, 3, 1, 11)
    inter._mail_outgoing.send_raw_message.assert_called_once()


def test_propose_new_time_by_the_organizer():
    module = MagicMock()
    module.propose_new_time.side_effect = RequestException(error=err.ERROR_CALENDAR_PROPOSAL_BY_ORGANIZER)
    inter = _build_interface(module)
    response, _ = inter.propose_new_time("evt-key", {"date_start": _dt(2026, 3, 1, 11), "sequence": 0})
    assert response["error_code"] == "S000642"
    inter._mail_outgoing.send_raw_message.assert_not_called()


def test_decline_new_time_sends_declinecounter():
    module = MagicMock()
    module.answer_proposal.return_value = _make_event(
        organizer=CalOrganizer(email="user@example.com"), attendees=[CalAttendee(email="bob@example.com")]
    )
    inter = _build_interface(module)

    response, _ = inter.decline_new_time("evt-key", {"attendee": "bob@example.com"})

    assert response["error_code"] == "S000000"
    assert module.answer_proposal.call_args.kwargs["attendee_email"] == "bob@example.com"
    assert module.answer_proposal.call_args.kwargs["accept"] is False
    inter._mail_outgoing.send_raw_message.assert_called_once()


def test_accept_new_time_sends_request():
    """The event moved is a new revision: its REQUEST goes to the attendees."""
    module = MagicMock()
    module.answer_proposal.return_value = _make_event(
        organizer=CalOrganizer(email="user@example.com"), attendees=[CalAttendee(email="bob@example.com")], sequence=2
    )
    inter = _build_interface(module)
    message = _imip_message(recipients=("bob@example.com",))
    with patch.object(inter.module, "build_imip_requests", return_value=[message]):
        response, _ = inter.accept_new_time("evt-key", {"attendee": "bob@example.com"})

    assert response["error_code"] == "S000000"
    assert module.answer_proposal.call_args.kwargs["attendee_email"] == "bob@example.com"
    assert module.answer_proposal.call_args.kwargs["accept"] is True
    inter._mail_outgoing.send_raw_message.assert_called_once()


# ========== answers of the attendees ==========

def test_patch_event_keeps_the_answers_recorded_since():
    """The organizer sends back the attendees of a form read before Bob answered: his answer stays, the one of the
    user writing is the one sent."""
    stored = _make_event(
        organizer=CalOrganizer(email="user@example.com"),
        attendees=[
            CalAttendee(email="bob@example.com", status=AttendeeStatus.ACCEPTED),
            CalAttendee(email="user@example.com", status=AttendeeStatus.NEEDS_ACTION),
        ],
    )
    module = MagicMock()
    module.get_event.return_value = stored
    module.update_event.return_value = stored
    inter = _build_interface(module)
    inter.patch_event("evt-key", {"title": "New", "attendees": [
        {"email": "bob@example.com", "status": "needs-action"},
        {"email": "user@example.com", "status": "accepted"},
    ]})
    written = module.update_event.call_args.args[2]
    assert [attendee.status for attendee in written.attendees] == [AttendeeStatus.ACCEPTED, AttendeeStatus.ACCEPTED]


@pytest.mark.parametrize("answer, declined", [(AttendeeStatus.ACCEPTED, True), (AttendeeStatus.DECLINED, False)])
def test_delete_event_of_an_invitation_declines_it(answer, declined):
    """An invitation its attendee deletes is declined first, as DAV does (RFC 6638 section 3.2.2.4)."""
    invitation = _make_event(
        organizer=CalOrganizer(email="bob@example.com"),
        attendees=[CalAttendee(email="user@example.com", status=answer)],
    )
    module = MagicMock()
    module.get_event.return_value = invitation
    module.delete_event.return_value = None
    module.set_attendance_status.return_value = replace(
        invitation, attendees=[CalAttendee(email="user@example.com", status=AttendeeStatus.DECLINED)]
    )
    inter = _build_interface(module)
    response, _ = inter.delete_event("evt-key")
    assert response["error_code"] == "S000000"
    assert module.set_attendance_status.called == declined
    if declined:
        assert module.set_attendance_status.call_args.kwargs["status"] == AttendeeStatus.DECLINED
    # The REPLY declining it goes in both cases, as the DAV server sends it
    sent = [call.args[1]["To"] for call in inter._mail_outgoing.send_raw_message.call_args_list]
    assert sent == ["bob@example.com"]


def test_delete_event_hidden_from_the_user_is_unknown():
    """An event the share hides is unknown to the user deleting it: 404, as when reading it, not 403."""
    module = MagicMock()
    module.get_event.side_effect = RequestException(error=err.ERROR_CALENDAR_EVENT_NOT_FOUND)
    inter = _build_interface(module)
    response, _ = inter.delete_event("evt-key")
    assert "action" not in module.get_event.call_args.kwargs
    assert response["error_code"] == err.ERROR_CALENDAR_EVENT_NOT_FOUND.c
    module.delete_event.assert_not_called()


@pytest.mark.parametrize("error, deleted", [
    (err.ERROR_CALENDAR_ACCESS_DENIED, True),
    (err.ERROR_CALENDAR_ATTENDANCE_UPDATE_FAILED, False),
])
def test_delete_event_whose_decline_fails(error, deleted):
    """A delegate not allowed to answer deletes the invitation without answering; another failure deletes nothing."""
    invitation = _make_event(
        organizer=CalOrganizer(email="bob@example.com"),
        attendees=[CalAttendee(email="user@example.com", status=AttendeeStatus.ACCEPTED)],
    )
    module = MagicMock()
    module.get_event.return_value = invitation
    module.delete_event.return_value = None
    module.set_attendance_status.side_effect = RequestException(error=error)
    inter = _build_interface(module)
    response, _ = inter.delete_event("evt-key")
    assert (response["error_code"] == "S000000", module.delete_event.called) == (deleted, deleted)
    inter._mail_outgoing.send_raw_message.assert_not_called()


def test_delete_event_without_the_right_to_delete_declines_nothing():
    """A delegate who may answer but not delete: the deletion is refused, and no decline reaches the organizer."""
    invitation = _make_event(
        organizer=CalOrganizer(email="bob@example.com"),
        attendees=[CalAttendee(email="user@example.com", status=AttendeeStatus.ACCEPTED)],
    )
    module = MagicMock()
    module.get_event.return_value = invitation
    module.get_event_permissions.return_value.can_delete = False
    module.delete_event.side_effect = RequestException(error=err.ERROR_CALENDAR_ACCESS_DENIED)
    inter = _build_interface(module)
    response, _ = inter.delete_event("evt-key")
    assert response["error_code"] == err.ERROR_CALENDAR_ACCESS_DENIED.c
    module.set_attendance_status.assert_not_called()


# ========== Resources ==========

def _resource_interface(module):
    inter = _build_interface(module)
    inter._user_source_module.has_resource_source.return_value = True
    inter._user_source_module.find_resources_by_email.return_value = {
        "room1@example.com": UserSourceResource(uid="room1", email="room1@example.com", cn="Room 1", source_id="ldap",
                                                max_bookings=-1, default_acl="view-date-time"),
    }
    inter._user_module.is_user_profile_present.return_value = False
    calendar = MagicMock()
    calendar.require_key = "room-cal"
    module.ensure_resource_calendar.return_value = (calendar, True)
    return inter


_RESOURCE_BODY = {
    "title": "Meeting",
    "date_start": "2026-03-01T09:00:00.000Z",
    "date_end": "2026-03-01T10:00:00.000Z",
    "attendees": [{"email": "bob@example.com"}, {"email": "Room1@example.com"}],
}


def test_create_event_books_resources_and_does_not_mail_them():
    module = MagicMock()
    module.create_event.return_value = _make_event(
        organizer=CalOrganizer(email="user@example.com"),
        attendees=[CalAttendee(email="bob@example.com"), CalAttendee(email="Room1@example.com")],
    )
    inter = _resource_interface(module)
    response, _ = inter.create_event("cal-key", dict(_RESOURCE_BODY, force=True))

    assert response["error_code"] == "S000000"
    # First booking: the resource gets a profile and its calendar is listed in it
    inter._user_module.create_user_profile.assert_called_once()
    inter._user_module.add_folder_key.assert_called_once_with("room1", "CALENDAR", "room-cal", keep_existing=True)
    kwargs = module.create_event.call_args.kwargs
    assert kwargs["force"] is True
    assert [(r.uid, r.email, r.max_bookings) for r in kwargs["resources"]] == [("room1", "room1@example.com", -1)]
    sent = [call.args[1]["To"] for call in inter._mail_outgoing.send_raw_message.call_args_list]
    assert sent == ["bob@example.com"]


def test_create_event_refused_booking_returns_conflicts():
    module = MagicMock()
    module.create_event.side_effect = ResourceBookingException(err.ERROR_CALENDAR_RESOURCE_BUSY, [ResourceConflict(
        resource_email="room1@example.com", resource_name="Room 1",
        date_start=_dt(2026, 3, 1, 9), date_end=_dt(2026, 3, 1, 10), forceable=True,
    )])
    inter = _resource_interface(module)
    response, status = inter.create_event("cal-key", dict(_RESOURCE_BODY))

    assert status == 409
    assert response["error_code"] == err.ERROR_CALENDAR_RESOURCE_BUSY.c
    assert response["conflicts"] == [{
        "resource_email": "room1@example.com", "resource_name": "Room 1",
        "date_start": "2026-03-01T09:00:00+00:00", "date_end": "2026-03-01T10:00:00+00:00", "forceable": True,
    }]
    inter._mail_outgoing.send_raw_message.assert_not_called()


def test_domain_without_resources_queries_no_user_source():
    module = MagicMock()
    module.create_event.return_value = _make_event()
    inter = _build_interface(module)
    inter.create_event("cal-key", dict(_RESOURCE_BODY))
    inter._user_source_module.find_resources_by_email.assert_not_called()
    assert module.create_event.call_args.kwargs["resources"] == []


@pytest.mark.parametrize("status", ["accepted", "tentative", "declined"])
def test_answering_an_invitation_books_no_resource(status):
    """Only a local organizer books a resource: an answer looks up no resource and creates no account."""
    module = MagicMock()
    module.set_attendance_status.return_value = _make_event()
    inter = _resource_interface(module)
    response, _ = inter.set_attendance_status("evt-key", {"status": status, "sequence": 0})
    assert response["error_code"] == "S000000"
    inter._user_source_module.find_resources_by_email.assert_not_called()
    inter._user_module.create_user_profile.assert_not_called()
    assert "resources" not in module.set_attendance_status.call_args.kwargs


def test_accept_new_time_books_resources_and_does_not_mail_them():
    module = MagicMock()
    module.get_proposal_target.return_value = _make_event(
        organizer=CalOrganizer(email="user@example.com"),
        attendees=[CalAttendee(email="bob@example.com"), CalAttendee(email="Room1@example.com")],
    )
    module.answer_proposal.return_value = _make_event(
        organizer=CalOrganizer(email="user@example.com"),
        attendees=[CalAttendee(email="bob@example.com"), CalAttendee(email="Room1@example.com")], sequence=2,
    )
    inter = _resource_interface(module)

    response, _ = inter.accept_new_time("evt-key", {"attendee": "bob@example.com"})

    assert response["error_code"] == "S000000"
    resources = module.answer_proposal.call_args.kwargs["resources"]
    assert [(r.uid, r.email) for r in resources] == [("room1", "room1@example.com")]
    assert module.build_imip_requests.call_args.kwargs["exclude_emails"] == {"room1@example.com"}


def test_accept_new_time_refused_booking_returns_conflicts():
    module = MagicMock()
    module.get_proposal_target.return_value = _make_event(attendees=[CalAttendee(email="Room1@example.com")])
    module.answer_proposal.side_effect = ResourceBookingException(err.ERROR_CALENDAR_RESOURCE_MAX_BOOKINGS, [])
    inter = _resource_interface(module)
    response, status = inter.accept_new_time("evt-key", {"attendee": "bob@example.com"})
    assert (status, response["error_code"]) == (409, err.ERROR_CALENDAR_RESOURCE_MAX_BOOKINGS.c)
    assert response["conflicts"] == []
    inter._mail_outgoing.send_raw_message.assert_not_called()


def test_accept_new_time_of_an_occurrence_books_its_own_resources():
    """A room invited to the occurrence alone is looked up among the attendees of that occurrence."""
    module = MagicMock()
    module.get_proposal_target.return_value = _make_event(attendees=[CalAttendee(email="Room1@example.com")])
    module.answer_proposal.return_value = _make_event(organizer=CalOrganizer(email="user@example.com"), sequence=2)
    inter = _resource_interface(module)
    recurrence_id = _dt(2026, 3, 8, 9)

    inter.accept_new_time("evt-key", {"attendee": "bob@example.com", "recurrence_id": recurrence_id})

    assert module.get_proposal_target.call_args.kwargs["recurrence_id"] == recurrence_id
    assert [r.uid for r in module.answer_proposal.call_args.kwargs["resources"]] == ["room1"]


def _freebusy_interface(module):
    """The free/busy interface of a domain whose user sources have resources."""
    inter = object.__new__(InterfaceApiCalendarFreeBusy)
    inter.user = MagicMock()
    inter.user.uid = "user@example.com"
    inter.module = module
    inter._user_source_module = MagicMock()
    inter._user_source_module.has_resource_source.return_value = True
    inter._load_freebusy_prefs = MagicMock()
    inter._target_addresses = MagicMock(return_value=frozenset())
    return inter


def test_freebusy_of_a_resource_uses_its_bookings():
    module = MagicMock()
    module.get_freebusy.return_value = []
    inter = _freebusy_interface(module)
    inter._user_source_module.find_resources_by_uid.return_value = {
        "room1": UserSourceResource(uid="room1", email="room1@example.com", cn="Room 1", source_id="ldap", max_bookings=2)}

    inter._compute_freebusy(["room1", "bob"], _dt(2026, 3, 1, 0), _dt(2026, 3, 2, 0))

    by_uid = {call.args[0]: call.kwargs.get("resource") for call in module.get_freebusy.call_args_list}
    assert by_uid["room1"].max_bookings == 2
    assert by_uid["bob"] is None
    inter._load_freebusy_prefs.assert_called_once_with("bob")


def test_freebusy_finds_a_resource_by_its_address():
    """The event form asks for its attendees by address: a resource uid differing from it is still found."""
    module = MagicMock()
    module.get_freebusy.return_value = []
    inter = _freebusy_interface(module)
    inter._user_source_module.find_resources_by_uid.return_value = {}
    inter._user_source_module.find_resources_by_email.return_value = {
        "room1@example.com": UserSourceResource(uid="room1", email="room1@example.com", cn="Room 1",
                                                source_id="ldap", max_bookings=1)}

    periods = inter._compute_freebusy(["Room1@example.com", "bob@example.com"], _dt(2026, 3, 1, 0), _dt(2026, 3, 2, 0))

    inter._user_source_module.find_resources_by_email.assert_called_once_with(
        inter.user, ["Room1@example.com", "bob@example.com"])
    by_target = {call.args[0]: call.kwargs.get("resource") for call in module.get_freebusy.call_args_list}
    assert by_target["Room1@example.com"].uid == "room1"
    assert by_target["bob@example.com"] is None
    assert set(periods) == {"Room1@example.com", "bob@example.com"}
