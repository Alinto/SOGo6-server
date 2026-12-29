"""Unit tests for CalendarSources public-subscription helpers."""
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from app.module.calendar.acl.CalendarAclEngine import CalendarAclEngine
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalReminder import CalReminder
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.module.calendar.model.enums.ReminderMethod import ReminderMethod
from app.module.calendar.model.enums.ScheduleAgent import ScheduleAgent
from app.module.calendar.model.enums.ShowAs import ShowAs
from app.module.calendar.rrule.RecurrenceScopeEngine import EventAction, ScopeResult
from app.module.calendar.repository.RepositoryEvent import RepositoryEvent
from app.module.calendar.source.CalendarSources import CalendarSources
from app.utils import errors as err
from app.utils.exceptions import RequestException


def _build_sources():
    sources = object.__new__(CalendarSources)
    sources._owner_uid_by_email = {}
    sources._db = MagicMock()
    sources._repo_calendar = MagicMock()
    return sources


def _cal(include_in_freebusy=True):
    cal = CalCalendar(key="cal-key", user_uid="u", name="Cal", source_type=CalendarSourceType.LOCAL)
    cal.include_in_freebusy = include_in_freebusy
    return cal


def _event(hour, **kwargs):
    return CalEvent(uid=f"e{hour}", title="E", date_start=datetime(2026, 6, 1, hour, tzinfo=timezone.utc),
                    date_end=datetime(2026, 6, 1, hour + 1, tzinfo=timezone.utc), **kwargs)


def test_get_by_share_token_returns_source_when_found():
    sources = _build_sources()
    sources._repo_calendar.find_by_share_token.return_value = _cal()
    source = sources.get_by_share_token("tok")
    assert source is not None
    assert source.calendar.key == "cal-key"


def test_get_by_share_token_returns_none_when_absent():
    sources = _build_sources()
    sources._repo_calendar.find_by_share_token.return_value = None
    assert sources.get_by_share_token("tok") is None


# ========== get_all_owned ==========

def test_get_all_owned_does_not_read_shares():
    sources = _build_sources()
    sources._acl = CalendarAclEngine(share=MagicMock())
    sources._repo_calendar.find_all.return_value = [_cal()]
    assert [source.calendar.key for source in sources.get_all_owned("u")] == ["cal-key"]
    sources._repo_calendar.find_all.assert_called_once_with("u")
    sources._acl._share.get_keys_shared_with.assert_not_called()


# ========== get_all_masters_by_uid ==========

def _owned(key, master, source_type=CalendarSourceType.LOCAL):
    source = MagicMock()
    source.calendar = CalCalendar(key=key, user_uid="u", name=key, source_type=source_type)
    source.get_master_event_by_uid.side_effect = lambda uid: master if master.uid == uid else None
    return source


def test_get_all_masters_by_uid_of_the_other_local_calendars():
    """The series of a UID in the calendars a user owns, but the one excluded and the mirrors of a subscription, which
    may hold the events of the user (its own calendar subscribed to)."""
    sources = _build_sources()
    held = _event(9, key="b-k")
    sources.get_all_owned = MagicMock(return_value=[
        _owned("a", _event(9, key="a-k")),
        _owned("b", held),
        _owned("mirror", _event(9, key="mirror-k"), source_type=CalendarSourceType.ICS),
        _owned("c", _event(10, key="c-k")),
    ])
    assert sources.get_all_masters_by_uid("u", uid="e9", exclude_calendar_key="a") == [held]
    sources.get_all_owned.assert_called_once_with("u")


# ========== _apply_action - INSERT reminder handling ==========

def test_apply_action_insert_carries_attendee_reminders_on_split():
    """A split sub-series propagated to an attendee carries that attendee's own reminders."""
    sources = object.__new__(CalendarSources)
    sources._owner_uid_by_email = {}
    reminder = CalReminder(method=ReminderMethod.POPUP, minutes_before=15)
    origin = _event(9, reminders=[reminder])
    att_source = MagicMock()
    att_source.calendar.key = "att-cal"
    att_source.get_master_event_by_uid.return_value = origin
    new_sub = _event(14, uid_parent_split="orig-uid", reminders=[])
    sources._apply_action(att_source, new_sub, EventAction.INSERT)
    inserted = att_source.insert_event.call_args[0][0]
    assert inserted.reminders == [reminder]


def test_apply_action_insert_carries_attendee_show_as_on_split():
    """A split sub-series propagated to an attendee is shown as that attendee chose for the original series."""
    sources = object.__new__(CalendarSources)
    att_source = MagicMock()
    att_source.calendar.key = "att-cal"
    att_source.get_master_event_by_uid.return_value = _event(9, show_as=ShowAs.FREE)
    sources._apply_action(att_source, _event(14, uid_parent_split="orig-uid", show_as=ShowAs.BUSY), EventAction.INSERT)
    assert att_source.insert_event.call_args[0][0].show_as == ShowAs.FREE


def test_apply_action_insert_strips_reminders_for_plain_event():
    """A non-split insert never inherits the organizer's reminders."""
    sources = object.__new__(CalendarSources)
    sources._owner_uid_by_email = {}
    att_source = MagicMock()
    att_source.calendar.key = "att-cal"
    new_evt = _event(9, reminders=[CalReminder(method=ReminderMethod.POPUP, minutes_before=15)])
    sources._apply_action(att_source, new_evt, EventAction.INSERT)
    inserted = att_source.insert_event.call_args[0][0]
    assert inserted.reminders == []


def test_apply_action_insert_copy_without_object_name():
    """The name of the organizer's object does not name the attendee's copy, named when stored."""
    sources = object.__new__(CalendarSources)
    att_source = MagicMock()
    att_source.calendar.key = "att-cal"
    sources._apply_action(att_source, _event(9, object_name="Meeting.ics"), EventAction.INSERT)
    assert att_source.insert_event.call_args[0][0].object_name is None


# ========== propagate - replicate touched to attendees ==========

def _organized_event(attendees=("alice@x",), organizer="boss@x", **kwargs):
    return _event(9, organizer=CalOrganizer(email=organizer),
                  attendees=[CalAttendee(email=a) for a in attendees], **kwargs)


