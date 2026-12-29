"""Unit tests for CalendarAclEngine."""
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from app.factory.share.shareCalendar import FULL_MODIFY_RIGHTS
from app.module.calendar.acl.CalendarAclEngine import CalendarAclEngine
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalEventFile import CalEventFile
from app.module.calendar.model.CalendarPermissions import CalendarPermissions
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.enums.CalendarPermissionAction import CalendarPermissionAction
from app.module.calendar.model.enums.CalendarShareLevel import CalendarShareLevel
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.module.calendar.model.enums.EventVisibility import EventVisibility
from app.utils import errors as err
from app.utils.exceptions import RequestException

_UTC = timezone.utc


def _dt(year, month, day, hour=0):
    return datetime(year, month, day, hour, tzinfo=_UTC)


def _make_user(uid):
    user = MagicMock()
    user.uid = uid
    user.mail = uid
    return user


def _make_calendar_user(uid="user@example.com", owner_uid=None):
    user = _make_user(uid)
    owner = _make_user(owner_uid) if owner_uid and owner_uid != uid else user
    return CalendarUser(user=user, owner=owner)


def _make_event(visibility=EventVisibility.PUBLIC, **kwargs):
    defaults = dict(
        uid="evt@test", title="Meeting", description="Notes", location="Room A",
        date_start=_dt(2026, 6, 1, 10), date_end=_dt(2026, 6, 1, 11),
        visibility=visibility,
    )
    defaults.update(kwargs)
    return CalEvent(**defaults)


def _make_cal(source_type=CalendarSourceType.LOCAL):
    return CalCalendar(user_uid="owner@test", name="Test", key="cal-key", source_type=source_type)


def _no_share():
    share = MagicMock()
    share.get_user_or_anyone.return_value = None
    return share


def _perms(public=CalendarShareLevel.NONE, confidential=CalendarShareLevel.NONE,
           private=CalendarShareLevel.NONE, can_create=False, can_delete=False):
    return CalendarPermissions(
        public_level=public, confidential_level=confidential,
        private_level=private, can_create=can_create, can_delete=can_delete,
    )


# ========== sanitize_listing ==========

def test_sanitize_listing_owner_keeps_all():
    engine = CalendarAclEngine(share=_no_share())
    items = [_make_event(key="e1", calendar_key="cal-key"), _make_event(key="e2", calendar_key="cal-key")]
    result = engine.sanitize_listing(_make_calendar_user("owner@test"), items, {"cal-key": _make_cal()})
    assert result == items


def test_sanitize_listing_non_owner_hidden():
    engine = CalendarAclEngine(share=_no_share())
    items = [_make_event(key="e1", calendar_key="cal-key")]
    result = engine.sanitize_listing(_make_calendar_user("bob@test", owner_uid="owner@test"), items, {"cal-key": _make_cal()})
    assert result == []


def test_sanitize_listing_cross_calendar_self_acting_user_not_treated_as_owner():
    """A self-acting CalendarUser (user == owner, e.g. GET /events with no calendar key) must not
    be treated as the owner of every calendar in the listing: each item's real calendar owner
    (calendar.user_uid) has to be substituted before resolving permissions, otherwise a calendar
    merely shared with the acting user would wrongly grant full owner permissions."""
    engine = CalendarAclEngine(share=_no_share())
    items = [_make_event(key="e1", calendar_key="cal-key")]
    self_acting = _make_calendar_user("bob@test")
    result = engine.sanitize_listing(self_acting, items, {"cal-key": _make_cal()})
    assert result == []


def test_sanitize_listing_cross_calendar_keeps_events_for_own_calendar():
    engine = CalendarAclEngine(share=_no_share())
    items = [_make_event(key="e1", calendar_key="cal-key")]
    self_acting = _make_calendar_user("owner@test")
    result = engine.sanitize_listing(self_acting, items, {"cal-key": _make_cal()})
    assert result == items


def test_sanitize_listing_unknown_calendar_passthrough():
    engine = CalendarAclEngine(share=_no_share())
    items = [_make_event(key="e1", calendar_key="other-key")]
    result = engine.sanitize_listing(_make_calendar_user("owner@test"), items, {})
    assert result == items


