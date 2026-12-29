"""
Who can see and book a resource: the visibility rules of the address book (US_HIDDEN_USER, US_UNIT_FIELD,
US_DOMAIN_PARTITION...) decide who finds a resource, in the search and when an event is saved.
A. no visibility rule: everyone finds the resource and books it;
B. visibility rules: only the users who find the resource in the search book it;
C. a resource the user cannot find is an ordinary attendee for this user: no auto-accept, no booking.
"""
import re
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from app.auth.User import User
from app.config.settings.DomainSettings import UserSourceSettingsObj
from app.factory.share.RepositoryAcl import AclEntry
from app.interface.calendar.calendarResources import find_calendar_resources
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.module.calendar.acl.CalendarAclEngine import CalendarAclEngine
from app.module.calendar.booking.ResourceProcessor import ResourceProcessor
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalResource import CalResource
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.CalUserType import CalUserType
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.utils import constants as cs
from app.utils.db import Condition

ROOM_MAIL = "room1@firm2.org"
ROOM = {"uid": "room1", "cn": "Room 1", "mail": ROOM_MAIL, "ou": "sales", "kind": "location", "nb": "1"}
BOB = {"uid": "bob", "cn": "Bob", "mail": "bob@firm2.org", "ou": "sales", "kind": None, "nb": None}


# ---------- A fake SQL user source: the conditions are evaluated on its rows ----------

def _like(value: object, pattern: str) -> bool:
    regex = "^" + ".*".join(re.escape(part) for part in pattern.split("%")) + "$"
    return value is not None and re.match(regex, str(value), re.IGNORECASE) is not None


def _matches(row: dict, cond: Condition.Condition) -> bool:
    if isinstance(cond, Condition.AndCondition):
        return all(_matches(row, sub) for sub in cond.conditions)
    if isinstance(cond, Condition.OrCondition):
        return any(_matches(row, sub) for sub in cond.conditions)
    if isinstance(cond, Condition.EqualCondition):
        return row.get(cond.param_name) == cond.param_value
    if isinstance(cond, Condition.NotEqualCondition):
        return row.get(cond.param_name) != cond.param_value
    if isinstance(cond, Condition.LikeCondition):
        return _like(row.get(cond.param_name), cond.pattern)
    if isinstance(cond, Condition.NotLikeCondition):
        return not _like(row.get(cond.param_name), cond.pattern)
    raise AssertionError(f"condition not handled by the fake: {cond!r}")


class FakeUserSource:
    def __init__(self, rows: list[dict]):
        self.rows = rows

    def _found(self, cond):
        return [{key: [value] for key, value in row.items()} for row in self.rows if _matches(row, cond)]

    def search_user(self, search, extra_condition, limit, offset, sort, order, username, domain, password,
                    with_total=True):
        yield {"total": None}
        yield from self._found(extra_condition)[:limit]

    def get_user_info(self, uid, extra_condition, username, domain, password):
        found = self._found(extra_condition)
        return found[0] if len(found) == 1 else {}


def _user_sources(**settings) -> ModuleUserSource:
    base = {"US_UID": "db", "US_TYPE": "db", "US_FIELD_UID": "uid", "US_FIELD_CN": "cn", "US_MAIL": ["mail"],
            "US_IS_ADDRESSBOOK": True, "US_HAS_RESOURCE": True, "US_FIELD_KIND": "kind",
            "US_RESOURCE_MULTIBOOKING": "nb"}
    base.update(settings)
    module = ModuleUserSource({"db": UserSourceSettingsObj(base)})
    module._get_manager_for_user_source = MagicMock(return_value=FakeUserSource([ROOM, BOB]))  # pylint: disable=protected-access
    return module


def _user(mail: str, unit: str = "") -> User:
    user = User(mail)
    user.unit = unit
    return user


# ---------- Booking, with the resources found for the organizer ----------

_VIEW_DATETIME = {"public": "view-date-time", "confidential": "view-date-time", "private": "view-date-time",
                  "can_create_objects": False, "can_erase_objects": False}


def _calendar_module() -> ResourceProcessor:
    """Processor of the resources whose resource calendar is free and shared with anyone (US_RESOURCE_DEFAULT_ACL)."""
    source = MagicMock()
    source.calendar = CalCalendar(key="room-cal", user_uid="room1", name="Room 1", source_type=CalendarSourceType.LOCAL)
    source.get_all_events.return_value = []
    sources = MagicMock()
    sources.get_default.return_value = source
    anyone = AclEntry(resource_type="calendar", key="room-cal", owner="room1", to_user=cs.ANYONE_TO_USER,
                      rights=_VIEW_DATETIME)
    share = MagicMock()
    share.get_entry.side_effect = lambda to_user, key: anyone if to_user == cs.ANYONE_TO_USER else None
    return ResourceProcessor(sources=sources, acl=CalendarAclEngine(share=share), calendars=MagicMock())