def test_propagate_update_applies_organizer_content_to_attendee_copy():
    sources = object.__new__(CalendarSources)
    sources._owner_uid_by_email = {}
    att_copy = _event(9)
    att_copy.title = "Old"
    att_source = MagicMock()
    att_source.get_master_event_by_uid.return_value = att_copy
    sources._resolve_attendee_source = MagicMock(return_value=att_source)
    updated = _organized_event()
    updated.title = "New"
    sources.propagate(ScopeResult(result=updated, touched=[(updated, EventAction.UPDATE)]), owner_uid="boss@x")
    att_source.update_event.assert_called_once_with(att_copy)
    assert att_copy.title == "New"  # propagatable field carried onto the attendee's copy


def test_propagate_update_keeps_show_as_of_attendee():
    """TRANSP belongs to each attendee (RFC 6638 section 3.2.2.1): the organizer does not propagate its own."""
    sources = object.__new__(CalendarSources)
    att_copy = _event(9, show_as=ShowAs.FREE)
    att_source = MagicMock()
    att_source.get_master_event_by_uid.return_value = att_copy
    sources._resolve_attendee_source = MagicMock(return_value=att_source)
    updated = _organized_event(show_as=ShowAs.BUSY)
    sources.propagate(ScopeResult(result=updated, touched=[(updated, EventAction.UPDATE)]), owner_uid="boss@x")
    assert att_copy.show_as == ShowAs.FREE


def test_propagate_delete_master_removes_attendee_copy():
    sources = object.__new__(CalendarSources)
    sources._owner_uid_by_email = {}
    att_source = MagicMock()
    sources._resolve_attendee_source = MagicMock(return_value=att_source)
    ev = _organized_event()
    sources.propagate(ScopeResult(result=ev, touched=[(ev, EventAction.DELETE)]), owner_uid="boss@x")
    att_source.delete_event.assert_called_once_with("e9")
    att_source.delete_occurrence.assert_not_called()


def test_propagate_delete_occurrence_removes_attendee_occurrence():
    sources = object.__new__(CalendarSources)
    sources._owner_uid_by_email = {}
    att_occ = _event(9)
    att_source = MagicMock()
    att_source.get_event_by_recurrence_id.return_value = att_occ
    sources._resolve_attendee_source = MagicMock(return_value=att_source)
    rid = datetime(2026, 6, 3, 9, tzinfo=timezone.utc)
    ev = _organized_event(recurrence_id=rid)
    sources.propagate(ScopeResult(result=ev, touched=[(ev, EventAction.DELETE)]), owner_uid="boss@x")
    att_source.get_event_by_recurrence_id.assert_called_once_with("e9", rid)
    att_source.delete_occurrence.assert_called_once_with(att_occ)
    att_source.delete_event.assert_not_called()


def test_propagate_skips_organizer_and_external_attendees():
    sources = object.__new__(CalendarSources)
    sources._owner_uid_by_email = {}
    local = MagicMock()
    sources._resolve_attendee_source = MagicMock(side_effect=lambda email: local if email == "alice@x" else None)
    ev = _organized_event(attendees=("boss@x", "alice@x", "bob@x"), organizer="boss@x")
    sources.propagate(ScopeResult(result=ev, touched=[(ev, EventAction.DELETE)]), owner_uid="boss@x")
    local.delete_event.assert_called_once_with("e9")
    # organizer skipped before resolution; only alice and bob are resolved (bob is external -> skipped)
    assert sources._resolve_attendee_source.call_count == 2


def test_propagate_skips_the_organizer_listed_in_another_case():
    sources = object.__new__(CalendarSources)
    sources._resolve_attendee_source = MagicMock(return_value=None)
    ev = _organized_event(attendees=("Boss@X", "alice@x"), organizer="boss@x")
    sources.propagate(ScopeResult(result=ev, touched=[(ev, EventAction.DELETE)]), owner_uid="boss@x")
    sources._resolve_attendee_source.assert_called_once_with("alice@x")


def test_propagate_no_attendees_is_noop():
    sources = object.__new__(CalendarSources)
    sources._owner_uid_by_email = {}
    sources._resolve_attendee_source = MagicMock()
    ev = _event(9, organizer=CalOrganizer(email="boss@x"), attendees=[])
    sources.propagate(ScopeResult(result=ev, touched=[(ev, EventAction.DELETE)]), owner_uid="boss@x")
    sources._resolve_attendee_source.assert_not_called()


# ========== _sync_attendee_list - add / remove attendee copies ==========

def test_sync_attendee_list_adds_copy_for_new_attendee():
    sources = object.__new__(CalendarSources)
    sources._owner_uid_by_email = {}
    new_src = MagicMock()
    new_src.calendar.key = "bob-cal"
    new_src.get_master_event_by_uid.return_value = None
    sources._resolve_attendee_source = MagicMock(return_value=new_src)
    original = _organized_event(attendees=("boss@x", "alice@x"), organizer="boss@x")
    updated = _organized_event(attendees=("boss@x", "alice@x", "bob@x"), organizer="boss@x")
    sources._sync_attendee_list(original=original, updated=updated, owner_uid="boss@x")
    sources._resolve_attendee_source.assert_called_once_with("bob@x")  # only the added one
    new_src.insert_event.assert_called_once()


def test_sync_attendee_list_copy_without_object_name():
    sources = object.__new__(CalendarSources)
    new_src = MagicMock()
    new_src.calendar.key = "bob-cal"
    new_src.get_master_event_by_uid.return_value = None
    sources._resolve_attendee_source = MagicMock(return_value=new_src)
    original = _organized_event(attendees=("boss@x",), organizer="boss@x")
    updated = _organized_event(attendees=("boss@x", "bob@x"), organizer="boss@x", object_name="Meeting.ics")
    sources._sync_attendee_list(original=original, updated=updated, owner_uid="boss@x")
    assert new_src.insert_event.call_args[0][0].object_name is None


def test_sync_attendee_list_removes_copy_for_dropped_attendee():
    sources = object.__new__(CalendarSources)
    sources._owner_uid_by_email = {}
    drop_src = MagicMock()
    sources._resolve_attendee_source = MagicMock(return_value=drop_src)
    original = _organized_event(attendees=("boss@x", "alice@x", "bob@x"), organizer="boss@x")
    updated = _organized_event(attendees=("boss@x", "alice@x"), organizer="boss@x")
    sources._sync_attendee_list(original=original, updated=updated, owner_uid="boss@x")
    sources._resolve_attendee_source.assert_called_once_with("bob@x")
    drop_src.delete_event.assert_called_once_with("e9")


