"""
"anyone" in an ACL = the users who can see the owner in the address book, when the owner's domain allows
sharing with anyone.

The "anyone" rows store nothing about the owner: the check is live, one owner at a time (AnyoneChecker:
ModuleUserSource.find_visible_user, the owner's domain settings, a Redis cache), so the shared folders are
listed by name only, and per owner for the "anyone" ones (Share.get_shared_by).
"""
from __future__ import annotations

from fnmatch import fnmatchcase
from unittest.mock import MagicMock

import pytest
from redis import exceptions as rexc

from app.config.db import tables as tbl
from app.config.settings.DomainSettings import UserSourceSettingsObj
from app.factory.share.RepositoryAcl import AclEntry
from app.factory.share.anyone_scope import AnyoneScope
from app.factory.share.shareCalendar import ShareCalendar
from app.factory.share.shareContact import ShareContact
from app.interface.share import AnyoneChecker as checker_module
from app.interface.share.AnyoneChecker import ANYONE_CHECK_TTL, AnyoneChecker
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.module.calendar.acl.CalendarAclEngine import CalendarAclEngine
from app.module.calendar.event.EventProcessor import EventProcessor
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.module.calendar.source.CalendarSources import CalendarSources
from app.module.contact.acl.ContactAclEngine import ContactAclEngine
from app.module.contact.model.CardAddressBook import CardAddressBook
from app.module.contact.source.ContactSources import ContactSources
from app.utils import constants as cs
from app.utils.db import Condition
from app.utils.exceptions import RequestException
from app.utils import errors as err


def _us(**settings) -> UserSourceSettingsObj:
    base = {"US_UID": "ldap-users-3f9a", "US_TYPE": "ldap", "US_FIELD_UID": "uid", "US_MAIL": ["mail"],
            "US_IS_ADDRESSBOOK": True}
    return UserSourceSettingsObj({**base, **settings})


class Viewer:  # pylint: disable=too-few-public-methods
    """The user of the request: uid, mail domain and unit come from its session."""

    def __init__(self, domain: str = "acme.org", unit: str = "", uid: str = "frank"):
        self.uid = uid
        self.domain = domain
        self.unit = unit
        self.password = ""


def _matches(cond: Condition.Condition | None, row: dict) -> bool:
    """Evaluate a condition on a row as SQL / LDAP would (a NULL or missing value matches nothing)."""
    if cond is None:
        return False
    if isinstance(cond, Condition.AndCondition):
        return all(_matches(sub, row) for sub in cond.conditions)
    if isinstance(cond, Condition.OrCondition):
        return any(_matches(sub, row) for sub in cond.conditions)
    if isinstance(cond, (Condition.EqualCondition, Condition.NotEqualCondition)):
        value = row.get(cond.param_name)
        if value is None:
            return False
        equal = value == cond.param_value
        return equal if isinstance(cond, Condition.EqualCondition) else not equal
    if isinstance(cond, (Condition.LikeCondition, Condition.NotLikeCondition)):
        value = row.get(cond.param_name)
        if value is None:
            return False
        like = fnmatchcase(str(value).lower(), cond.pattern.replace("%", "*").lower())
        return like if isinstance(cond, Condition.LikeCondition) else not like
    raise AssertionError(f"Condition not handled by the test: {cond!r}")


# ---------- The address book rule (who sees whom), the one "anyone" follows ----------

def _sees_in_address_book(us: UserSourceSettingsObj, viewer: Viewer, owner_uid: str, mail: str, unit: str) -> bool:
    record = {"uid": owner_uid, "mail": mail}
    if us.US_UNIT_FIELD:
        record[us.US_UNIT_FIELD] = unit
    return _matches(ModuleUserSource({})._build_condition_for_match(owner_uid, viewer, us), record)  # pylint: disable=protected-access


