from __future__ import annotations

import json
from hashlib import sha256
from typing import Any


class DavTag:
    """Tags DAV clients compare to find what changed since their last sync, never stored: computed from what the
    modules return, for the calendars and their objects alike.

    The change tag of a collection (CS:getctag) is the revision its module keeps, incremented by every write of a
    member: it tells a client whether to list the collection again. The entity tag of a resource (DAV:getetag, RFC
    9110 section 8.8.3) is a digest of its rows as they are stored: listing the collection, a client fetches only the
    resources whose entity tag changed.
    """

    # Fields of a row a client does not write: the time of the writing and the files, managed by their own requests
    _UNSCHEDULED_FIELDS: frozenset[str] = frozenset({"created_at", "updated_at", "files"})
    # Fields of an attendee the server applies on its own: its answer, the start it proposes with it, and the revision
    # and date of the last one
    _UNSCHEDULED_ATTENDEE_FIELDS: frozenset[str] = frozenset(
        {"status", "proposed_date_start", "reply_sequence", "reply_dtstamp"}
    )
    # The ones the client of the owner of a copy writes for the owner: its answer and the start it proposes
    _OWNER_ATTENDEE_FIELDS: frozenset[str] = frozenset({"status", "proposed_date_start"})

    @staticmethod
    def collection_tag(revision: int) -> str:
        """Return the change tag of a collection, from the revision kept by its module."""
        return str(revision)

    @staticmethod
    def content_tag(body: bytes) -> str:
        """Return the strong entity tag of a content computed at each request, a digest of its bytes."""
        return f'"{sha256(body).hexdigest()}"'

    @staticmethod
    def resource_tag(rows: list[dict[str, Any]]) -> str:
        """Return the strong entity tag of a resource, from its rows as they are stored, whatever their order. It
        changes with any change of any row, even two writes within the same second, which the update time of a row
        would miss on MariaDB."""
        lines: list[str] = sorted(json.dumps(row, sort_keys=True, default=str) for row in rows)
        digest: str = sha256("\n".join(lines).encode("utf-8")).hexdigest()
        return f'"{digest}"'

    @staticmethod
    def schedule_tag(rows: list[dict[str, Any]], owner: frozenset[str] = frozenset()) -> str:
        """Return the schedule tag of a scheduling object, from its rows as they are stored (RFC 6638 section 3.2.10).
        It changes with the content a client writes, the answer of the owner of the object and the start it proposes
        included, not with what the
        server applies on its own: the answers of the other attendees and the date of their last answer, nor with the
        files added to the object, nor with the time of the writing. A client writing on the version it read keeps it,
        whatever answers arrived meanwhile. An answer to one occurrence of a series detaches it in the calendar of the
        organizer, a new row: it changes the schedule tag of the series there.

        :param rows: The rows of the object, as they are stored
        :type rows: list[dict[str, Any]]
        :param owner: The addresses of the owner of the calendar of the object, in lowercase
        :type owner: frozenset[str]
        :return: The schedule tag, quoted
        :rtype: str
        """
        return DavTag.resource_tag([DavTag._scheduled_content(row=row, owner=owner) for row in rows])

    @staticmethod
    def scheduling_object_tag(rows: list[dict[str, Any]], owner: frozenset[str] = frozenset()) -> str:
        """Return the strong entity tag of a scheduling object: its schedule tag then the digest of its rows, so that
        the tag a client holds names the schedule of the version it read (see carries_schedule_tag). It changes with
        any change of any row, as resource_tag."""
        schedule: str = DavTag.schedule_tag(rows=rows, owner=owner).strip('"')
        return f'"{schedule}-{DavTag.resource_tag(rows).strip(chr(34))}"'

    @staticmethod
    def carries_schedule_tag(header: str, schedule_tag: str | None) -> bool:
        """Return whether a strong entity tag of an If-Match header is the one of a version of a scheduling object of
        this schedule tag (see scheduling_object_tag): read before answers the server applied since, which a client
        without schedule tag writes on as on its schedule tag (RFC 6638 section 3.2.10)."""
        if schedule_tag is None:
            return False
        schedule: str = schedule_tag.strip('"')
        for tag in header.split(","):
            head, separator, _ = tag.strip().strip('"').partition("-")
            if separator and head == schedule:
                return True
        return False

    @staticmethod
    def _scheduled_content(row: dict[str, Any], owner: frozenset[str]) -> dict[str, Any]:
        """Return a row without what changes no schedule tag (see schedule_tag)."""
        content: dict[str, Any] = {
            name: value for name, value in row.items() if name not in DavTag._UNSCHEDULED_FIELDS
        }
        content["attendees"] = [
            {
                name: value
                for name, value in attendee.items()
                if name not in DavTag._UNSCHEDULED_ATTENDEE_FIELDS
                or (name in DavTag._OWNER_ATTENDEE_FIELDS and str(attendee.get("email", "")).lower() in owner)
            }
            for attendee in row.get("attendees") or []
        ]
        return content