def _save_event(user_sources: ModuleUserSource, organizer: User) -> tuple[list[CalResource], CalAttendee,
                                                                           ResourceProcessor]:
    """What saving an event inviting the room does: find the resources as the organizer, then book them."""
    event = CalEvent(uid="new", title="Meeting", date_start=datetime(2027, 1, 15, 9, tzinfo=timezone.utc),
                     date_end=datetime(2027, 1, 15, 10, tzinfo=timezone.utc),
                     attendees=[CalAttendee(email=ROOM_MAIL, rsvp=True, cutype=CalUserType.RESOURCE)])
    resources = find_calendar_resources(user_sources, organizer, [ROOM_MAIL])
    calendar_module = _calendar_module()
    calendar_module.book_resources(booker_uid=organizer.uid, event=event, resources=resources, force=False)
    return resources, event.attendees[0], calendar_module


def _sees(user_sources: ModuleUserSource, user: User) -> bool:
    return [found["uid"] for found in user_sources.search_resources("room", user)] == ["room1"]


def _books(user_sources: ModuleUserSource, user: User) -> bool:
    resources, room, _ = _save_event(user_sources, user)
    return [resource.uid for resource in resources] == ["room1"] and room.status == AttendeeStatus.ACCEPTED


# ---------- A. No visibility rule: anyone = everyone ----------

@pytest.mark.parametrize("user", [_user("alice@firm1.org"), _user("carol@firm2.org", unit="hr")])
def test_a_without_visibility_rules_everyone_sees_and_books(user):
    user_sources = _user_sources()
    assert _sees(user_sources, user)
    assert _books(user_sources, user)


# ---------- B. Visibility rules: anyone = the users who find the resource ----------

def test_b_unit_only_the_same_unit_sees_and_books():
    user_sources = _user_sources(US_UNIT_FIELD="ou")
    alice, carol = _user("alice@firm1.org", unit="sales"), _user("carol@firm2.org", unit="hr")
    assert _sees(user_sources, alice) and _books(user_sources, alice)        # another mail domain, same unit
    assert not _sees(user_sources, carol) and not _books(user_sources, carol)


def test_b_hidden_resource_is_found_and_booked_by_nobody():
    user_sources = _user_sources(US_HIDDEN_USER=["room1"])
    alice = _user("alice@firm2.org")
    assert not _sees(user_sources, alice)
    assert not _books(user_sources, alice)


def test_b_domain_partition_merged_companies():
    """Two merged companies: users of firm1 book the resources of firm2 once firm2 is visible to them."""
    alice = _user("alice@firm1.org")
    closed = _user_sources(US_DOMAIN_PARTITION=1)
    assert not _sees(closed, alice) and not _books(closed, alice)
    opened = _user_sources(US_DOMAIN_PARTITION=1, US_DOMAIN_VISIBLE=["firm2.org"])
    assert _sees(opened, alice) and _books(opened, alice)


def test_b_domain_not_visible():
    user_sources = _user_sources(US_DOMAIN_NOT_VISIBLE=["firm2.org"])
    alice = _user("alice@firm1.org")
    assert not _sees(user_sources, alice) and not _books(user_sources, alice)


def test_b_administration_sees_every_resource():
    user_sources = _user_sources(US_HIDDEN_USER=["room1"], US_UNIT_FIELD="ou")
    admin = User(uid="", domain="firm2.org")
    assert [r.uid for r in user_sources.list_all_resources(admin)] == ["room1"]
    assert list(user_sources.find_resources_by_uid(admin, ["room1"], apply_visibility=False)) == ["room1"]
    assert not user_sources.find_resources_by_uid(admin, ["room1"])


# ---------- C. A resource the organizer cannot find: an ordinary attendee ----------

def test_c_resource_not_visible_is_an_ordinary_attendee():
    user_sources = _user_sources(US_UNIT_FIELD="ou")
    carol = _user("carol@firm2.org", unit="hr")

    resources, room, calendar_module = _save_event(user_sources, carol)

    assert not resources
    # Left as sent: no auto-accept, the invitation stays to answer
    assert (room.status, room.rsvp, room.cutype) == (AttendeeStatus.NEEDS_ACTION, True, CalUserType.RESOURCE)
    # The resource calendar is not even looked at: no booking, no conflict check
    calendar_module._sources.get_default.assert_not_called()  # pylint: disable=protected-access


def test_c_free_busy_lookup_follows_the_same_rule():
    user_sources = _user_sources(US_UNIT_FIELD="ou")
    assert list(user_sources.find_resources_by_uid(_user("alice@firm1.org", unit="sales"), ["room1"])) == ["room1"]
    assert not user_sources.find_resources_by_uid(_user("carol@firm2.org", unit="hr"), ["room1"])
    assert not user_sources.find_resources_by_email(_user("carol@firm2.org", unit="hr"), [ROOM_MAIL])