def test_sync_attendee_list_compares_the_addresses_without_their_case():
    """An attendee whose address a client writes in another case keeps its copy, and the organizer gets none."""
    sources = object.__new__(CalendarSources)
    sources._resolve_attendee_source = MagicMock()
    original = _organized_event(attendees=("bob@x",), organizer="boss@x")
    updated = _organized_event(attendees=("Boss@X", "Bob@X"), organizer="boss@x")
    sources._sync_attendee_list(original=original, updated=updated, owner_uid="boss@x")
    sources._resolve_attendee_source.assert_not_called()


def test_sync_attendee_list_removed_from_a_detached_occurrence_keeps_the_series():
    """An attendee taken off one occurrence loses that occurrence only, its series stays in their calendar."""
    sources = object.__new__(CalendarSources)
    bob_occurrence = _event(9)
    drop_src = MagicMock()
    drop_src.get_event_by_recurrence_id.return_value = bob_occurrence
    sources._resolve_attendee_source = MagicMock(return_value=drop_src)
    rid = datetime(2026, 6, 8, 9, tzinfo=timezone.utc)
    original = _organized_event(attendees=("boss@x", "bob@x"), organizer="boss@x", recurrence_id=rid)
    updated = _organized_event(attendees=("boss@x",), organizer="boss@x", recurrence_id=rid)
    sources._sync_attendee_list(original=original, updated=updated, owner_uid="boss@x")
    drop_src.get_event_by_recurrence_id.assert_called_once_with("e9", rid)
    drop_src.delete_occurrence.assert_called_once_with(bob_occurrence)
    drop_src.delete_event.assert_not_called()


def test_sync_attendee_list_removed_from_an_occurrence_not_detached_excludes_it():
    """The occurrence detached by the organizer without an attendee is excluded from the series of their copy."""
    sources = object.__new__(CalendarSources)
    drop_src = MagicMock()
    drop_src.get_event_by_recurrence_id.return_value = None
    sources._resolve_attendee_source = MagicMock(return_value=drop_src)
    rid = datetime(2026, 6, 8, 9, tzinfo=timezone.utc)
    series = _organized_event(attendees=("boss@x", "bob@x"), organizer="boss@x")
    occurrence = _organized_event(attendees=("boss@x",), organizer="boss@x", recurrence_id=rid)
    sources._sync_attendee_list(original=series, updated=occurrence, owner_uid="boss@x")
    drop_src.add_exdate.assert_called_once_with("e9", rid)
    drop_src.delete_event.assert_not_called()


def test_occurrence_removed_stays_excluded_when_the_series_changes():
    """The series of the organizer holds the slot of its detached occurrence in its EXDATE: the copy keeps it."""
    sources = object.__new__(CalendarSources)
    rid = datetime(2026, 6, 8, 9, tzinfo=timezone.utc)
    bob_copy = _organized_event(attendees=("boss@x", "bob@x"), organizer="boss@x", recurrence_exceptions=[rid])
    att_source = MagicMock()
    att_source.get_master_event_by_uid.return_value = bob_copy
    sources._resolve_attendee_source = MagicMock(return_value=att_source)
    series = _organized_event(attendees=("boss@x", "bob@x"), organizer="boss@x", recurrence_exceptions=[rid])
    series.title = "Renamed"
    sources.propagate(ScopeResult(result=series, touched=[(series, EventAction.UPDATE)]), owner_uid="boss@x")
    assert bob_copy.title == "Renamed"
    assert bob_copy.recurrence_exceptions == [rid]


# ========== require_event ==========

def test_require_event_returns_source_and_event():
    sources = _build_sources()
    event = _event(9)
    src = MagicMock(calendar=_cal())
    src.get_event.side_effect = lambda key: event if key == "k" else None
    sources.get_all = MagicMock(return_value=[src])
    found_source, found_event = sources.require_event("u", "k")
    assert found_source is src
    assert found_event is event


def test_require_event_raises_when_absent():
    sources = _build_sources()
    src = MagicMock(calendar=_cal())
    src.get_event.return_value = None
    sources.get_all = MagicMock(return_value=[src])
    with pytest.raises(RequestException) as exc:
        sources.require_event("u", "missing")
    assert exc.value.error == err.ERROR_CALENDAR_EVENT_NOT_FOUND


def test_require_event_of_a_calendar_reached_through_anyone(monkeypatch):
    """get_all holds the named shares only: the event of a calendar reached through "anyone" is found by its key, its
    calendar reached as get_by_key reaches it."""
    sources = _build_sources()
    event = _event(9)
    reached = MagicMock(calendar=_cal())
    reached.get_event.side_effect = lambda key: event if key == "k" else None
    sources.get_all = MagicMock(return_value=[])
    sources.get_by_key = MagicMock(side_effect=lambda user_uid, key: reached if key == "cal-key" else None)
    monkeypatch.setattr(RepositoryEvent, "find_calendar_key", lambda self, key: "cal-key" if key == "k" else None)
    assert sources.require_event("u", "k") == (reached, event)
    sources.get_by_key.assert_called_once_with(user_uid="u", key="cal-key")


def test_require_event_of_a_calendar_anyone_does_not_reach(monkeypatch):
    sources = _build_sources()
    sources.get_all = MagicMock(return_value=[])
    sources.get_by_key = MagicMock(return_value=None)
    monkeypatch.setattr(RepositoryEvent, "find_calendar_key", lambda self, key: "cal-key")
    with pytest.raises(RequestException) as exc:
        sources.require_event("u", "k")
    assert exc.value.error == err.ERROR_CALENDAR_EVENT_NOT_FOUND


# ========== get_all_events / get_all_tasks ==========

