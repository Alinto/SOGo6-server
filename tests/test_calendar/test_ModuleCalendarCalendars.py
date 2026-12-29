"""Unit tests for ModuleCalendar.get_all_calendars and get_all_owned_calendars - the calendars of a user."""

from dataclasses import replace
from unittest.mock import MagicMock

import pytest

from app.auth.User import User
from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.module.calendar.acl.CalendarAclEngine import CalendarAclEngine
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalendarPermissions import CalendarPermissions
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.utils import errors as err
from app.utils.exceptions import RequestException


def _build_module():
    module = object.__new__(ModuleCalendar)
    module._sources = MagicMock()
    module._acl = CalendarAclEngine(share=MagicMock(**{"get_user_or_anyone.return_value": None}))
    return module


def _source(cal):
    source = MagicMock()
    source.calendar = cal
    return source


# ========== Tests for get_all_calendars ==========


def test_get_all_calendars():
    module = _build_module()
    own = CalCalendar(user_uid="alice@example.com", name="Personal", key="own", source_type=CalendarSourceType.LOCAL)
    other = CalCalendar(user_uid="bob@example.com", name="Team", key="other", source_type=CalendarSourceType.LOCAL)
    module._sources.get_listed.return_value = [_source(own), _source(other)]
    # A subscribed calendar whose share grants nothing is not listed
    assert module.get_all_calendars(User("alice@example.com")) == [own]
    assert own.permissions == CalendarPermissions.owner()
    assert other.permissions == CalendarPermissions.denied()
    module._sources.get_listed.assert_called_once_with("alice@example.com", [])


# ========== Tests for get_all_owned_calendars ==========


def test_get_all_owned_calendars():
    module = _build_module()
    cal = CalCalendar(user_uid="alice@example.com", name="Personal", key="cal-k", source_type=CalendarSourceType.LOCAL)
    module._sources.get_all_owned.return_value = [_source(cal)]
    assert module.get_all_owned_calendars(User("alice@example.com")) == [cal]
    assert cal.permissions == CalendarPermissions.owner()
    module._sources.get_all_owned.assert_called_once_with("alice@example.com")
    module._sources.get_all.assert_not_called()


# ========== Tests for create_calendar ==========


def test_create_calendar_generates_key():
    module = _build_module()
    module._sources.get.return_value.save_calendar.side_effect = lambda cal: cal
    created = module.create_calendar(User("alice@example.com"), CalCalendar(user_uid="", name="Work"))
    assert created.user_uid == "alice@example.com"
    assert created.key
    assert created.ctag == 0


def test_create_calendar_keeps_given_key():
    module = _build_module()
    module._sources.get.return_value.save_calendar.side_effect = lambda cal: cal
    created = module.create_calendar(User("alice@example.com"), CalCalendar(user_uid="", name="Work", key="A1-B2"))
    assert created.key == "A1-B2"


# ========== Tests for update_calendar ==========


def test_update_calendar():
    module = _build_module()
    cal = CalCalendar(user_uid="alice@example.com", name="Personal", key="cal-k", source_type=CalendarSourceType.LOCAL)
    source = _source(cal)
    module._sources.get_by_key.return_value = source
    renamed = CalCalendar(user_uid="alice@example.com", name="Mine", key="cal-k")
    assert module.update_calendar(User("alice@example.com"), "cal-k", renamed) == renamed
    source.update_calendar.assert_called_once_with(renamed)


def test_update_shared_calendar_refused():
    module = _build_module()
    cal = CalCalendar(user_uid="bob@example.com", name="Team", key="cal-k", source_type=CalendarSourceType.LOCAL)
    source = _source(cal)
    module._sources.get_by_key.return_value = source
    with pytest.raises(RequestException) as ex:
        module.update_calendar(User("alice@example.com"), "cal-k", CalCalendar(user_uid="bob@example.com", name="Mine"))
    assert ex.value.error is err.ERROR_CALENDAR_ACCESS_DENIED
    source.update_calendar.assert_not_called()


def test_delete_shared_calendar_refused():
    module = _build_module()
    source = _source(
        CalCalendar(user_uid="bob@example.com", name="Team", key="cal-k", source_type=CalendarSourceType.LOCAL)
    )
    module._sources.get_by_key.return_value = source
    with pytest.raises(RequestException) as ex:
        module.delete_calendar(User("alice@example.com"), "cal-k")
    assert ex.value.error is err.ERROR_CALENDAR_ACCESS_DENIED
    source.delete_calendar.assert_not_called()


def test_update_default_calendar_rename_refused():
    module = _build_module()
    cal = CalCalendar(user_uid="alice@example.com", name="Personal", key="cal-k", is_default=True)
    source = _source(cal)
    module._sources.get_by_key.return_value = source
    with pytest.raises(RequestException) as ex:
        module.update_calendar(User("alice@example.com"), "cal-k", replace(cal, name="Mine"))
    assert ex.value.error is err.ERROR_CALENDAR_DEFAULT_NOT_RENAMABLE
    source.update_calendar.assert_not_called()


def test_update_default_calendar_color():
    module = _build_module()
    cal = CalCalendar(user_uid="alice@example.com", name="Personal", key="cal-k", is_default=True)
    source = _source(cal)
    module._sources.get_by_key.return_value = source
    colored = replace(cal, color="#FF0000")
    assert module.update_calendar(User("alice@example.com"), "cal-k", colored) == colored
    source.update_calendar.assert_called_once_with(colored)


def test_delete_default_calendar_refused():
    module = _build_module()
    source = _source(CalCalendar(user_uid="alice@example.com", name="Personal", key="cal-k", is_default=True))
    module._sources.get_by_key.return_value = source
    with pytest.raises(RequestException) as ex:
        module.delete_calendar(User("alice@example.com"), "cal-k")
    assert ex.value.error is err.ERROR_CALENDAR_DEFAULT_NOT_DELETABLE
    source.delete_calendar.assert_not_called()