# ========== get_permissions (stub) ==========

def test_owner_gets_full_permissions():
    engine = CalendarAclEngine(share=_no_share())
    perms = engine.get_permissions(_make_cal(), _make_calendar_user("alice@test"))
    assert perms.public_level == CalendarShareLevel.MODIFY
    assert perms.confidential_level == CalendarShareLevel.MODIFY
    assert perms.private_level == CalendarShareLevel.MODIFY
    assert perms.can_create is True
    assert perms.can_delete is True


def test_non_owner_gets_denied():
    engine = CalendarAclEngine(share=_no_share())
    perms = engine.get_permissions(_make_cal(), _make_calendar_user("bob@test", owner_uid="alice@test"))
    assert perms.public_level == CalendarShareLevel.NONE
    assert perms.can_create is False
    assert perms.can_delete is False


def test_ics_calendar_is_read_only():
    engine = CalendarAclEngine(share=_no_share())
    perms = engine.get_permissions(_make_cal(CalendarSourceType.ICS), _make_calendar_user("alice@test"))
    assert perms.public_level == CalendarShareLevel.VIEW_ALL
    assert perms.can_create is False
    assert perms.can_delete is False


def test_owner_edits_its_calendar():
    engine = CalendarAclEngine(share=_no_share())
    for source_type in (CalendarSourceType.LOCAL, CalendarSourceType.ICS):
        perms = engine.get_permissions(_make_cal(source_type), _make_calendar_user("alice@test"))
        engine.check_permission(perms, CalendarPermissionAction.EDIT_CALENDAR)


def test_shared_calendar_not_edited():
    """Even with every right on its events: the properties of a calendar are the same for everyone who sees it."""
    share = MagicMock()
    share.to_calendar_permissions.return_value = _perms(
        public=CalendarShareLevel.MODIFY,
        confidential=CalendarShareLevel.MODIFY,
        private=CalendarShareLevel.MODIFY,
        can_create=True,
        can_delete=True,
    )
    engine = CalendarAclEngine(share=share)
    perms = engine.get_permissions(_make_cal(), _make_calendar_user("bob@test", owner_uid="alice@test"))
    engine.check_permission(perms, CalendarPermissionAction.MODIFY)
    with pytest.raises(RequestException) as ex:
        engine.check_permission(perms, CalendarPermissionAction.EDIT_CALENDAR)
    assert ex.value.error is err.ERROR_CALENDAR_ACCESS_DENIED


# ========== populate_permissions ==========

def test_populate_permissions():
    """Every calendar gets the rights of the user on this one."""
    rights = _perms(public=CalendarShareLevel.VIEW_ALL)
    entries = {("bob@test", "shared"): MagicMock()}
    share = MagicMock()
    share.get_user_or_anyone.side_effect = lambda *args: entries.get(args)
    share.to_calendar_permissions.return_value = rights
    unshared = CalCalendar(user_uid="owner@test", name="Unshared", key="unshared")
    own = CalCalendar(user_uid="bob@test", name="Own", key="own")
    shared = CalCalendar(user_uid="owner@test", name="Shared", key="shared")
    CalendarAclEngine(share=share).populate_permissions(_make_user("bob@test"), [unshared, own, shared])
    assert unshared.permissions == CalendarPermissions.denied()
    assert own.permissions == CalendarPermissions.owner()
    assert shared.permissions == rights


# ========== check_permission - VIEW ==========

def test_check_view_allowed_with_view_datetime():
    engine = CalendarAclEngine(share=_no_share())
    engine.check_permission(_perms(public=CalendarShareLevel.VIEW_DATETIME), CalendarPermissionAction.VIEW)


def test_check_view_allowed_with_view_all():
    engine = CalendarAclEngine(share=_no_share())
    engine.check_permission(_perms(private=CalendarShareLevel.VIEW_ALL), CalendarPermissionAction.VIEW)