def test_listing_options_given_to_the_source():
    sources = _build_sources()
    src = MagicMock(calendar=_cal())
    src.get_all_events.return_value = []
    src.get_all_tasks.return_value = []
    sources.get_by_key = MagicMock(return_value=src)
    sources.get_all_events("u", calendar_key="cal-k", expand=False, object_names=["e.ics"])
    sources.get_all_tasks("u", calendar_key="cal-k", expand=False, object_names=["e.ics"])
    src.get_all_events.assert_called_once_with(None, None, None, expand=False, object_names=["e.ics"])
    src.get_all_tasks.assert_called_once_with(None, None, None, expand=False, object_names=["e.ics"])


# ========== get_freebusy_events ==========

def test_get_freebusy_events_excludes_non_participating_calendars():
    sources = _build_sources()
    src_in = MagicMock(calendar=_cal(include_in_freebusy=True))
    src_in.get_all_events.return_value = [_event(9)]
    src_out = MagicMock(calendar=_cal(include_in_freebusy=False))
    src_out.get_all_events.return_value = [_event(11)]
    sources.get_all = MagicMock(return_value=[src_in, src_out])

    events = sources.get_freebusy_events("u")

    assert [e.uid for e in events] == ["e9"]
    src_out.get_all_events.assert_not_called()


def test_get_freebusy_events_merges_and_sorts_participating_calendars():
    sources = _build_sources()
    src_a = MagicMock(calendar=_cal())
    src_a.get_all_events.return_value = [_event(14)]
    src_b = MagicMock(calendar=_cal())
    src_b.get_all_events.return_value = [_event(8)]
    sources.get_all = MagicMock(return_value=[src_a, src_b])

    events = sources.get_freebusy_events("u")

    assert [e.uid for e in events] == ["e8", "e14"]


_BOB = frozenset({"bob@example.org"})


def _shared_cal(include_in_freebusy=True):
    cal = CalCalendar(key="team", user_uid="alice", name="Team", source_type=CalendarSourceType.LOCAL)
    cal.include_in_freebusy = include_in_freebusy
    return cal


def _invitation(hour, status, mail="bob@example.org"):
    return _event(
        hour, organizer=CalOrganizer(email="alice@example.org"), attendees=[CalAttendee(email=mail, status=status)]
    )


def test_get_freebusy_events_shared_calendar_keeps_participations():
    sources = _build_sources()
    shared = MagicMock(calendar=_shared_cal())
    shared.get_all_events.return_value = [
        _invitation(8, AttendeeStatus.ACCEPTED),
        _invitation(9, AttendeeStatus.TENTATIVE),
        _invitation(10, AttendeeStatus.NEEDS_ACTION),
        _invitation(11, AttendeeStatus.DECLINED),
        _invitation(12, AttendeeStatus.ACCEPTED, mail="carol@example.org"),
        _event(13, organizer=CalOrganizer(email="bob@example.org")),
        _event(14),
    ]
    sources.get_all = MagicMock(return_value=[shared])

    events = sources.get_freebusy_events("bob", addresses=_BOB)

    assert [e.uid for e in events] == ["e8", "e9", "e13"]


def test_get_freebusy_events_shared_calendar_without_addresses():
    sources = _build_sources()
    shared = MagicMock(calendar=_shared_cal())
    shared.get_all_events.return_value = [_invitation(8, AttendeeStatus.ACCEPTED)]
    sources.get_all = MagicMock(return_value=[shared])

    assert sources.get_freebusy_events("bob") == []


def test_get_freebusy_events_shared_flag_off():
    sources = _build_sources()
    shared = MagicMock(calendar=_shared_cal(include_in_freebusy=False))
    sources.get_all = MagicMock(return_value=[shared])

    assert sources.get_freebusy_events("bob", addresses=_BOB) == []
    shared.get_all_events.assert_not_called()


def test_get_freebusy_events_owned_keeps_declined():
    sources = _build_sources()
    owned = MagicMock(calendar=_cal())
    owned.get_all_events.return_value = [_invitation(8, AttendeeStatus.DECLINED), _event(9)]
    sources.get_all = MagicMock(return_value=[owned])

    events = sources.get_freebusy_events("u", addresses=_BOB)

    assert [e.uid for e in events] == ["e8", "e9"]


def test_get_freebusy_events_shared_occurrence_declined():
    sources = _build_sources()
    shared = MagicMock(calendar=_shared_cal())
    shared.get_all_events.return_value = [
        _invitation(8, AttendeeStatus.ACCEPTED),
        _invitation(9, AttendeeStatus.DECLINED),
        _invitation(10, AttendeeStatus.ACCEPTED),
    ]
    sources.get_all = MagicMock(return_value=[shared])

    events = sources.get_freebusy_events("bob", addresses=_BOB)

    assert [e.uid for e in events] == ["e8", "e10"]


def test_get_freebusy_events_attendee_case():
    sources = _build_sources()
    shared = MagicMock(calendar=_shared_cal())
    shared.get_all_events.return_value = [_invitation(8, AttendeeStatus.ACCEPTED, mail="BOB@EXAMPLE.ORG")]
    sources.get_all = MagicMock(return_value=[shared])

    events = sources.get_freebusy_events("bob", addresses=_BOB)

    assert [e.uid for e in events] == ["e8"]


def test_get_freebusy_events_of_one_calendar():
    sources = _build_sources()
    src = MagicMock(calendar=_cal(include_in_freebusy=False))
    src.get_all_events.return_value = [_event(9)]
    sources.get_by_key = MagicMock(return_value=src)

    events = sources.get_freebusy_events("u", calendar_key="cal-k")

    assert [e.uid for e in events] == ["e9"]
    sources.get_by_key.assert_called_once_with("u", "cal-k")


def test_get_freebusy_events_of_an_unknown_calendar():
    sources = _build_sources()
    sources.get_by_key = MagicMock(return_value=None)

    with pytest.raises(RequestException) as ex:
        sources.get_freebusy_events("u", calendar_key="cal-k")

    assert ex.value.error is err.ERROR_CALENDAR_NOT_FOUND


# ========== propagate - SCHEDULE-AGENT, never delivered (RFC 6638 section 7.1) ==========


def _scheduled_by_clients():
    event = _organized_event()
    event.organizer.schedule_agent = ScheduleAgent.CLIENT
    event.attendees[0].schedule_agent = ScheduleAgent.NONE
    return event


