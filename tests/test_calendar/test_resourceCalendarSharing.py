"""
The calendar of a resource is flagged is_resource. Who sees it ("anyone": the users who find the resource in
the address book) is tested with the other owners in tests/test_module/test_auth/test_anyoneVisibility.py.
"""
from unittest.mock import MagicMock

from app.auth.User import User
from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalResource import CalResource
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.module.calendar.repository.RepositoryCalendar import RepositoryCalendar


# ---------- The resource flag of the calendar ----------

def test_resource_flag_is_stored_in_the_preferences():
    flagged = CalCalendar(key="k", user_uid="res", name="Room", source_type=CalendarSourceType.LOCAL, is_resource=True)
    assert RepositoryCalendar._pack_preferences(flagged) == {"is_resource": True}  # pylint: disable=protected-access
    plain = CalCalendar(key="k", user_uid="bob", name="Bob", source_type=CalendarSourceType.LOCAL)
    assert RepositoryCalendar._pack_preferences(plain) is None  # pylint: disable=protected-access


def _calendar_module(existing: CalCalendar | None) -> tuple[ModuleCalendar, MagicMock]:
    module = object.__new__(ModuleCalendar)
    source = MagicMock()
    source.calendar = existing
    source.save_calendar.side_effect = lambda cal: cal
    module._sources = MagicMock()  # pylint: disable=protected-access
    module._sources.get_default.return_value = source if existing is not None else None  # pylint: disable=protected-access
    module._sources.get.return_value = source  # pylint: disable=protected-access
    module._share = MagicMock()  # pylint: disable=protected-access
    return module, source


def test_new_resource_calendar_is_flagged():
    module, source = _calendar_module(None)
    calendar, created = module.ensure_resource_calendar(CalResource(uid="res", email="res@firm1.org", name="Room"))
    assert created and calendar.is_resource
    assert source.save_calendar.call_args.args[0].is_resource


def test_resource_calendar_created_before_the_flag_gets_it():
    old = CalCalendar(key="res-cal", user_uid="res", name="Room", source_type=CalendarSourceType.LOCAL)
    module, source = _calendar_module(old)
    calendar, created = module.ensure_resource_calendar(CalResource(uid="res", email="res@firm1.org", name="Room"))
    assert not created and calendar.is_resource
    source.update_calendar.assert_called_once_with(old)
    source.update_calendar.reset_mock()
    module.ensure_resource_calendar(CalResource(uid="res", email="res@firm1.org", name="Room"))
    source.update_calendar.assert_not_called()                   # flagged once only


def test_calendar_update_keeps_the_resource_flag():
    stored = CalCalendar(key="res-cal", user_uid="res", name="Room", source_type=CalendarSourceType.LOCAL,
                         is_resource=True)
    module, source = _calendar_module(stored)
    module._require_owned_calendar = MagicMock(return_value=source)  # pylint: disable=protected-access
    edited = CalCalendar(key="res-cal", user_uid="res", name="New name", source_type=CalendarSourceType.LOCAL)
    module.update_calendar(User("res"), "res-cal", edited)
    assert source.update_calendar.call_args.args[0].is_resource
