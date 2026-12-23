"""Unit tests for what a sharee may do on a calendar shared with them, through the real CalendarAclEngine.

The calendar itself (update, delete, public link) is owner-only whatever the share grants; events and
tasks are checked against the level granted on their own visibility class.
"""
from dataclasses import replace
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from app.factory.share.RepositoryAcl import AclEntry
from app.factory.share.shareCalendar import FULL_MODIFY_RIGHTS, ShareCalendar
from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.module.calendar.acl.CalendarAclEngine import CalendarAclEngine
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalEventSyncMeta import CalEventSyncMeta
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.model.enums.EventVisibility import EventVisibility
from app.utils import errors as err
from app.utils.exceptions import RequestException

_ME = "bob@example.com"
_OWNER = "alice@example.com"
_KEY = "cal-key"

# Read-only share: the default rights of a share in the UI.
_READ_ONLY = {"public": "view-all", "confidential": "view-all", "private": "view-all",
              "can_create_objects": False, "can_erase_objects": False}
# Modify public events only; date/time of confidential ones; nothing of private ones.
_PUBLIC_ONLY = {"public": "modify", "confidential": "view-date-time", "private": "none",
                "can_create_objects": True, "can_erase_objects": True}


def _user(uid):
    user = MagicMock()
    user.uid = uid
    user.mail = uid
    return user


def _calendar_user():
    """Bob acting on a calendar owned by Alice."""
    return CalendarUser(user=_user(_ME), owner=_user(_OWNER))


def _event(visibility=EventVisibility.PUBLIC, component_type=ComponentType.EVENT):
    return CalEvent(
        uid="evt@example.com", key="evt-key", calendar_key=_KEY, title="Secret meeting", description="Notes",
        location="Room A", date_start=datetime(2026, 6, 1, 10, tzinfo=timezone.utc),
        date_end=datetime(2026, 6, 1, 11, tzinfo=timezone.utc), visibility=visibility,
        component_type=component_type,
    )


def _build_module(rights, event=None, source_type=CalendarSourceType.LOCAL):
    """ModuleCalendar where Bob holds ``rights`` on Alice's calendar ``_KEY`` (holding ``event``)."""
    calendar = CalCalendar(key=_KEY, user_uid=_OWNER, name="Alice", color="#000000",
                           source_type=source_type, share_token="secret-token")
    source = MagicMock()
    source.calendar = calendar
    share = MagicMock()
    share.get_user_or_anyone.return_value = AclEntry(
        resource_type="calendar", key=_KEY, owner=_OWNER, to_user=_ME, rights=rights)
    share.to_calendar_permissions = ShareCalendar.to_calendar_permissions
    module = object.__new__(ModuleCalendar)
    # The processors of the module are built with all its attributes
    module._agent = None
    module._files = MagicMock()
    module._db = MagicMock()
    module._cache = MagicMock()
    module._share = share
    module._sources = MagicMock()
    module._sources.get_by_key.return_value = source
    module._sources.require_event.return_value = (source, event)
    module._acl = CalendarAclEngine(share=share)
    return module, source


def _assert_denied(call):
    with pytest.raises(RequestException) as exc:
        call()
    assert exc.value.error == err.ERROR_CALENDAR_ACCESS_DENIED


# ========== the calendar itself is owner-only ==========

@pytest.mark.parametrize("rights", [_READ_ONLY, FULL_MODIFY_RIGHTS])
def test_sharee_cannot_delete_calendar(rights):
    module, source = _build_module(rights)
    _assert_denied(lambda: module.delete_calendar(_user(_ME), _KEY))
    source.delete_calendar.assert_not_called()
    module._share.remove_all_permissions_for_key.assert_not_called()


@pytest.mark.parametrize("rights", [_READ_ONLY, FULL_MODIFY_RIGHTS])
def test_sharee_cannot_update_calendar(rights):
    module, source = _build_module(rights)
    changed = CalCalendar(key=_KEY, user_uid=_OWNER, name="Renamed", color="#FFFFFF", is_default=True)
    _assert_denied(lambda: module.update_calendar(_user(_ME), _KEY, changed))
    source.update_calendar.assert_not_called()