def test_apply_action_insert_without_schedule_agent():
    sources = object.__new__(CalendarSources)
    att_source = MagicMock()
    att_source.calendar.key = "att-cal"
    event = _scheduled_by_clients()
    sources._apply_action(att_source, event, EventAction.INSERT)
    inserted = att_source.insert_event.call_args[0][0]
    assert (inserted.organizer.schedule_agent, inserted.attendees[0].schedule_agent) == (ScheduleAgent.SERVER,) * 2
    assert event.organizer.schedule_agent == ScheduleAgent.CLIENT


def test_propagate_update_keeps_schedule_agent():
    sources = object.__new__(CalendarSources)
    att_copy = _organized_event()
    att_copy.organizer.schedule_agent = ScheduleAgent.NONE
    att_source = MagicMock()
    att_source.get_master_event_by_uid.return_value = att_copy
    sources._resolve_attendee_source = MagicMock(return_value=att_source)
    updated = _scheduled_by_clients()
    # Scheduled by the server, the attendee gets the update
    updated.attendees[0].schedule_agent = ScheduleAgent.SERVER
    sources.propagate(ScopeResult(result=updated, touched=[(updated, EventAction.UPDATE)]), owner_uid="boss@x")
    assert (att_copy.organizer.schedule_agent, att_copy.attendees[0].schedule_agent) == (
        ScheduleAgent.NONE,
        ScheduleAgent.SERVER,
    )


def test_sync_attendee_list_added_without_schedule_agent():
    sources = object.__new__(CalendarSources)
    att_source = MagicMock()
    att_source.calendar.key = "att-cal"
    att_source.get_master_event_by_uid.return_value = None
    sources._resolve_attendee_source = MagicMock(return_value=att_source)
    updated = _scheduled_by_clients()
    # Scheduled by the server, the attendee gets a copy
    updated.attendees[0].schedule_agent = ScheduleAgent.SERVER
    sources._sync_attendee_list(original=_organized_event(attendees=()), updated=updated, owner_uid="boss@x")
    inserted = att_source.insert_event.call_args[0][0]
    assert (inserted.organizer.schedule_agent, inserted.attendees[0].schedule_agent) == (ScheduleAgent.SERVER,) * 2


@pytest.mark.parametrize("agent", [ScheduleAgent.CLIENT, ScheduleAgent.NONE])
def test_propagate_skips_attendee_not_scheduled_by_server(agent, monkeypatch):
    """An attendee whose client schedules (Outlook by CalDav Synchronizer) gets the invitation from that client: a copy
    written by the server would be a second one (RFC 6638 sections 3.2.1.1 and 7.1)."""
    monkeypatch.setattr("app.module.calendar.source.CalendarSources.SCHEDULE_AGENT_DO_NOT_CREATE_EVENT", True)
    sources = object.__new__(CalendarSources)
    sources._resolve_attendee_source = MagicMock(return_value=MagicMock())
    event = _organized_event()
    event.attendees[0].schedule_agent = agent
    for action in (EventAction.INSERT, EventAction.UPDATE, EventAction.DELETE):
        sources.propagate(ScopeResult(result=event, touched=[(event, action)]), owner_uid="boss@x")
    sources._resolve_attendee_source.assert_not_called()


@pytest.mark.parametrize("agent", [ScheduleAgent.CLIENT, ScheduleAgent.NONE])
def test_sync_attendee_list_skips_attendee_not_scheduled_by_server(agent, monkeypatch):
    monkeypatch.setattr("app.module.calendar.source.CalendarSources.SCHEDULE_AGENT_DO_NOT_CREATE_EVENT", True)
    sources = object.__new__(CalendarSources)
    sources._resolve_attendee_source = MagicMock(return_value=MagicMock())
    original = _organized_event(attendees=("boss@x", "alice@x"), organizer="boss@x")
    updated = _organized_event(attendees=("boss@x", "bob@x"), organizer="boss@x")
    original.attendees[1].schedule_agent = agent
    updated.attendees[1].schedule_agent = agent
    sources._sync_attendee_list(original=original, updated=updated, owner_uid="boss@x")
    sources._resolve_attendee_source.assert_not_called()


def test_sync_attendee_list_cancels_attendee_scheduled_by_its_client_now(monkeypatch):
    """An attendee the server scheduled, now scheduled by its client: the server cancels its copy (RFC 6638 section
    3.2.1.2)."""
    monkeypatch.setattr("app.module.calendar.source.CalendarSources.SCHEDULE_AGENT_DO_NOT_CREATE_EVENT", True)
    sources = object.__new__(CalendarSources)
    att_source = MagicMock()
    sources._resolve_attendee_source = MagicMock(return_value=att_source)
    original = _organized_event(attendees=("boss@x", "bob@x"), organizer="boss@x")
    updated = _organized_event(attendees=("boss@x", "bob@x"), organizer="boss@x")
    updated.attendees[1].schedule_agent = ScheduleAgent.CLIENT
    sources._sync_attendee_list(original=original, updated=updated, owner_uid="boss@x")
    att_source.delete_event.assert_called_once_with("e9")


def test_sync_attendee_list_requests_attendee_scheduled_by_the_server_now(monkeypatch):
    monkeypatch.setattr("app.module.calendar.source.CalendarSources.SCHEDULE_AGENT_DO_NOT_CREATE_EVENT", True)
    sources = object.__new__(CalendarSources)
    att_source = MagicMock()
    att_source.calendar.key = "bob-cal"
    att_source.get_master_event_by_uid.return_value = None
    sources._resolve_attendee_source = MagicMock(return_value=att_source)
    original = _organized_event(attendees=("boss@x", "bob@x"), organizer="boss@x")
    original.attendees[1].schedule_agent = ScheduleAgent.CLIENT
    updated = _organized_event(attendees=("boss@x", "bob@x"), organizer="boss@x")
    sources._sync_attendee_list(original=original, updated=updated, owner_uid="boss@x")
    att_source.insert_event.assert_called_once()