def test_check_view_denied_with_all_none():
    engine = CalendarAclEngine(share=_no_share())
    with pytest.raises(RequestException):
        engine.check_permission(_perms(), CalendarPermissionAction.VIEW)


def test_check_view_allowed_if_any_class_sufficient():
    engine = CalendarAclEngine(share=_no_share())
    engine.check_permission(
        _perms(public=CalendarShareLevel.NONE, confidential=CalendarShareLevel.VIEW_DATETIME),
        CalendarPermissionAction.VIEW,
    )


# ========== check_permission - RESPOND ==========

def test_check_respond_allowed():
    engine = CalendarAclEngine(share=_no_share())
    engine.check_permission(_perms(public=CalendarShareLevel.RESPOND), CalendarPermissionAction.RESPOND)


def test_check_respond_denied_with_view_all():
    engine = CalendarAclEngine(share=_no_share())
    with pytest.raises(RequestException):
        engine.check_permission(_perms(public=CalendarShareLevel.VIEW_ALL), CalendarPermissionAction.RESPOND)


def test_check_respond_denied_with_view_datetime():
    engine = CalendarAclEngine(share=_no_share())
    with pytest.raises(RequestException):
        engine.check_permission(_perms(public=CalendarShareLevel.VIEW_DATETIME), CalendarPermissionAction.RESPOND)


# ========== check_permission - MODIFY ==========

def test_check_modify_allowed():
    engine = CalendarAclEngine(share=_no_share())
    engine.check_permission(_perms(public=CalendarShareLevel.MODIFY), CalendarPermissionAction.MODIFY)


def test_check_modify_denied_with_respond():
    engine = CalendarAclEngine(share=_no_share())
    with pytest.raises(RequestException):
        engine.check_permission(_perms(public=CalendarShareLevel.RESPOND), CalendarPermissionAction.MODIFY)


def test_check_modify_allowed_on_confidential_only():
    engine = CalendarAclEngine(share=_no_share())
    engine.check_permission(
        _perms(public=CalendarShareLevel.NONE, confidential=CalendarShareLevel.MODIFY),
        CalendarPermissionAction.MODIFY,
    )


# ========== check_permission - MODIFY_IF_ORG ==========

def test_modify_if_org_allowed_when_user_is_organizer():
    engine = CalendarAclEngine(share=_no_share())
    calendar_user = _make_calendar_user("bob@example.com")
    event = _make_event(organizer=CalOrganizer(email="bob@example.com"))
    engine.check_permission(
        _perms(public=CalendarShareLevel.MODIFY_IF_ORG), CalendarPermissionAction.MODIFY,
        event=event, calendar_user=calendar_user,
    )


def test_modify_if_org_denied_when_user_is_not_organizer():
    engine = CalendarAclEngine(share=_no_share())
    calendar_user = _make_calendar_user("bob@example.com")
    event = _make_event(organizer=CalOrganizer(email="alice@example.com"))
    with pytest.raises(RequestException):
        engine.check_permission(
            _perms(public=CalendarShareLevel.MODIFY_IF_ORG), CalendarPermissionAction.MODIFY,
            event=event, calendar_user=calendar_user,
        )


def test_modify_if_org_denied_when_event_has_no_organizer():
    engine = CalendarAclEngine(share=_no_share())
    calendar_user = _make_calendar_user("bob@example.com")
    event = _make_event(organizer=None)
    with pytest.raises(RequestException):
        engine.check_permission(
            _perms(public=CalendarShareLevel.MODIFY_IF_ORG), CalendarPermissionAction.MODIFY,
            event=event, calendar_user=calendar_user,
        )


def test_modify_if_org_denied_on_calendar_level_check():
    # Without an event context (e.g. enabling the public subscription), the conditional
    # level is not enough for a MODIFY action.
    engine = CalendarAclEngine(share=_no_share())
    with pytest.raises(RequestException):
        engine.check_permission(_perms(public=CalendarShareLevel.MODIFY_IF_ORG), CalendarPermissionAction.MODIFY)