def test_sharee_with_modify_cannot_manage_public_link():
    module, source = _build_module(FULL_MODIFY_RIGHTS)
    domain_settings = MagicMock(SOGO_D_CALENDAR_PUBLIC_LINK_ENABLED=True)
    _assert_denied(lambda: module.enable_subscription(_user(_ME), _KEY, domain_settings))
    _assert_denied(lambda: module.disable_subscription(_user(_ME), _KEY))
    source.update_calendar.assert_not_called()


# ========== reading one event follows the level of its class ==========

def test_get_event_full_on_viewable_class():
    module, _ = _build_module(_PUBLIC_ONLY, _event(EventVisibility.PUBLIC))
    assert module.get_event(_calendar_user(), "evt-key").title == "Secret meeting"


def test_get_event_masked_on_date_time_class():
    module, _ = _build_module(_PUBLIC_ONLY, _event(EventVisibility.CONFIDENTIAL))
    event = module.get_event(_calendar_user(), "evt-key")
    assert (event.title, event.description, event.location) == ("Busy", None, None)
    assert event.date_start == datetime(2026, 6, 1, 10, tzinfo=timezone.utc)


def test_get_event_hidden_class_is_not_found():
    module, _ = _build_module(_PUBLIC_ONLY, _event(EventVisibility.PRIVATE))
    with pytest.raises(RequestException) as exc:
        module.get_event(_calendar_user(), "evt-key")
    assert exc.value.error == err.ERROR_CALENDAR_EVENT_NOT_FOUND


def test_get_task_hidden_class_is_not_found():
    module, _ = _build_module(_PUBLIC_ONLY, _event(EventVisibility.PRIVATE, ComponentType.TASK))
    with pytest.raises(RequestException) as exc:
        module.get_task(_calendar_user(), "evt-key")
    assert exc.value.error == err.ERROR_CALENDAR_TASK_NOT_FOUND


# ========== modifying and answering follow the level of the event's class ==========

def test_update_event_refused_on_class_without_modify():
    module, source = _build_module(_PUBLIC_ONLY, _event(EventVisibility.PRIVATE))
    _assert_denied(lambda: module.update_event(_calendar_user(), "evt-key", _event(EventVisibility.PRIVATE), MagicMock()))
    source.update_event.assert_not_called()


def test_update_event_refused_when_moving_to_class_without_modify():
    module, source = _build_module(_PUBLIC_ONLY, _event(EventVisibility.PUBLIC))
    _assert_denied(lambda: module.update_event(_calendar_user(), "evt-key", _event(EventVisibility.PRIVATE), MagicMock()))
    source.update_event.assert_not_called()


def test_update_task_refused_on_class_without_modify():
    task = _event(EventVisibility.CONFIDENTIAL, ComponentType.TASK)
    module, source = _build_module(_PUBLIC_ONLY, task)
    _assert_denied(lambda: module.update_task(_calendar_user(), "evt-key", _event(EventVisibility.CONFIDENTIAL,
                                                                                    ComponentType.TASK)))
    source.update_event.assert_not_called()


def test_check_modify_allows_class_with_modify():
    module, _ = _build_module(_PUBLIC_ONLY)
    permissions = module._acl.get_permissions(module._sources.get_by_key.return_value.calendar, _calendar_user())
    module._events.check_modify(
        permissions, _event(EventVisibility.PUBLIC), _event(EventVisibility.PUBLIC), _calendar_user()
    )


def test_read_only_sharee_cannot_update_event():
    module, source = _build_module(_READ_ONLY, _event(EventVisibility.PUBLIC))
    _assert_denied(lambda: module.update_event(_calendar_user(), "evt-key", _event(EventVisibility.PUBLIC), MagicMock()))
    source.update_event.assert_not_called()


def test_read_only_sharee_cannot_create_or_delete_events():
    module, _ = _build_module(_READ_ONLY, _event(EventVisibility.PUBLIC))
    _assert_denied(lambda: module.create_event(_calendar_user(), _KEY, _event(), MagicMock()))
    _assert_denied(lambda: module.delete_event(_calendar_user(), "evt-key"))


def test_respond_refused_on_class_without_respond():
    rights = dict(_PUBLIC_ONLY, private="view-all")
    module, _ = _build_module(rights, _event(EventVisibility.PRIVATE))
    _assert_denied(lambda: module.set_attendance_status(_calendar_user(), "evt-key", AttendeeStatus.ACCEPTED, 0))