def test_sync_attendee_list_keeps_a_copy_already_there():
    """The attendee already holds the event, imported from the invitation its organizer's client sent."""
    sources = object.__new__(CalendarSources)
    att_source = MagicMock()
    att_source.get_master_event_by_uid.return_value = _event(9)
    sources._resolve_attendee_source = MagicMock(return_value=att_source)
    original = _organized_event(attendees=("boss@x", "bob@x"), organizer="boss@x")
    original.attendees[1].schedule_agent = ScheduleAgent.CLIENT
    updated = _organized_event(attendees=("boss@x", "bob@x"), organizer="boss@x")
    sources._sync_attendee_list(original=original, updated=updated, owner_uid="boss@x")
    att_source.insert_event.assert_not_called()


@pytest.mark.parametrize("agent", [ScheduleAgent.CLIENT, ScheduleAgent.NONE])
def test_propagate_copies_attendee_scheduled_by_its_client(agent):
    """Its client sends the invitation (Outlook by CalDav Synchronizer), the server still writes the copy of the local
    attendee, as SOGo 5 does: the event shows in its calendar."""
    sources = object.__new__(CalendarSources)
    att_source = MagicMock()
    att_source.calendar.key = "att-cal"
    att_source.get_master_event_by_uid.return_value = None
    sources._resolve_attendee_source = MagicMock(return_value=att_source)
    event = _organized_event()
    event.attendees[0].schedule_agent = agent
    sources.propagate(ScopeResult(result=event, touched=[(event, EventAction.INSERT)]), owner_uid="boss@x")
    inserted = att_source.insert_event.call_args[0][0]
    assert (inserted.calendar_key, inserted.attendees[0].schedule_agent) == ("att-cal", ScheduleAgent.SERVER)


def test_sync_attendee_list_copies_attendee_scheduled_by_its_client():
    sources = object.__new__(CalendarSources)
    att_source = MagicMock()
    att_source.calendar.key = "bob-cal"
    att_source.get_master_event_by_uid.return_value = None
    sources._resolve_attendee_source = MagicMock(return_value=att_source)
    updated = _organized_event(attendees=("boss@x", "bob@x"), organizer="boss@x")
    updated.attendees[1].schedule_agent = ScheduleAgent.CLIENT
    sources._sync_attendee_list(
        original=_organized_event(attendees=("boss@x",), organizer="boss@x"), updated=updated, owner_uid="boss@x"
    )
    sources._resolve_attendee_source.assert_called_once_with("bob@x")
    att_source.insert_event.assert_called_once()


def test_propagate_keeps_the_event_the_attendee_holds():
    """The attendee opened the invitation the client of the organizer mailed before that client stored the event."""
    sources = object.__new__(CalendarSources)
    att_source = MagicMock()
    att_source.get_master_event_by_uid.return_value = _event(9)
    sources._resolve_attendee_source = MagicMock(return_value=att_source)
    event = _organized_event()
    event.attendees[0].schedule_agent = ScheduleAgent.CLIENT
    sources.propagate(ScopeResult(result=event, touched=[(event, EventAction.INSERT)]), owner_uid="boss@x")
    att_source.insert_event.assert_not_called()


# ========== reaches_copies ==========

def _owner():
    user = MagicMock()
    user.uid = "boss@x"
    user.mail = "boss@x"
    return CalendarUser(user=user, owner=user)


def _held_elsewhere(*masters):
    sources = _build_sources()
    sources.get_all_masters_by_uid = MagicMock(return_value=list(masters))
    return sources


def test_reaches_copies_not_while_its_client_moves_the_meeting():
    """Thunderbird moves a meeting by writing it in its new calendar before deleting it from the old one, which holds
    its series organized by the owner: a move between calendars schedules nothing (RFC 6638 section 3.2.3)."""
    sources = _held_elsewhere(_organized_event(key="old-k"))
    assert sources.reaches_copies(_owner(), _organized_event(calendar_key="new-cal")) is False
    sources.get_all_masters_by_uid.assert_called_once_with("boss@x", uid="e9", exclude_calendar_key="new-cal")


@pytest.mark.parametrize(
    "held",
    [
        # The invitation of someone else given the same UID
        _organized_event(organizer="other@x"),
        # An import keeps the UID of the events, makes the user their organizer and drops their attendees
        _organized_event(attendees=()),
    ],
)
def test_reaches_copies_of_an_event_held_elsewhere_moved_by_no_one(held):
    assert _held_elsewhere(held).reaches_copies(_owner(), _organized_event(calendar_key="new-cal")) is True


def test_reaches_copies_without_attendees_reads_no_calendar():
    sources = _held_elsewhere(_organized_event())
    assert sources.reaches_copies(_owner(), _organized_event(attendees=(), calendar_key="new-cal")) is True
    sources.get_all_masters_by_uid.assert_not_called()


def test_reaches_copies_of_a_newer_revision_than_the_meeting_held():
    """The copies follow the newest revision of the meeting the owner holds in two calendars: Thunderbird moves a
    meeting changed in the same edit, its SEQUENCE kept, then the server raises it on the new object (see
    InterfaceDavCalendarThunderbird)."""
    sources = _held_elsewhere(_organized_event(key="old-k", sequence=2))
    assert sources.reaches_copies(_owner(), _organized_event(calendar_key="new-cal", sequence=3)) is True


def test_reaches_copies_never_for_an_occurrence_of_a_meeting_held():
    """An occurrence goes with its series: one whose SEQUENCE is above the one of the series held would otherwise be
    copied again to the attendees holding it."""
    held = _organized_event(key="old-k")
    slot = datetime(2026, 6, 8, 9, tzinfo=timezone.utc)
    occurrence = _organized_event(calendar_key="new-cal", sequence=1, recurrence_id=slot)
    assert _held_elsewhere(held).reaches_copies(_owner(), occurrence) is False


# ========== propagate - the owner of the calendar ==========

def _calendar_of(user_uid):
    source = MagicMock()
    source.calendar.user_uid = user_uid
    source.get_master_event_by_uid.return_value = None
    return source


def test_propagate_writes_no_copy_for_the_owner_of_the_calendar():
    """The owner organizes under an alias, its client listing its main address among the attendees: the calendar of
    this address is its own, the meeting gets no copy there."""
    sources = object.__new__(CalendarSources)
    own, other = _calendar_of("boss@x"), _calendar_of("alice@x")
    sources._resolve_attendee_source = MagicMock(side_effect=lambda email: own if email == "main@x" else other)
    ev = _organized_event(attendees=("main@x", "alice@x"), organizer="alias@x")
    sources.propagate(ScopeResult(result=ev, touched=[(ev, EventAction.INSERT)]), owner_uid="boss@x")
    own.insert_event.assert_not_called()
    other.insert_event.assert_called_once()


