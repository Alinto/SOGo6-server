"""Unit tests for ModuleCalendar.get_freebusy - the sources and the engine are fakes."""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from app.module.calendar.freebusy import FreeBusyProcessor as freebusy_processor
from app.module.calendar.freebusy.FreeBusyEngine import FreeBusyPrefs
from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.utils import errors as err
from app.utils.exceptions import RequestException

START = datetime(2038, 3, 1, tzinfo=timezone.utc)
BOB = frozenset({"bob@example.org"})


def _module():
    module = object.__new__(ModuleCalendar)
    module._sources = MagicMock()
    module._sources.get_freebusy_events.return_value = ["event"]
    return module


def test_get_freebusy_passes_addresses(monkeypatch):
    engine = MagicMock()
    engine.return_value.compute.return_value = ["period"]
    monkeypatch.setattr(freebusy_processor, "FreeBusyEngine", engine)
    module = _module()
    prefs = FreeBusyPrefs()

    periods = module.get_freebusy("bob", START, START + timedelta(days=1), prefs, addresses=BOB)

    assert periods == ["period"]
    module._sources.get_freebusy_events.assert_called_once_with(
        "bob", START, START + timedelta(days=1), None, addresses=BOB
    )
    engine.return_value.compute.assert_called_once_with(
        ["event"], START, START + timedelta(days=1), prefs, addresses=BOB
    )


def test_get_freebusy_range_too_large():
    with pytest.raises(RequestException) as ex:
        _module().get_freebusy("bob", START, START + timedelta(days=31), FreeBusyPrefs(), addresses=BOB)
    assert ex.value.error == err.ERROR_CALENDAR_FREEBUSY_DATE_RANGE_TOO_LARGE