# settings of the source, viewer (mail domain, unit), owner (uid, mail, unit), expected
CASES = [
    ({}, ("acme.org", ""), ("alice", "alice@other.org", ""), True),                    # no rule: everyone
    ({"US_DOMAIN_NOT_VISIBLE": ["other.org"]}, ("acme.org", ""), ("alice", "alice@other.org", ""), False),
    ({"US_DOMAIN_NOT_VISIBLE": ["other.org"]}, ("acme.org", ""), ("alice", "alice@acme.org", ""), True),
    ({"US_DOMAIN_PARTITION": 1}, ("acme.org", ""), ("alice", "alice@acme.org", ""), True),
    ({"US_DOMAIN_PARTITION": 1}, ("acme.org", ""), ("alice", "alice@other.org", ""), False),
    ({"US_DOMAIN_PARTITION": 1, "US_DOMAIN_VISIBLE": ["other.org"]}, ("acme.org", ""),
     ("alice", "alice@other.org", ""), True),                                          # merged companies
    ({"US_DOMAIN_PARTITION": -1}, ("acme.org", ""), ("alice", "alice@acme.org", ""), False),
    ({"US_DOMAIN_PARTITION": -1, "US_DOMAIN_VISIBLE": ["other.org"]}, ("acme.org", ""),
     ("alice", "alice@other.org", ""), True),
    ({"US_DOMAIN_PARTITION": -1, "US_DOMAIN_VISIBLE": ["other.org"]}, ("acme.org", ""),
     ("alice", "alice@acme.org", ""), False),
    ({"US_UNIT_FIELD": "ou"}, ("acme.org", "sales"), ("alice", "alice@other.org", "sales"), True),   # unit only
    ({"US_UNIT_FIELD": "ou"}, ("acme.org", "sales"), ("alice", "alice@acme.org", "support"), False),
    ({"US_UNIT_FIELD": "ou"}, ("acme.org", ""), ("alice", "alice@acme.org", ""), False),   # viewer without unit
    ({"US_UNIT_FIELD": "ou", "US_DOMAIN_PARTITION": 1}, ("acme.org", "sales"),
     ("alice", "alice@other.org", "sales"), True),                                     # the unit rule wins
    ({"US_HIDDEN_USER": ["alice"]}, ("acme.org", ""), ("alice", "alice@acme.org", ""), False),
    ({"US_HIDDEN_USER": ["bob"]}, ("acme.org", ""), ("alice", "alice@acme.org", ""), True),
]


@pytest.mark.parametrize("settings, viewer, owner, expected", CASES)
def test_the_address_book_rule(settings, viewer, owner, expected):
    assert _sees_in_address_book(_us(**settings), Viewer(*viewer), *owner) is expected


class FakeDirectoryClient:  # pylint: disable=too-few-public-methods
    """A user source: returns the first record matching the condition (as the LDAP / SQL clients do)."""

    def __init__(self, records: list[dict]):
        self.records = records
        self.calls = 0

    def get_user_info(self, _uid, condition, *_args):
        self.calls += 1
        found = [record for record in self.records if _matches(condition, record)]
        return found[0] if found else {}


def _user_sources(sources: dict[str, tuple[UserSourceSettingsObj, list[dict]]]) -> tuple[ModuleUserSource, dict]:
    clients = {us_id: FakeDirectoryClient(records) for us_id, (_us_settings, records) in sources.items()}
    module = ModuleUserSource({us_id: us_settings for us_id, (us_settings, _records) in sources.items()})  # type: ignore[arg-type]
    module._get_manager_for_user_source = lambda us: clients[us.US_UID]  # type: ignore[method-assign]  # pylint: disable=protected-access
    return module, clients


def test_find_visible_user_applies_the_address_book_rule():
    sales = _us(US_UNIT_FIELD="ou")
    module, _ = _user_sources({sales.US_UID: (sales, [{"uid": "alice", "mail": "alice@acme.org", "ou": "sales"},
                                                       {"uid": "dave", "mail": "dave@acme.org", "ou": "support"}])})
    found = module.find_visible_user(Viewer(unit="sales"), "alice")  # type: ignore[arg-type]
    assert found is not None and found[1] is sales
    assert module.find_visible_user(Viewer(unit="sales"), "dave") is None  # type: ignore[arg-type]


def test_find_visible_user_skips_the_sources_without_address_book():
    hidden = _us(US_UID="hidden", US_IS_ADDRESSBOOK=False)
    module, clients = _user_sources({"hidden": (hidden, [{"uid": "alice", "mail": "alice@acme.org"}])})
    assert module.find_visible_user(Viewer(), "alice") is None  # type: ignore[arg-type]
    assert clients["hidden"].calls == 0


# ---------- AnyoneChecker: the live check, cached ----------