def test_modify_if_org_grants_respond():
    engine = CalendarAclEngine(share=_no_share())
    engine.check_permission(_perms(public=CalendarShareLevel.MODIFY_IF_ORG), CalendarPermissionAction.RESPOND)


def test_plain_modify_ignores_organizer():
    # A full MODIFY level does not require the user to be the organizer.
    engine = CalendarAclEngine(share=_no_share())
    calendar_user = _make_calendar_user("bob@example.com")
    event = _make_event(organizer=CalOrganizer(email="alice@example.com"))
    engine.check_permission(
        _perms(public=CalendarShareLevel.MODIFY), CalendarPermissionAction.MODIFY,
        event=event, calendar_user=calendar_user,
    )


# ========== check_permission - CREATE / DELETE ==========

def test_check_create_allowed():
    engine = CalendarAclEngine(share=_no_share())
    engine.check_permission(_perms(can_create=True), CalendarPermissionAction.CREATE)


def test_check_create_denied():
    engine = CalendarAclEngine(share=_no_share())
    with pytest.raises(RequestException):
        engine.check_permission(_perms(can_create=False), CalendarPermissionAction.CREATE)


def test_check_delete_allowed():
    engine = CalendarAclEngine(share=_no_share())
    engine.check_permission(_perms(can_delete=True), CalendarPermissionAction.DELETE)


def test_check_delete_denied():
    engine = CalendarAclEngine(share=_no_share())
    with pytest.raises(RequestException):
        engine.check_permission(_perms(can_delete=False), CalendarPermissionAction.DELETE)


# ========== check_permission - owner shortcut ==========

def test_owner_passes_all_checks():
    engine = CalendarAclEngine(share=_no_share())
    perms = CalendarPermissions.owner()
    for action in CalendarPermissionAction:
        engine.check_permission(perms, action)


def test_denied_fails_all_checks():
    engine = CalendarAclEngine(share=_no_share())
    perms = CalendarPermissions.denied()
    for action in CalendarPermissionAction:
        with pytest.raises(RequestException):
            engine.check_permission(perms, action)


# ========== sanitize_events - exclusion (NONE) ==========

def test_sanitize_excludes_events_with_none_level():
    engine = CalendarAclEngine(share=_no_share())
    events = [_make_event(EventVisibility.PRIVATE)]
    result = engine.sanitize_events(events, _perms(public=CalendarShareLevel.VIEW_ALL, private=CalendarShareLevel.NONE))
    assert len(result) == 0


def test_sanitize_keeps_public_excludes_private():
    engine = CalendarAclEngine(share=_no_share())
    pub = _make_event(EventVisibility.PUBLIC, uid="pub")
    priv = _make_event(EventVisibility.PRIVATE, uid="priv")
    result = engine.sanitize_events(
        [pub, priv],
        _perms(public=CalendarShareLevel.VIEW_ALL, private=CalendarShareLevel.NONE),
    )
    assert len(result) == 1
    assert result[0].uid == "pub"


# ========== sanitize_events - masking (VIEW_DATETIME) ==========

def test_sanitize_masks_event_with_view_datetime():
    engine = CalendarAclEngine(share=_no_share())
    event = _make_event(EventVisibility.PUBLIC, title="Secret Meeting", description="Agenda", location="Room B")
    result = engine.sanitize_events([event], _perms(public=CalendarShareLevel.VIEW_DATETIME))
    assert len(result) == 1
    masked = result[0]
    assert masked.title == "Busy"
    assert masked.description is None
    assert masked.location is None
    assert masked.attendees == []
    assert masked.organizer is None
    assert masked.reminders == []
    assert masked.categories == []
    assert masked.url is None
    assert masked.date_start == event.date_start
    assert masked.date_end == event.date_end


def test_sanitize_masks_files():
    engine = CalendarAclEngine(share=_no_share())
    event = _make_event(
        EventVisibility.PUBLIC, files=[CalEventFile(key="k1", filename="a.pdf", mime_type="application/pdf", size=3)]
    )
    masked = engine.sanitize_events([event], _perms(public=CalendarShareLevel.VIEW_DATETIME))[0]
    assert masked.files == []
    assert len(event.files) == 1


