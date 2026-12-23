from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class UserSourceResource:
    """
    A resource (room, car, projector...) found in a user source.

    A resource is an entry of a user source with US_HAS_RESOURCE, detected by
    ModuleUserSource.is_resource_record. It owns a personal calendar but never logs in.
    """
    uid: str            # US_FIELD_UID value, identity of the resource (owner of its calendar)
    email: str          # first US_MAIL value
    cn: str             # US_FIELD_CN value
    source_id: str      # US_UID of the user source holding the resource
    max_bookings: int = 0  # US_RESOURCE_MULTIBOOKING: 0 no limit, N > 0 at most N at once, -1 busy at the first booking
    default_acl: str = "view-date-time"  # US_RESOURCE_DEFAULT_ACL of the source, applied when the calendar is created