# ========== the public link is the owner's only ==========

def test_public_link_hidden_from_sharee():
    module, source = _build_module(FULL_MODIFY_RIGHTS)
    assert module.get_displayed_calendar(_user(_ME), _KEY).share_token is None
    assert source.calendar.share_token == "secret-token"  # the stored calendar is untouched


def test_public_link_kept_for_owner():
    module, _ = _build_module(FULL_MODIFY_RIGHTS)
    assert module.get_displayed_calendar(_user(_OWNER), _KEY).share_token == "secret-token"


def test_shared_calendars_listing_hides_public_link():
    module, source = _build_module(_READ_ONLY)
    module._sources.get_shared_calendars.return_value = [source.calendar]
    user = _user(_ME)
    user.folders = {}
    assert [cal.share_token for cal in module.get_shared_calendars(user)] == [None]


# ========== a calendar granting no VIEW is not found ==========

_CREATE_ONLY = {"public": "none", "confidential": "none", "private": "none",
                "can_create_objects": True, "can_erase_objects": False}


def _assert_calendar_not_found(call):
    with pytest.raises(RequestException) as exc:
        call()
    assert exc.value.error == err.ERROR_CALENDAR_NOT_FOUND


def test_get_calendar_without_view_is_not_found():
    module, _ = _build_module(_CREATE_ONLY)
    _assert_calendar_not_found(lambda: module.get_displayed_calendar(_user(_ME), _KEY))


def test_sync_and_sync_status_without_view_are_not_found():
    module, _ = _build_module(_CREATE_ONLY, source_type=CalendarSourceType.ICS)
    module._agent = MagicMock()
    _assert_calendar_not_found(lambda: module.get_sync_status(_user(_ME), _KEY))
    _assert_calendar_not_found(lambda: module.enqueue_sync(_user(_ME), _KEY))
    module._agent.enqueue.assert_not_called()


def test_sync_status_with_view_is_returned():
    module, _ = _build_module(_READ_ONLY, source_type=CalendarSourceType.ICS)
    assert module.get_sync_status(_user(_ME), _KEY) is not None


# ========== export follows the level of each event's class ==========

def test_export_filters_and_masks_per_class():
    module, source = _build_module(_PUBLIC_ONLY)
    public = replace(_event(EventVisibility.PUBLIC), uid="pub@example.com", key="pub", title="Public talk")
    confidential = replace(_event(EventVisibility.CONFIDENTIAL), uid="conf@example.com", key="conf",
                           title="Confidential deal")
    private = replace(_event(EventVisibility.PRIVATE), uid="priv@example.com", key="priv", title="Private visit")
    source.get_all_events.return_value = [public, confidential, private]
    source.get_all_tasks.return_value = []
    ics = module.serialize_to_ics(_user(_ME), _KEY)
    assert "Public talk" in ics
    assert "Confidential deal" not in ics and "SUMMARY:Busy" in ics
    assert "Private visit" not in ics and "priv@example.com" not in ics


# ========== a user cannot delete what they cannot see ==========

def test_delete_event_on_hidden_class_is_not_found():
    module, source = _build_module(_PUBLIC_ONLY, _event(EventVisibility.PRIVATE))
    with pytest.raises(RequestException) as exc:
        module.delete_event(_calendar_user(), "evt-key")
    assert exc.value.error == err.ERROR_CALENDAR_EVENT_NOT_FOUND
    source.delete_event.assert_not_called()


def test_delete_task_on_hidden_class_is_not_found():
    module, source = _build_module(_PUBLIC_ONLY, _event(EventVisibility.PRIVATE, ComponentType.TASK))
    with pytest.raises(RequestException) as exc:
        module.delete_task(_calendar_user(), "evt-key")
    assert exc.value.error == err.ERROR_CALENDAR_TASK_NOT_FOUND
    source.delete_event.assert_not_called()


def test_delete_task_on_visible_class_with_erase_right():
    module, source = _build_module(_PUBLIC_ONLY, _event(EventVisibility.PUBLIC, ComponentType.TASK))
    module.delete_task(_calendar_user(), "evt-key")
    source.delete_event.assert_called_once_with("evt@example.com")