def test_sanitize_mask_does_not_mutate_original():
    engine = CalendarAclEngine(share=_no_share())
    event = _make_event(EventVisibility.PUBLIC, title="Original")
    engine.sanitize_events([event], _perms(public=CalendarShareLevel.VIEW_DATETIME))
    assert event.title == "Original"


# ========== sanitize_events - full visibility (VIEW_ALL+) ==========

def test_sanitize_preserves_event_with_view_all():
    engine = CalendarAclEngine(share=_no_share())
    event = _make_event(EventVisibility.PUBLIC, title="Visible")
    result = engine.sanitize_events([event], _perms(public=CalendarShareLevel.VIEW_ALL))
    assert result[0].title == "Visible"
    assert result[0].description == "Notes"


def test_sanitize_preserves_event_with_respond():
    engine = CalendarAclEngine(share=_no_share())
    event = _make_event(EventVisibility.CONFIDENTIAL, title="Conf Meeting")
    result = engine.sanitize_events([event], _perms(confidential=CalendarShareLevel.RESPOND))
    assert result[0].title == "Conf Meeting"


def test_sanitize_preserves_event_with_modify():
    engine = CalendarAclEngine(share=_no_share())
    event = _make_event(EventVisibility.PRIVATE, title="Private Note")
    result = engine.sanitize_events([event], _perms(private=CalendarShareLevel.MODIFY))
    assert result[0].title == "Private Note"


# ========== sanitize_events - mixed visibility classes ==========

def test_sanitize_mixed_visibility():
    engine = CalendarAclEngine(share=_no_share())
    pub = _make_event(EventVisibility.PUBLIC, uid="pub", title="Public Event")
    conf = _make_event(EventVisibility.CONFIDENTIAL, uid="conf", title="Conf Event")
    priv = _make_event(EventVisibility.PRIVATE, uid="priv", title="Private Event")

    perms = _perms(
        public=CalendarShareLevel.VIEW_ALL,
        confidential=CalendarShareLevel.VIEW_DATETIME,
        private=CalendarShareLevel.NONE,
    )
    result = engine.sanitize_events([pub, conf, priv], perms)

    assert len(result) == 2
    assert result[0].uid == "pub"
    assert result[0].title == "Public Event"
    assert result[1].uid == "conf"
    assert result[1].title == "Busy"


# ========== sanitize_events - empty list ==========

def test_sanitize_empty_list():
    engine = CalendarAclEngine(share=_no_share())
    assert engine.sanitize_events([], CalendarPermissions.owner()) == []


# ========== CalendarShareLevel ordering ==========

def test_share_level_ordering():
    assert CalendarShareLevel.NONE < CalendarShareLevel.VIEW_DATETIME
    assert CalendarShareLevel.VIEW_DATETIME < CalendarShareLevel.VIEW_ALL
    assert CalendarShareLevel.VIEW_ALL < CalendarShareLevel.RESPOND
    assert CalendarShareLevel.RESPOND < CalendarShareLevel.MODIFY


def test_share_level_comparison():
    assert CalendarShareLevel.RESPOND >= CalendarShareLevel.VIEW_ALL
    assert not CalendarShareLevel.VIEW_DATETIME >= CalendarShareLevel.MODIFY


# ========== CalendarPermissions helpers ==========

def test_level_for_visibility_public():
    perms = _perms(public=CalendarShareLevel.VIEW_ALL)
    assert perms.level_for_visibility(EventVisibility.PUBLIC) == CalendarShareLevel.VIEW_ALL


def test_level_for_visibility_confidential():
    perms = _perms(confidential=CalendarShareLevel.RESPOND)
    assert perms.level_for_visibility(EventVisibility.CONFIDENTIAL) == CalendarShareLevel.RESPOND


def test_level_for_visibility_private():
    perms = _perms(private=CalendarShareLevel.MODIFY)
    assert perms.level_for_visibility(EventVisibility.PRIVATE) == CalendarShareLevel.MODIFY