def test_sync_attendee_list_leaves_the_calendars_of_the_owner():
    """An address of the owner added to the attendees or taken off them neither writes nor deletes anything in its
    calendars, which hold its own meeting."""
    sources = object.__new__(CalendarSources)
    own = _calendar_of("boss@x")
    sources._resolve_attendee_source = MagicMock(return_value=own)
    original = _organized_event(attendees=("main@x",), organizer="alias@x")
    updated = _organized_event(attendees=("other@x",), organizer="alias@x")
    sources._sync_attendee_list(original=original, updated=updated, owner_uid="boss@x")
    own.insert_event.assert_not_called()
    own.delete_event.assert_not_called()


# ========== calendars shared with the user are not theirs ==========

def _build_sources_with_shared():
    """Bob owns "mine" (empty); Alice shares "shared" with him, holding an event at 9."""
    sources = _build_sources()
    mine = CalCalendar(key="mine", user_uid="bob@x", name="Mine", source_type=CalendarSourceType.LOCAL)
    shared = CalCalendar(key="shared", user_uid="alice@x", name="Alice", source_type=CalendarSourceType.LOCAL)
    by_key = {"mine": MagicMock(calendar=mine), "shared": MagicMock(calendar=shared)}
    by_key["mine"].get_all_events.return_value = []
    by_key["mine"].get_master_event_by_uid.return_value = None
    by_key["shared"].get_all_events.return_value = [_event(9)]
    by_key["shared"].get_master_event_by_uid.return_value = _event(9)
    sources._repo_calendar.find_all.return_value = [mine]
    sources._repo_calendar.find_by_key_only.return_value = shared
    sources._repo_calendar.get_default_calendar_for_user.return_value = None
    sources._acl = MagicMock()
    sources._acl.get_keys_shared_with.return_value = ["shared"]
    sources.get = lambda calendar: by_key[calendar.key]
    return sources, by_key


def test_get_all_owned_leaves_out_shared_calendars():
    sources, by_key = _build_sources_with_shared()
    assert sources.get_all("bob@x") == [by_key["mine"], by_key["shared"]]
    assert sources.get_all_owned("bob@x") == [by_key["mine"]]


def test_freebusy_ignores_calendars_shared_with_the_user():
    sources, _ = _build_sources_with_shared()
    assert sources.get_freebusy_events("bob@x") == []


def test_find_by_uid_ignores_calendars_shared_with_the_user():
    """The invitation Alice already holds is not Bob's copy."""
    sources, _ = _build_sources_with_shared()
    assert sources.find_by_uid("bob@x", "e9") is None


def test_attendee_without_own_calendar_never_resolves_to_a_shared_one():
    sources, _ = _build_sources_with_shared()
    sources._repo_calendar.find_all.return_value = []
    assert sources._resolve_attendee_source("bob@x") is None


# ========== copy of an attendee out of its default calendar ==========

def _moved_copy():
    """Alice holds her copy in a calendar that is no longer her default one: (sources, default, holder, copy)."""
    sources = _build_sources()
    default = MagicMock(calendar=CalCalendar(key="new", user_uid="alice@x", name="New",
                                             source_type=CalendarSourceType.LOCAL))
    default.get_master_event_by_uid.return_value = None
    holder = MagicMock(calendar=CalCalendar(key="old", user_uid="alice@x", name="Old",
                                            source_type=CalendarSourceType.LOCAL))
    copy = _event(9)
    holder.get_master_event_by_uid.return_value = copy
    sources._resolve_attendee_source = MagicMock(return_value=default)
    sources.get_all_owned = MagicMock(return_value=[default, holder])
    return sources, default, holder, copy


def test_propagate_update_reaches_the_copy_out_of_the_default_calendar():
    sources, default, holder, copy = _moved_copy()
    updated = _organized_event()
    sources.propagate(ScopeResult(result=updated, touched=[(updated, EventAction.UPDATE)]), owner_uid="boss@x")
    holder.update_event.assert_called_once_with(copy)
    default.update_event.assert_not_called()


def test_propagate_delete_reaches_the_copy_out_of_the_default_calendar():
    sources, default, holder, _ = _moved_copy()
    deleted = _organized_event()
    sources.propagate(ScopeResult(result=deleted, touched=[(deleted, EventAction.DELETE)]), owner_uid="boss@x")
    holder.delete_event.assert_called_once_with("e9")
    default.delete_event.assert_not_called()


def test_sync_attendee_list_removes_the_copy_out_of_the_default_calendar():
    sources, default, holder, _ = _moved_copy()
    original = _organized_event(attendees=("boss@x", "alice@x"), organizer="boss@x")
    updated = _organized_event(attendees=("boss@x",), organizer="boss@x")
    sources._sync_attendee_list(original=original, updated=updated, owner_uid="boss@x")
    holder.delete_event.assert_called_once_with("e9")
    default.delete_event.assert_not_called()


# ========== a failing copy does not stop the others ==========

def _two_attendees(failing):
    """Alice's calendar fails on ``failing``, Bob's records: (sources, alice, bob)."""
    sources = object.__new__(CalendarSources)
    alice, bob = MagicMock(), MagicMock()
    getattr(alice, failing).side_effect = RuntimeError("database down")
    bob.get_master_event_by_uid.return_value = None
    sources._resolve_attendee_source = MagicMock(side_effect=lambda email: alice if email == "alice@x" else bob)
    return sources, alice, bob


def test_propagate_goes_on_after_a_failing_copy():
    sources, _, bob = _two_attendees("update_event")
    updated = _organized_event(attendees=("alice@x", "bob@x"))
    bob.get_master_event_by_uid.return_value = _event(9)
    sources.propagate(ScopeResult(result=updated, touched=[(updated, EventAction.UPDATE)]), owner_uid="boss@x")
    bob.update_event.assert_called_once()