class FakeCache:
    """Redis: get / set with a TTL."""

    def __init__(self, fail: bool = False):
        self.values: dict[str, str] = {}
        self.ttls: dict[str, int] = {}
        self.fail = fail

    def get(self, key, _expected_type):
        if self.fail:
            raise rexc.ConnectionError("down")
        return self.values.get(key)

    def set(self, key, value, ttl):
        if self.fail:
            raise rexc.ConnectionError("down")
        self.values[key] = value
        self.ttls[key] = ttl
        return True


_ALICE = {"uid": ["alice"], "mail": ["alice@acme.org"]}
_ROOM = {"uid": ["room-a"], "mail": ["room-a@acme.org"], "kind": ["location"]}
_ROOMS_US = _us(US_UID="rooms", US_HAS_RESOURCE=True, US_FIELD_KIND="kind")


def _settings(disable_sharing=(), disable_any_auth=()) -> dict:
    return {"USER_MODULE_SETTINGS": {"SOGO_D_FOLDER_DISABLE_SHARING": list(disable_sharing),
                                     "SOGO_D_FOLDER_DISABLE_SHARING_ANY_AUTH": list(disable_any_auth)}}


def _checker(found=(_ALICE, None), settings=None, cache=None, viewer=None, cache_results=True,
             module="calendar") -> tuple[AnyoneChecker, MagicMock]:
    user_sources = MagicMock()
    record, us_settings = found
    user_sources.find_visible_user.return_value = None if record is None else (record, us_settings or _us())
    checker = AnyoneChecker(MagicMock(), settings if settings is not None else _settings(), viewer or Viewer(),
                            user_sources, module, cache, cache_results=cache_results)  # type: ignore[arg-type]
    return checker, user_sources


def test_anyone_reaches_a_viewer_who_finds_the_owner():
    checker, user_sources = _checker()
    assert checker.applies("alice") is True
    user_sources.find_visible_user.assert_called_once()


def test_anyone_does_not_reach_a_viewer_who_does_not_find_the_owner():
    checker, _ = _checker(found=(None, None))
    assert checker.applies("alice") is False


@pytest.mark.parametrize("settings", [_settings(disable_sharing=["calendar"]), _settings(disable_any_auth=["calendar"])])
def test_anyone_stops_when_the_domain_forbids_it(settings):
    checker, _ = _checker(settings=settings)
    assert checker.applies("alice") is False


def test_forbidding_another_module_changes_nothing():
    checker, _ = _checker(settings=_settings(disable_sharing=["mail"], disable_any_auth=["contact"]))
    assert checker.applies("alice") is True


def test_a_resource_is_reached_even_when_the_domain_forbids_anyone():
    """The server shares a resource calendar with anyone itself: the setting is for the users' shares."""
    checker, _ = _checker(found=(_ROOM, _ROOMS_US), settings=_settings(disable_any_auth=["calendar"]))
    assert checker.applies("room-a") is True


def test_an_owner_of_another_domain_follows_the_settings_of_its_domain(monkeypatch):
    config = MagicMock()
    config.get_one_domain_setting.return_value = {"settings": _settings(disable_any_auth=["calendar"])}
    monkeypatch.setattr(checker_module, "ModuleAdminConfig", lambda _process: config)
    checker, _ = _checker(found=({"uid": ["olga"], "mail": ["olga@Other.org"]}, None))
    assert checker.applies("olga") is False
    config.get_one_domain_setting.assert_called_once_with("other.org")
    config.close.assert_called_once()


def test_unreadable_settings_of_the_owner_domain_grant_nothing(monkeypatch):
    config = MagicMock()
    config.get_one_domain_setting.side_effect = RequestException("db", err.ERROR_UNKOWN)
    monkeypatch.setattr(checker_module, "ModuleAdminConfig", lambda _process: config)
    checker, _ = _checker(found=({"uid": ["olga"], "mail": ["olga@other.org"]}, None))
    assert checker.applies("olga") is False


def test_the_result_is_cached_in_redis_and_for_the_request():
    cache = FakeCache()
    checker, user_sources = _checker(cache=cache)
    assert checker.applies("alice") and checker.applies("alice")
    assert user_sources.find_visible_user.call_count == 1
    (key, value), = cache.values.items()
    assert key.startswith("share_anyone:calendar:") and value == "d:acme.org"  # the directory answer, not the result
    assert cache.ttls[key] == ANYONE_CHECK_TTL

    other_request, other_sources = _checker(cache=cache)
    assert other_request.applies("alice") is True
    other_sources.find_visible_user.assert_not_called()