def test_level_for_visibility_undefined_defaults_to_public():
    perms = _perms(public=CalendarShareLevel.VIEW_DATETIME)
    assert perms.level_for_visibility(EventVisibility.UNDEFINED) == CalendarShareLevel.VIEW_DATETIME


# ========== check_permission - class of the event ==========

def test_modify_denied_on_event_shown_masked():
    # MODIFY on the public class does not let the user write over a private event it sees masked
    engine = CalendarAclEngine(share=_no_share())
    perms = _perms(public=CalendarShareLevel.MODIFY, private=CalendarShareLevel.VIEW_DATETIME)
    with pytest.raises(RequestException) as exc_info:
        engine.check_permission(
            perms,
            CalendarPermissionAction.MODIFY,
            event=_make_event(visibility=EventVisibility.PRIVATE),
            calendar_user=_make_calendar_user(),
        )
    assert exc_info.value.error == err.ERROR_CALENDAR_ACCESS_DENIED


def test_modify_allowed_on_event_of_class_modified():
    engine = CalendarAclEngine(share=_no_share())
    perms = _perms(public=CalendarShareLevel.VIEW_DATETIME, private=CalendarShareLevel.MODIFY)
    engine.check_permission(
        perms,
        CalendarPermissionAction.MODIFY,
        event=_make_event(visibility=EventVisibility.PRIVATE),
        calendar_user=_make_calendar_user(),
    )


def test_modify_if_org_denied_on_event_of_other_class():
    engine = CalendarAclEngine(share=_no_share())
    calendar_user = _make_calendar_user("bob@example.com")
    event = _make_event(visibility=EventVisibility.CONFIDENTIAL, organizer=CalOrganizer(email="bob@example.com"))
    with pytest.raises(RequestException):
        engine.check_permission(
            _perms(public=CalendarShareLevel.MODIFY_IF_ORG),
            CalendarPermissionAction.MODIFY,
            event=event,
            calendar_user=calendar_user,
        )


def test_delete_denied_on_event_shown_masked():
    engine = CalendarAclEngine(share=_no_share())
    perms = _perms(public=CalendarShareLevel.MODIFY, private=CalendarShareLevel.VIEW_DATETIME, can_delete=True)
    with pytest.raises(RequestException) as exc_info:
        engine.check_permission(
            perms, CalendarPermissionAction.DELETE, event=_make_event(visibility=EventVisibility.PRIVATE)
        )
    assert exc_info.value.error == err.ERROR_CALENDAR_ACCESS_DENIED


def test_delete_allowed_on_event_seen_whole():
    # Deleting does not need MODIFY: a share that erases and shows everything deletes
    engine = CalendarAclEngine(share=_no_share())
    perms = _perms(public=CalendarShareLevel.VIEW_ALL, can_delete=True)
    engine.check_permission(perms, CalendarPermissionAction.DELETE, event=_make_event())


def test_create_denied_in_class_not_seen_whole():
    engine = CalendarAclEngine(share=_no_share())
    perms = _perms(public=CalendarShareLevel.MODIFY, private=CalendarShareLevel.VIEW_DATETIME, can_create=True)
    with pytest.raises(RequestException) as exc_info:
        engine.check_permission(
            perms, CalendarPermissionAction.CREATE, event=_make_event(visibility=EventVisibility.PRIVATE)
        )
    assert exc_info.value.error == err.ERROR_CALENDAR_ACCESS_DENIED


def test_create_allowed_in_class_seen_whole():
    engine = CalendarAclEngine(share=_no_share())
    perms = _perms(public=CalendarShareLevel.VIEW_ALL, can_create=True)
    engine.check_permission(perms, CalendarPermissionAction.CREATE, event=_make_event())


def test_respond_denied_on_event_shown_masked():
    engine = CalendarAclEngine(share=_no_share())
    perms = _perms(public=CalendarShareLevel.RESPOND, private=CalendarShareLevel.VIEW_DATETIME)
    with pytest.raises(RequestException) as exc_info:
        engine.check_permission(
            perms, CalendarPermissionAction.RESPOND, event=_make_event(visibility=EventVisibility.PRIVATE)
        )
    assert exc_info.value.error == err.ERROR_CALENDAR_ACCESS_DENIED