# ========== a text search never reveals a masked event ==========

def _search_module(event, rights=None):
    module, source = _build_module(rights or _PUBLIC_ONLY)
    module._sources.get_all.return_value = [source]
    module._sources.get_all_events.return_value = [event]
    module._sources.get_all_tasks.return_value = [event]
    return module


@pytest.mark.parametrize("method", ["get_all_events", "get_all_tasks"])
def test_search_drops_masked_items(method):
    module = _search_module(_event(EventVisibility.CONFIDENTIAL))
    assert getattr(module, method)(_calendar_user(), None, None, "secret", _KEY) == []


@pytest.mark.parametrize("method", ["get_all_events", "get_all_tasks"])
def test_search_keeps_fully_visible_items(method):
    module = _search_module(_event(EventVisibility.PUBLIC))
    assert [item.title for item in getattr(module, method)(_calendar_user(), None, None, "secret", _KEY)] == ["Secret meeting"]


def test_listing_without_search_still_shows_masked_events():
    module = _search_module(_event(EventVisibility.CONFIDENTIAL))
    assert [item.title for item in module.get_all_events(_calendar_user(), None, None, None, _KEY)] == ["Busy"]


# ========== import: updating an existing event requires MODIFY on it ==========

def _ics(extra="", uid="evt@example.com"):
    return (f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:test\r\nBEGIN:VEVENT\r\nUID:{uid}\r\n"
            "DTSTAMP:20260601T080000Z\r\nLAST-MODIFIED:20260601T080000Z\r\nDTSTART:20260602T100000Z\r\n"
            f"DTEND:20260602T110000Z\r\nSUMMARY:Overwritten\r\n{extra}END:VEVENT\r\nEND:VCALENDAR\r\n")


def _import_module(visibility, rights=None):
    """Alice's calendar holds one event of the given class; Bob holds _PUBLIC_ONLY unless told otherwise."""
    event = _event(visibility)
    module, source = _build_module(rights or _PUBLIC_ONLY, event)
    module._cache = MagicMock()
    module._sources.get.return_value = source
    source.get_sync_metadata.return_value = [CalEventSyncMeta(
        db_id=1, key="evt-key", uid="evt@example.com", recurrence_id=None, sequence=0,
        updated_at=datetime(2026, 5, 1, tzinfo=timezone.utc))]
    source.get_event.return_value = event
    source.get_master_event_by_uid.return_value = event
    return module, source


@pytest.mark.parametrize("visibility", [EventVisibility.PRIVATE, EventVisibility.CONFIDENTIAL])
def test_import_skips_existing_event_without_modify(visibility):
    module, source = _import_module(visibility)
    result = module.apply_import(_user(_ME), _KEY, _ics())
    assert (result.updated, result.skipped) == (0, 1)
    source.update_event.assert_not_called()


def test_import_updates_existing_event_with_modify():
    module, source = _import_module(EventVisibility.PUBLIC)
    assert module.apply_import(_user(_ME), _KEY, _ics()).updated == 1
    source.update_event.assert_called_once()


def test_import_cannot_move_event_to_class_without_modify():
    module, source = _import_module(EventVisibility.PUBLIC)
    assert module.apply_import(_user(_ME), _KEY, _ics("CLASS:PRIVATE\r\n")).skipped == 1
    source.update_event.assert_not_called()


def test_import_of_new_event_only_needs_create():
    module, source = _import_module(EventVisibility.PRIVATE, _CREATE_ONLY)
    assert module.apply_import(_user(_ME), _KEY, _ics(uid="new@example.com")).inserted == 1
    source.insert_event.assert_called_once()


def test_import_cannot_add_occurrence_to_series_without_modify():
    module, source = _import_module(EventVisibility.PRIVATE)
    result = module.apply_import(_user(_ME), _KEY, _ics("RECURRENCE-ID:20260602T100000Z\r\n"))
    assert (result.inserted, result.skipped) == (0, 1)
    source.insert_event.assert_not_called()


def test_owner_import_updates_any_class():
    module, _ = _import_module(EventVisibility.PRIVATE)
    assert module.apply_import(_user(_OWNER), _KEY, _ics()).updated == 1