def test_propagate_goes_on_after_a_failing_realignment():
    sources, _, bob = _two_attendees("realign_detached_occurrences")
    moved = _organized_event(attendees=("alice@x", "bob@x"))
    bob.get_master_event_by_uid.return_value = _event(9)
    scope = ScopeResult(result=moved, touched=[], realign_from=datetime(2026, 6, 1, 9, tzinfo=timezone.utc),
                        realign_to=datetime(2026, 6, 1, 10, tzinfo=timezone.utc))
    sources.propagate(scope, owner_uid="boss@x")
    bob.realign_detached_occurrences.assert_called_once()


def test_sync_attendee_list_goes_on_after_a_failing_copy():
    sources, alice, bob = _two_attendees("insert_event")
    alice.get_master_event_by_uid.return_value = None
    original = _organized_event(attendees=("boss@x",), organizer="boss@x")
    updated = _organized_event(attendees=("boss@x", "alice@x", "bob@x"), organizer="boss@x")
    sources._sync_attendee_list(original=original, updated=updated, owner_uid="boss@x")
    bob.insert_event.assert_called_once()


def test_sync_attendee_list_goes_on_after_a_failing_removal():
    sources, _, bob = _two_attendees("delete_event")
    bob.get_master_event_by_uid.return_value = _event(9)
    original = _organized_event(attendees=("boss@x", "alice@x", "bob@x"), organizer="boss@x")
    updated = _organized_event(attendees=("boss@x",), organizer="boss@x")
    sources._sync_attendee_list(original=original, updated=updated, owner_uid="boss@x")
    bob.delete_event.assert_called_once_with("e9")


def test_propagate_occurrence_lands_next_to_the_series():
    """An occurrence the organizer detaches goes to the calendar holding the series of the attendee."""
    sources, default, holder, _ = _moved_copy()
    occurrence = _organized_event(recurrence_id=datetime(2026, 6, 1, 9, tzinfo=timezone.utc))
    sources.propagate(ScopeResult(result=occurrence, touched=[(occurrence, EventAction.INSERT)]), owner_uid="boss@x")
    holder.insert_event.assert_called_once()
    default.insert_event.assert_not_called()


def test_propagate_split_series_lands_next_to_the_original():
    """The following occurrences cut from a series go where the attendee holds the series, with its reminders."""
    sources, default, holder, copy = _moved_copy()
    copy.reminders = [CalReminder(method=ReminderMethod.POPUP, minutes_before=10)]
    following = _event(10, organizer=CalOrganizer(email="boss@x"), attendees=[CalAttendee(email="alice@x")],
                       uid_parent_split="e9")
    sources.propagate(ScopeResult(result=following, touched=[(following, EventAction.INSERT)]), owner_uid="boss@x")
    inserted = holder.insert_event.call_args[0][0]
    assert (inserted.calendar_key, inserted.reminders) == ("old", copy.reminders)
    default.insert_event.assert_not_called()


def test_propagate_realigns_the_copy_out_of_the_default_calendar():
    sources, default, holder, _ = _moved_copy()
    moved = _organized_event()
    scope = ScopeResult(result=moved, touched=[], realign_from=datetime(2026, 6, 1, 9, tzinfo=timezone.utc),
                        realign_to=datetime(2026, 6, 1, 10, tzinfo=timezone.utc))
    sources.propagate(scope, owner_uid="boss@x")
    holder.realign_detached_occurrences.assert_called_once()
    default.realign_detached_occurrences.assert_not_called()


def test_propagate_moves_only_the_slots_of_the_copies():
    """The writer of a series moved gives the times of its occurrences: the copies move their slots alone."""
    sources, _, holder, _ = _moved_copy()
    scope = ScopeResult(result=_organized_event(), touched=[],
                        realign_from=datetime(2026, 6, 1, 9, tzinfo=timezone.utc),
                        realign_to=datetime(2026, 6, 1, 10, tzinfo=timezone.utc), keep_occurrence_times=True)
    sources.propagate(scope, owner_uid="boss@x")
    holder.move_detached_slots.assert_called_once()
    holder.realign_detached_occurrences.assert_not_called()


# ========== _resolve_attendee_source - resource calendars ==========

def _owned_source(owner, is_resource=False):
    source = MagicMock()
    source.calendar = CalCalendar(key=f"{owner}-cal", user_uid=owner, name=owner,
                                  source_type=CalendarSourceType.LOCAL, is_resource=is_resource)
    # No copy of the event yet: propagate inserts it
    source.get_master_event_by_uid.return_value = None
    return source


def _sources_with_default(by_uid):
    sources = _build_sources()
    sources.get_default = MagicMock(side_effect=by_uid.get)
    sources.get_all_owned = MagicMock(return_value=[])
    return sources


def test_resource_not_booked_gets_no_copy():
    """A resource whose uid is its address, not booked by the request (the user cannot see it), is
    treated as an external attendee: its calendar holds the bookings, never written without the checks."""
    sources = _sources_with_default({"room@x": _owned_source("room@x", is_resource=True)})
    assert sources._resolve_attendee_source("Room@x") is None


def test_resource_booked_by_the_request_gets_its_copy():
    room = _owned_source("room1", is_resource=True)
    sources = _sources_with_default({"room1": room})
    sources.register_attendee_owners({"room@x": "room1"})
    assert sources._resolve_attendee_source("ROOM@x") is room


def test_administrator_reaches_any_resource_calendar():
    room = _owned_source("room@x", is_resource=True)
    sources = _sources_with_default({"room@x": room})
    assert sources._resolve_attendee_source("room@x", any_resource=True) is room


def test_local_user_calendar_is_returned_unregistered():
    alice = _owned_source("alice@x")
    sources = _sources_with_default({"alice@x": alice})
    assert sources._resolve_attendee_source("alice@x") is alice


def test_propagation_skips_a_resource_not_booked():
    """End to end in propagate: the user invites the address of a resource they cannot see (uid = address).
    Nothing is written in the resource calendar, the local attendee still gets the copy."""
    room = _owned_source("room@x", is_resource=True)
    alice = _owned_source("alice@x")
    sources = _sources_with_default({"room@x": room, "alice@x": alice})
    event = _organized_event(attendees=("alice@x", "room@x"))
    sources.propagate(ScopeResult(result=event, touched=[(event, EventAction.INSERT)]), owner_uid="boss@x")
    room.insert_event.assert_not_called()
    alice.insert_event.assert_called_once()