# ========== shares of a calendar ==========

def test_check_owner_refuses_another_user():
    engine = CalendarAclEngine(share=_no_share())
    with pytest.raises(RequestException) as exc_info:
        engine.check_owner(_make_user("bob@test"), _make_cal())
    assert exc_info.value.error == err.ERROR_CALENDAR_ACCESS_DENIED


def test_check_owner_lets_the_owner():
    CalendarAclEngine(share=_no_share()).check_owner(_make_user("owner@test"), _make_cal())


def test_grant_full_shares_gives_full_modify_rights():
    share = _no_share()
    CalendarAclEngine(share=share).grant_full_shares(_make_cal(), ["bob@test"])
    share.add_permissions.assert_called_once_with(
        for_user="bob@test", on_key="cal-key", owner="owner@test", rights=dict(FULL_MODIFY_RIGHTS)
    )


def test_upsert_shares_writes_each_user():
    share = _no_share()
    users = [{"uid": "bob@test", "rights": {"public": "view-all"}}]
    CalendarAclEngine(share=share).upsert_shares(_make_cal(), users)
    share.add_permissions.assert_called_once_with(
        for_user="bob@test", on_key="cal-key", owner="owner@test", rights={"public": "view-all"}
    )
    share.remove_permissions.assert_not_called()


def test_replace_shares_revokes_the_users_left_out():
    share = _no_share()
    share.get_permissions.return_value = [MagicMock(to_user="old@test"), MagicMock(to_user="bob@test")]
    users = [{"uid": "bob@test", "rights": {"public": "view-all"}}]
    CalendarAclEngine(share=share).replace_shares(_make_cal(), users)
    share.remove_permissions.assert_called_once_with("old@test", "cal-key")
    share.add_permissions.assert_called_once_with(
        for_user="bob@test", on_key="cal-key", owner="owner@test", rights={"public": "view-all"}
    )


def test_remove_all_shares_returns_the_users_shared_with_not_anyone():
    share = _no_share()
    share.get_permissions.return_value = [MagicMock(to_user="bob@test"), MagicMock(to_user="<default>")]
    assert CalendarAclEngine(share=share).remove_all_shares(_make_cal()) == ["bob@test"]
    share.remove_all_permissions_for_key.assert_called_once_with("cal-key")


def test_discovery_reads_the_share():
    share = _no_share()
    share.get_shared_with.return_value = [MagicMock(key="k1")]
    share.get_shared_by.return_value = [MagicMock(key="k2")]
    engine = CalendarAclEngine(share=share)
    assert engine.get_keys_shared_with("bob@test") == ["k1"]
    assert engine.get_keys_shared_with("bob@test", owner_uid="owner@test") == ["k2"]
    share.get_shared_by.assert_called_once_with("owner@test", "bob@test")
    assert engine.is_shared_with("bob@test", "k1") is False


# ========== event-level checks use the event's visibility class ==========

def test_check_permission_with_event_uses_event_class_not_best_class():
    engine = CalendarAclEngine(share=_no_share())
    perms = _perms(public=CalendarShareLevel.MODIFY, private=CalendarShareLevel.VIEW_ALL)
    engine.check_permission(perms, CalendarPermissionAction.MODIFY, event=_make_event(EventVisibility.PUBLIC))
    with pytest.raises(RequestException):
        engine.check_permission(perms, CalendarPermissionAction.MODIFY, event=_make_event(EventVisibility.PRIVATE))
    with pytest.raises(RequestException):
        engine.check_permission(perms, CalendarPermissionAction.RESPOND, event=_make_event(EventVisibility.PRIVATE))


def test_check_permission_without_event_keeps_best_class():
    engine = CalendarAclEngine(share=_no_share())
    perms = _perms(public=CalendarShareLevel.NONE, private=CalendarShareLevel.MODIFY)
    engine.check_permission(perms, CalendarPermissionAction.MODIFY)