def test_a_settings_change_applies_at_once_despite_the_cache():
    """Only the directory answer is cached: the sharing settings are checked live, so an administrator turning
    "anyone" off stops the shares on the next request, without waiting for the cache."""
    cache = FakeCache()
    assert _checker(cache=cache)[0].applies("alice") is True
    checker, user_sources = _checker(cache=cache, settings=_settings(disable_any_auth=["calendar"]))
    assert checker.applies("alice") is False
    user_sources.find_visible_user.assert_not_called()


def test_the_settings_of_another_domain_are_read_once_per_request(monkeypatch):
    config = MagicMock()
    config.get_one_domain_setting.return_value = {"settings": _settings()}
    monkeypatch.setattr(checker_module, "ModuleAdminConfig", lambda _process: config)
    checker, user_sources = _checker()
    user_sources.find_visible_user.side_effect = lambda _viewer, uid: ({"uid": [uid], "mail": [f"{uid}@other.org"]}, _us())
    assert checker.applies("olga") and checker.applies("oscar")
    config.get_one_domain_setting.assert_called_once_with("other.org")


def test_an_unknown_cached_value_is_checked_again():
    """A value written by an older version ("1" or "0") is not trusted."""
    cache = FakeCache()
    cache.values[_cache_keys(cache, "alice")[0]] = "1"
    checker, user_sources = _checker(found=(None, None), cache=cache)
    assert checker.applies("alice") is False
    user_sources.find_visible_user.assert_called_once()


def test_the_cache_is_per_module_and_per_viewer():
    cache = FakeCache()
    _checker(cache=cache)[0].applies("alice")
    _checker(cache=cache, module="contact")[0].applies("alice")
    _checker(cache=cache, viewer=Viewer(uid="eve"))[0].applies("alice")
    assert len(cache.values) == 3


def test_a_negative_answer_is_cached_too():
    cache = FakeCache()
    _checker(found=(None, None), cache=cache)[0].applies("alice")
    assert list(cache.values.values()) == ["-"]


def test_an_incomplete_viewer_reads_the_cache_but_does_not_write_it():
    """The agent has no unit: its "no" must not be read by the requests of the same viewer."""
    cache = FakeCache()
    checker, _ = _checker(found=(None, None), cache=cache, cache_results=False)
    assert checker.applies("alice") is False
    assert not cache.values
    cache.values[next(iter(_cache_keys(cache, "alice")))] = "d:acme.org"
    assert _checker(found=(None, None), cache=cache, cache_results=False)[0].applies("alice") is True


def _cache_keys(_cache: FakeCache, owner: str) -> list[str]:
    return [AnyoneChecker(MagicMock(), {}, Viewer(), MagicMock(), "calendar", None)._cache_key(owner)]  # type: ignore[arg-type]  # pylint: disable=protected-access


def test_redis_down_still_checks():
    checker, user_sources = _checker(cache=FakeCache(fail=True))
    assert checker.applies("alice") is True
    user_sources.find_visible_user.assert_called_once()


# ---------- Share: own entry first, then "anyone" when it reaches the viewer ----------

def _entry(key: str, to_user: str, owner: str = "alice") -> AclEntry:
    return AclEntry(resource_type="calendar", key=key, owner=owner, to_user=to_user, rights={"public": "view-all"})


def _share(scope: AnyoneScope | None) -> ShareCalendar:
    share = ShareCalendar(MagicMock())
    share._repo = MagicMock()  # pylint: disable=protected-access
    share.set_anyone_scope(scope)
    return share


def _yes(_owner: str) -> bool:
    return True


def test_own_entry_wins_over_anyone():
    share = _share(AnyoneScope("frank", _yes))
    own = _entry("k", "frank")
    share._repo.find_one.return_value = own  # pylint: disable=protected-access
    assert share.get_user_or_anyone("frank", "k") is own


@pytest.mark.parametrize("applies, granted", [(True, True), (False, False)])
def test_anyone_entry_follows_the_check_of_its_owner(applies, granted):
    seen: list[str] = []

    def check(owner: str) -> bool:
        seen.append(owner)
        return applies
    share = _share(AnyoneScope("frank", check))
    anyone = _entry("k", cs.ANYONE_TO_USER)
    share._repo.find_one.side_effect = lambda _t, _k, to_user: anyone if to_user == cs.ANYONE_TO_USER else None  # pylint: disable=protected-access
    assert (share.get_user_or_anyone("frank", "k") is anyone) is granted
    assert seen == ["alice"]


