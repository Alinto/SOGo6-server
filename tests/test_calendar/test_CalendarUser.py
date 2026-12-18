"""Unit tests for CalendarUser."""
from app.auth.User import User
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalOrganizer import CalOrganizer


def _user(mail, *aliases):
    user = User(uid=mail)
    user.mail = mail
    user.extra_mail = list(aliases)
    return user


def _organized_by(email):
    return CalEvent(uid="evt-1", organizer=CalOrganizer(email=email))


def test_organizes_through_an_alias():
    """A client may write an alias of the user as organizer: the server announces them (calendar-user-address-set)."""
    owner = _user("alice@example.org", "al@example.org")
    assert CalendarUser(user=owner, owner=owner).organizes(_organized_by("al@example.org"))
    assert CalendarUser(user=owner, owner=owner).organizes(_organized_by("AL@example.org"))


def test_organizes_through_the_aliases_of_the_owner_acting():
    """Over DAV the owner of a calendar of the user is built from its uid, without its aliases: the ones of the user
    acting on its own calendar count."""
    owner = _user("alice@example.org")
    acting = _user("alice@example.org", "al@example.org")
    calendar_user = CalendarUser(user=acting, owner=owner)
    assert calendar_user.organizes(_organized_by("al@example.org"))
    assert calendar_user.owner_organizes(_organized_by("al@example.org"))


def test_delegate_organizes_by_its_exact_address_only():
    """A delegate is not the owner: its aliases do not make it the organizer (RFC 6638 section 3.1)."""
    owner = _user("team@example.org")
    delegate = _user("bob@example.org", "robert@example.org")
    calendar_user = CalendarUser(user=delegate, owner=owner)
    assert calendar_user.organizes(_organized_by("bob@example.org"))
    assert not calendar_user.organizes(_organized_by("robert@example.org"))


def test_delegate_organizes_whatever_the_case_of_its_address():
    owner = _user("team@example.org")
    delegate = _user("Bob@Example.org")
    assert CalendarUser(user=delegate, owner=owner).organizes(_organized_by("bob@example.org"))


def test_does_not_organize_another_address():
    owner = _user("alice@example.org", "al@example.org")
    assert not CalendarUser(user=owner, owner=owner).organizes(_organized_by("bob@example.org"))
    assert not CalendarUser(user=owner, owner=owner).organizes(CalEvent(uid="evt-2"))


def test_owner_organizes_through_an_alias():
    owner = _user("team@example.org", "t@example.org")
    delegate = _user("bob@example.org")
    calendar_user = CalendarUser(user=delegate, owner=owner)
    assert calendar_user.owner_organizes(_organized_by("t@example.org"))
    assert not calendar_user.owner_organizes(_organized_by("bob@example.org"))

