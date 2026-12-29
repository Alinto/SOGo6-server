from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

from app.module.calendar.model.CalResource import CalResource

if TYPE_CHECKING:
    from app.auth.User import User
    from app.module.auth.ModuleUserSource import ModuleUserSource
    from app.module.auth.model.UserSourceResource import UserSourceResource


def find_calendar_resources(user_source_module: ModuleUserSource, user: User, emails: Iterable[str]) -> list[CalResource]:
    """
    Return the resources among the given attendee addresses, found in the user sources of the domain.

    The user sources and the calendar are two modules: the interfaces find the resources here and give
    them to the calendar module. Nothing is queried when no user source of the domain has resources
    (US_HAS_RESOURCE). The address kept is the attendee's one, so the calendar module matches it in the event.
    A resource the user cannot see in the address book is left out: it stays an ordinary attendee (no auto-accept).

    :param user_source_module: User sources of the user's domain
    :type user_source_module: ModuleUserSource
    :param user: The user asking (used to bind on the user sources, and for the visibility rules)
    :type user: User
    :param emails: Attendee addresses
    :type emails: Iterable[str]
    :return: The resources found
    :rtype: list[CalResource]
    """
    if not user_source_module.has_resource_source():
        return []
    found: dict[str, UserSourceResource] = user_source_module.find_resources_by_email(user, list(emails))
    return [to_calendar_resource(resource, email) for email, resource in found.items()]


def to_calendar_resource(resource: UserSourceResource, email: str | None = None) -> CalResource:
    """
    Calendar view of a resource found in a user source.

    :param resource: The resource found in a user source
    :type resource: UserSourceResource
    :param email: Address to use (the attendee's one), the resource's main address if None
    :type email: str | None
    :return: The resource for the calendar module
    :rtype: CalResource
    """
    return CalResource(uid=resource.uid, email=email or resource.email, name=resource.cn,
                       max_bookings=resource.max_bookings, default_acl=resource.default_acl)