@pytest.mark.parametrize("scope", [None, AnyoneScope("frank"), AnyoneScope("eve", _yes)])
def test_anyone_grants_nothing_without_a_scope_for_this_viewer(scope):
    share = _share(scope)
    share._repo.find_one.side_effect = lambda _t, _k, to_user: (  # pylint: disable=protected-access
        _entry("k", cs.ANYONE_TO_USER) if to_user == cs.ANYONE_TO_USER else None)
    assert share.get_user_or_anyone("frank", "k") is None


def test_shared_with_lists_the_named_entries_only_and_leaves_out_own_folders():
    share = _share(AnyoneScope("frank", _yes))
    share._repo.find_all_for_to_user.return_value = [_entry("a", "frank"), _entry("mine", "frank", owner="frank")]  # pylint: disable=protected-access
    assert [entry.key for entry in share.get_shared_with("frank")] == ["a"]


# ---------- Listing, end to end (Share -> RepositoryAcl -> sources) ----------

class FakeAclDb:
    """sogo6_acl in memory: the conditions built by RepositoryAcl are applied to the rows (see _matches)."""

    def __init__(self, rows: list[dict]):
        self.rows = rows
        self.selects = 0

    def select_from_table(self, table, columns, condition, offset=0, limit=0, **_kwargs):  # pylint: disable=unused-argument
        self.selects += 1
        found = [row for row in self.rows if _matches(condition, row)]
        found = found[:limit] if limit else found
        return iter([tuple(row.get(col.name) for col in tbl.ALL_ACL_COL) for row in found])


_VIEW = {"public": "view-all", "confidential": "none", "private": "none", "can_view": True}
_OTHER_RIGHTS = {"public": "view-date-time", "confidential": "none", "private": "none", "can_view": True}


def _row(resource_type: str, key: str, owner: str, to_user: str, rights: dict | None = None) -> dict:
    return {"id": 1, "type": resource_type, "key": key, "owner": owner, "to_user": to_user, "rights": rights or _VIEW}


def _acl_rows(resource_type: str) -> list[dict]:
    return [
        _row(resource_type, "alice-k", "alice", cs.ANYONE_TO_USER),                    # frank sees alice
        _row(resource_type, "alice-2-k", "alice", cs.ANYONE_TO_USER),
        _row(resource_type, "dave-k", "dave", cs.ANYONE_TO_USER),                      # frank does not see dave
        _row(resource_type, "carol-k", "carol", "frank"),                              # shared with frank by name
        _row(resource_type, "frank-k", "frank", cs.ANYONE_TO_USER),                    # frank's own
        _row(resource_type, "bob-k", "bob", cs.ANYONE_TO_USER),                        # bob: anyone and
        _row(resource_type, "bob-k", "bob", "frank", rights=_OTHER_RIGHTS),            # by name: once, own wins
        _row(resource_type, "zoe-k", "zoe", "eve"),                                    # someone else's share
    ]


def _frank_scope(checked: list[str]) -> AnyoneScope:
    def applies(owner: str) -> bool:
        checked.append(owner)
        return owner in {"alice", "bob"}
    return AnyoneScope("frank", applies)


def _calendar_sources(db: FakeAclDb, share: ShareCalendar) -> CalendarSources:
    sources = CalendarSources(db, acl=CalendarAclEngine(share=share))  # type: ignore[arg-type]
    sources._repo_calendar = MagicMock()  # pylint: disable=protected-access
    sources._repo_calendar.find_by_key_only.side_effect = lambda key: CalCalendar(  # pylint: disable=protected-access
        key=key, user_uid=key.split("-")[0], name=key, source_type=CalendarSourceType.LOCAL)
    return sources


def test_shared_calendars_list_the_named_shares_without_any_check():
    checked: list[str] = []
    db = FakeAclDb(_acl_rows("calendar"))
    share = ShareCalendar(db)  # type: ignore[arg-type]
    share.set_anyone_scope(_frank_scope(checked))
    sources = _calendar_sources(db, share)

    assert sorted(cal.key for cal in sources.get_shared_calendars("frank")) == ["bob-k", "carol-k"]
    assert not checked


