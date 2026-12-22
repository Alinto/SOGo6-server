"""Unit tests for DavTag - the change tag of a collection and the entity tag of a resource."""

from app.dav.DavTag import DavTag

MASTER = {"key": "k-master", "title": "Weekly"}
MOVED = {"key": "k-moved", "title": "Weekly, moved"}


# ========== Tests for collection_tag ==========


def test_collection_tag():
    assert DavTag.collection_tag(7) == "7"


# ========== Tests for resource_tag ==========


def test_resource_tag_quoted_and_stable_whatever_the_order():
    tag = DavTag.resource_tag([MASTER, MOVED])
    assert tag.startswith('"') and tag.endswith('"')
    assert tag == DavTag.resource_tag([MOVED, MASTER])


def test_resource_tag_changes_with_any_row():
    tag = DavTag.resource_tag([MASTER, MOVED])
    assert tag != DavTag.resource_tag([MASTER, {**MOVED, "title": "Weekly, renamed"}])
    assert tag != DavTag.resource_tag([MASTER])


# ========== Tests for schedule_tag ==========

ORGANIZED = {
    "key": "k-master",
    "title": "Weekly",
    "updated_at": "2026-12-12T10:00:00.000Z",
    "attendees": [{"email": "bob@example.org", "status": "needs-action", "reply_sequence": None}],
}


def test_schedule_tag_ignores_the_answers_and_the_files():
    """The answers the server applies, the files added and the time of the writing change no schedule tag (RFC 6638
    section 3.2.10): a client writing on the version it read keeps it."""
    answered = {
        **ORGANIZED,
        "updated_at": "2026-12-12T11:00:00.000Z",
        "attendees": [
            {
                "email": "bob@example.org",
                "status": "accepted",
                "reply_sequence": 0,
                "reply_dtstamp": "2026-12-12T11:00:00.000Z",
            }
        ],
        "files": [{"key": "f1", "filename": "a.pdf"}],
    }
    tag = DavTag.schedule_tag([ORGANIZED])
    assert tag.startswith('"') and tag.endswith('"')
    assert tag == DavTag.schedule_tag([answered])


def test_schedule_tag_changes_with_the_content():
    tag = DavTag.schedule_tag([ORGANIZED])
    assert tag != DavTag.schedule_tag([{**ORGANIZED, "title": "Weekly, moved"}])
    assert tag != DavTag.schedule_tag([{**ORGANIZED, "attendees": [{"email": "carol@example.org"}]}])


def test_schedule_tag_changes_with_the_answer_of_the_owner():
    """The answer of the owner of the copy is written by its client: another client of the owner on the version
    before it gets a 412 instead of erasing it (RFC 6638 section 3.2.10)."""
    accepted = {**ORGANIZED, "attendees": [{"email": "bob@example.org", "status": "accepted"}]}
    owner = frozenset({"bob@example.org"})
    assert DavTag.schedule_tag([ORGANIZED], owner) != DavTag.schedule_tag([accepted], owner)
    assert DavTag.schedule_tag([ORGANIZED]) == DavTag.schedule_tag([accepted])


def test_schedule_tag_ignores_the_proposal_of_an_attendee():
    """The start an attendee proposes travels with its answer: the next write of the organizer gets no 412."""
    proposed = {
        **ORGANIZED,
        "attendees": [
            {**ORGANIZED["attendees"][0], "status": "tentative", "proposed_date_start": "2026-12-13T17:30:00Z"}
        ],
    }
    assert DavTag.schedule_tag([ORGANIZED]) == DavTag.schedule_tag([proposed])


def test_schedule_tag_changes_with_the_proposal_of_the_owner():
    """The proposal of the owner of the copy is written by its client, as its answer (RFC 6638 section 3.2.10)."""
    proposed = {
        **ORGANIZED,
        "attendees": [{**ORGANIZED["attendees"][0], "proposed_date_start": "2026-12-13T17:30:00Z"}],
    }
    owner = frozenset({"bob@example.org"})
    assert DavTag.schedule_tag([ORGANIZED], owner) != DavTag.schedule_tag([proposed], owner)


# ========== Tests for scheduling_object_tag ==========

ANSWERED = {**ORGANIZED, "attendees": [{"email": "bob@example.org", "status": "accepted", "reply_sequence": 0}]}


def test_scheduling_object_tag_changes_with_any_row_and_carries_its_schedule():
    """Its entity tag changes with the answers the server applies, its schedule tag does not: a client holding the tag
    of a version read before them writes on the same schedule (RFC 6638 section 3.2.10)."""
    before, after = DavTag.scheduling_object_tag([ORGANIZED]), DavTag.scheduling_object_tag([ANSWERED])
    assert before != after and before.startswith('"') and before.endswith('"')
    assert DavTag.carries_schedule_tag(header=before, schedule_tag=DavTag.schedule_tag([ANSWERED]))


def test_carries_schedule_tag_refuses_another_schedule():
    renamed = DavTag.schedule_tag([{**ORGANIZED, "title": "Weekly, renamed"}])
    tag = DavTag.scheduling_object_tag([ORGANIZED])
    assert not DavTag.carries_schedule_tag(header=tag, schedule_tag=renamed)
    # A weak tag never matches an If-Match, nor a resource without schedule tag
    assert not DavTag.carries_schedule_tag(header=f"W/{tag}", schedule_tag=DavTag.schedule_tag([ORGANIZED]))
    assert not DavTag.carries_schedule_tag(header=tag, schedule_tag=None)