def test_shared_calendars_of_one_owner_add_its_anyone_calendars_with_one_check():
    checked: list[str] = []
    db = FakeAclDb(_acl_rows("calendar"))
    share = ShareCalendar(db)  # type: ignore[arg-type]
    share.set_anyone_scope(_frank_scope(checked))
    sources = _calendar_sources(db, share)

    assert sorted(cal.key for cal in sources.get_shared_calendars("frank", "alice")) == ["alice-2-k", "alice-k"]
    assert checked == ["alice"]                                          # once for the owner
    assert sources.get_shared_calendars("frank", "dave") == []
    assert sources.get_shared_calendars("frank", "Alice") == []          # the uid as the directory gives it, exactly
    assert sources.get_shared_calendars("frank", "%") == []              # never a pattern
    assert [e.rights for e in share.get_shared_by("bob", "frank")] == [_OTHER_RIGHTS]   # own entry wins
    assert share.get_shared_by("frank", "frank") == []


def test_opening_a_calendar_checks_its_owner():
    checked: list[str] = []
    db = FakeAclDb(_acl_rows("calendar"))
    share = ShareCalendar(db)  # type: ignore[arg-type]
    share.set_anyone_scope(_frank_scope(checked))

    assert share.get_user_or_anyone("frank", "bob-k").rights == _OTHER_RIGHTS      # own entry, no check
    assert share.get_user_or_anyone("frank", "alice-k").to_user == cs.ANYONE_TO_USER
    assert share.get_user_or_anyone("frank", "dave-k") is None
    assert checked == ["alice", "dave"]


def test_shared_addressbooks_follow_the_same_rule():
    checked: list[str] = []
    db = FakeAclDb(_acl_rows("addressbook"))
    share = ShareContact(db)  # type: ignore[arg-type]
    share.set_anyone_scope(_frank_scope(checked))
    sources = object.__new__(ContactSources)
    sources._acl = ContactAclEngine(share=share)  # pylint: disable=protected-access
    sources._repo_addressbook = MagicMock()  # pylint: disable=protected-access
    sources._repo_addressbook.find_by_key_only.side_effect = lambda key: CardAddressBook(  # pylint: disable=protected-access
        key=key, user_uid=key.split("-")[0], name=key)

    assert sorted(book.key for book in sources.get_shared_addressbooks("frank")) == ["bob-k", "carol-k"]
    assert sorted(book.key for book in sources.get_shared_addressbooks("frank", "alice")) == ["alice-2-k", "alice-k"]
    assert share.has_right("frank", "alice-k", "can_view")
    assert not share.has_right("frank", "dave-k", "can_view")


def test_without_scope_anyone_grants_nothing():
    db = FakeAclDb(_acl_rows("calendar"))
    sources = _calendar_sources(db, ShareCalendar(db))  # type: ignore[arg-type]
    assert sources.get_shared_calendars("frank", "alice") == []
    assert sorted(cal.key for cal in sources.get_shared_calendars("frank")) == ["bob-k", "carol-k"]


# ---------- Masking: a calendar reached through "anyone" is masked like the others ----------

def test_events_of_a_calendar_reached_through_anyone_are_masked():
    """The named shares (get_all) do not hold it: it is resolved by key, else its events would pass unmasked."""
    alice_cal = CalCalendar(key="alice-k", user_uid="alice", name="Alice", source_type=CalendarSourceType.LOCAL)
    sources = MagicMock()
    sources.get_all.return_value = []
    sources.get_by_key.side_effect = lambda uid, key: MagicMock(calendar=alice_cal) if key == "alice-k" else None
    acl = MagicMock()
    processor = EventProcessor(db=MagicMock(), sources=sources, acl=acl, cache=None, files=MagicMock(),
                               calendars=MagicMock(), bookings=MagicMock())
    calendar_user = MagicMock()
    calendar_user.owner.uid = "frank"
    event = MagicMock(calendar_key="alice-k")

    processor.sanitize_listing(calendar_user, [event], calendar_key=None, search=None)

    calendars = acl.sanitize_listing.call_args.args[2]
    assert calendars == {"alice-k": alice_cal}
    sources.get_by_key.assert_called_once_with("frank", "alice-k")
