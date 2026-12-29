from __future__ import annotations
from typing import TYPE_CHECKING, final

from abc import ABC, abstractmethod

from app.dav.DavConst import DAV_COLLECTION_KEY, DAV_COLLECTION_METHODS, DAV_OBJECT_METHODS, DAV_RESOURCE_REPORTS
from app.dav.DavPath import DavPath
from app.manager.dav.protocol.DavPropertyException import DavPropertyException
from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_CALENDAR,
    CARDDAV_ADDRESSBOOK,
    DAV_ALLPROP_PROPERTIES,
    DAV_COLLECTION,
    DAV_CURRENT_USER_PRINCIPAL,
    DAV_GETCONTENTLENGTH,
    DAV_RESOURCETYPE,
    DAV_SUPPORTED_REPORT_SET,
)
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavHrefs import DavHrefs
from app.manager.dav.protocol.model.DavPropResponse import DavPropResponse
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavReportSet import DavReportSet
from app.manager.dav.protocol.model.DavResourceType import DavResourceType
from app.manager.dav.protocol.model.DavText import DavText
from app.manager.dav.protocol.model.enums.PropfindKind import PropfindKind
from app.utils import errors as err
from app.utils.exceptions import BugException, RequestException

if TYPE_CHECKING:
    from app.dav.model.DavAccount import DavAccount
    from app.dav.model.DavContent import DavContent
    from app.manager.dav.protocol.model.DavName import DavName
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue
    from app.manager.dav.protocol.model.DavQueryRequest import DavQueryRequest
    from app.manager.dav.protocol.model.MkcolRequest import MkcolRequest
    from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest


class DavResource(ABC):
    """Resource of the DAV tree of an account, with its properties and its members.

    ``path`` is the absolute path of the resource, not percent-encoded, ending with "/" for a collection.
    ``account`` is the account of the request, whose tree the resource belongs to (see DavAccount).
    """

    # Collections created by MKCALENDAR and extended MKCOL, by their types, and the error of their creation at a URL
    # where none is created, which names its condition (see DavDispatcher)
    _CREATED_COLLECTIONS: dict[frozenset[DavName], err.E] = {
        frozenset({DAV_COLLECTION, CALDAV_CALENDAR}): err.ERROR_DAV_CALENDAR_LOCATION_INVALID,
        frozenset({DAV_COLLECTION, CARDDAV_ADDRESSBOOK}): err.ERROR_DAV_ADDRESSBOOK_LOCATION_INVALID,
    }

    def __init__(self, path: str, account: DavAccount) -> None:
        self.path: str = path
        self._account: DavAccount = account

    @final
    def properties(self, names: frozenset[DavName] | None = None) -> dict[DavName, DavPropValue]:
        """Return the properties of the resource, by name: the ones of every resource, its own ones, then the length of
        its content when it has one (RFC 4918 section 15.4), and the ones answered only when asked by name (see
        _asked_properties).

        :param names: The properties asked: the length, which reads the content, is computed only when it is asked,
            or for None, which stands for all the properties
        :type names: frozenset[DavName] | None
        :return: The properties of the resource
        :rtype: dict[DavName, DavPropValue]
        """
        properties: dict[DavName, DavPropValue] = self._properties_without_content()
        if names is None or DAV_GETCONTENTLENGTH in names:
            content: DavContent | None = self.content()
            if content is not None:
                properties[DAV_GETCONTENTLENGTH] = DavText(value=str(len(content.body)))
        if names is not None:
            properties.update({name: value for name, value in self._asked_properties().items() if name in names})
        return properties

    @final
    def property_names(self) -> tuple[DavName, ...]:
        """Return the names of the properties of the resource, for a propname: the length of the content is named
        without reading the content."""
        names: tuple[DavName, ...] = tuple(self._properties_without_content())
        if self.has_content():
            names += (DAV_GETCONTENTLENGTH,)
        return names + tuple(self._asked_properties())

    @final
    def prop_response(
        self, propfind: PropfindRequest, extra: dict[DavName, DavPropValue] | None = None
    ) -> DavPropResponse:
        """
        Return the properties of the resource asked by a PROPFIND or a report: the names alone for a propname,
        the WebDAV properties and the included ones for an allprop. For a prop, only the properties asked are
        computed.

        :param propfind: The properties asked
        :type propfind: PropfindRequest
        :param extra: Values a report answers as properties without being properties of the resource, as
            calendar-data (RFC 4791 section 9.6), answered when asked by name
        :type extra: dict[DavName, DavPropValue] | None
        :return: The response of the resource
        :rtype: DavPropResponse
        """
        if propfind.kind is PropfindKind.PROPNAME:
            # The names are written as empty elements
            names: dict[DavName, DavPropValue] = {name: DavText(value="") for name in self.property_names()}
            return DavPropResponse(href=DavHref(path=self.path), found=names)
        properties: dict[DavName, DavPropValue] = self.properties(
            frozenset(propfind.props) if propfind.kind is PropfindKind.PROP else None
        )
        asked: tuple[DavName, ...] = propfind.props
        if propfind.kind is PropfindKind.ALLPROP:
            asked = tuple(name for name in properties if name in DAV_ALLPROP_PROPERTIES) + asked
        properties.update(extra or {})
        # A property shows up once in a response, even when asked twice (RFC 4918 section 9.1)
        unique: tuple[DavName, ...] = tuple(dict.fromkeys(asked))
        return DavPropResponse(
            href=DavHref(path=self.path),
            found={name: properties[name] for name in unique if name in properties},
            missing=tuple(name for name in unique if name not in properties),
        )

    def methods(self) -> frozenset[str]:
        """Return the methods served on the resource, listed by OPTIONS and by a 405: GET and HEAD for a resource
        with a content, the methods of a collection otherwise."""
        return DAV_OBJECT_METHODS if self.has_content() else DAV_COLLECTION_METHODS

    def reports(self) -> tuple[DavName, ...]:
        """Return the reports served on the resource, listed in its supported-report-set."""
        return DAV_RESOURCE_REPORTS

    def schedules(self) -> bool:
        """Return whether the server sends the iMIP messages of the writes on the resource (RFC 6638 section 2):
        not on a resource that holds no calendar."""
        return False

    def has_content(self) -> bool:
        """Return whether the resource has a content, answered by GET: a collection has none."""
        return False

    def children(self) -> list[DavResource]:
        """Return the members of the collection, listed by a PROPFIND with Depth 1."""
        return []

    def resources_named(self, hrefs: tuple[DavHref, ...]) -> dict[str, DavResource]:
        """Return, by path, the resources a report names by href among the resource and its members: the resource
        itself when its path is named."""
        return {self.path: self} if DavHref(path=self.path) in hrefs else {}

    def resources_matching(self, query: DavQueryRequest) -> list[DavResource]:
        """Return the resources a query report, as calendar-query, selects among the resource and its members."""
        return []

    def content(self) -> DavContent | None:
        """Return the content of the resource, answered by GET, or None for a collection, which has none."""
        return None

    def write(self, body: bytes, media_type: str, charset: str | None, keep_answers: bool = False) -> None:
        """Replace the content of the resource, for a resource whose methods() hold PUT, by a body of the type and
        charset of the request (see DavRequest). ``keep_answers`` asks a scheduling object to keep the answers of the
        attendees the server applied since the version the client read (RFC 6638 section 3.2.10.1)."""
        raise BugException(f"PUT of {self.path}, which does not serve it")

    def answered_by_creation(self) -> bool:
        """Return whether a creation of the resource, which exists (If-None-Match: *), replaces it as the answer of its
        owner to the invitation it holds instead of being refused: a client adding to the calendar of its user the
        invitation of a mail the server delivered there, as Thunderbird does before it synchronizes. A departure from
        RFC 4791 section 5.3.2 and RFC 9110 section 13.1.2, made for this client only."""
        return False

    def create_member(self, name: str, body: bytes, media_type: str, charset: str | None) -> None:
        """
        Create a member of the collection, for a calendar: the other resources have no member created by PUT.

        :param name: The name of the member, the last segment of its path
        :type name: str
        :param body: The content of the member
        :type body: bytes
        :param media_type: The type of the content, in lowercase without its parameters (see DavRequest)
        :type media_type: str
        :param charset: The charset of the content, or None
        :type charset: str | None
        :raises RequestException: ERROR_DAV_PARENT_NOT_FOUND for a resource that is not a calendar
        """
        raise RequestException(error=err.ERROR_DAV_PARENT_NOT_FOUND)

    @final
    def create_collection(self, name: str, mkcol: MkcolRequest) -> None:
        """
        Create a member collection of the resource from a MKCALENDAR or an extended MKCOL (RFC 4791 section 5.3.1,
        RFC 5689 section 3): a calendar in the home of the calendars, an address book in the home of the address
        books, under a name made of letters, digits and "-" (see DAV_COLLECTION_KEY), kept as its key. A property
        refused leaves the collection uncreated.

        :param name: The name of the collection, the last segment of its path
        :type name: str
        :param mkcol: The types and the properties of the collection
        :type mkcol: MkcolRequest
        :raises RequestException: ERROR_DAV_RESOURCETYPE_INVALID for types no resource creates, the error of their
            location (see _CREATED_COLLECTIONS) for a resource that does not create them or another name, or the error
            of the creation
        :raises DavPropertyException: naming each property refused, nothing being created
        """
        location_error: err.E | None = DavResource._CREATED_COLLECTIONS.get(mkcol.resource_types)
        if location_error is None:
            raise RequestException(error=err.ERROR_DAV_RESOURCETYPE_INVALID)
        if mkcol.resource_types != self._member_collection_types() or not DAV_COLLECTION_KEY.fullmatch(name):
            raise RequestException(error=location_error)
        if mkcol.refused:
            raise DavPropertyException(refused=mkcol.refused)
        self._create_collection(name=name, props=mkcol.props)

    def _member_collection_types(self) -> frozenset[DavName]:
        """Return the types of the collections created in the resource (see create_collection): none but in a home."""
        return frozenset()

    def _create_collection(self, name: str, props: DavProps) -> None:
        """Create a member collection with its properties, for a resource whose _member_collection_types() are not
        empty."""
        raise BugException(f"Collection created in {self.path}, which creates none")

    def post(self, body: bytes, media_type: str, charset: str | None) -> bytes:
        """Return the answer to a body posted to the resource, for a resource whose methods() hold POST: the
        scheduling outbox, or a calendar object, which refuses a POST without action on its files (see
        DavCalendarObjectResource.manage_file). The body has the type and charset of the request (see DavRequest)."""
        raise BugException(f"POST to {self.path}, which does not serve it")

    def delete(self, reply: bool = True) -> None:
        """Delete the resource, for a resource whose methods() hold DELETE. ``reply`` False asks an attendee removing
        an invitation not to reply to its organizer (RFC 6638 section 8.1, Schedule-Reply)."""
        raise BugException(f"DELETE of {self.path}, which does not serve it")

    def update_properties(self, props: DavProps) -> None:
        """Write the properties a PROPPATCH sets and removes, all of them or none (RFC 4918 section 9.2). A resource
        writes none of its properties: each one is refused, but the removal of a property it does not have (see
        _without_absent_removals).

        :raises DavPropertyException: naming each property refused, with ERROR_DAV_PROPERTY_NOT_WRITABLE
        """
        present: DavProps = self._without_absent_removals(props)
        refused: dict[DavName, err.E] = {
            name: err.ERROR_DAV_PROPERTY_NOT_WRITABLE for name in (*present.values, *present.removed)
        }
        if refused:
            raise DavPropertyException(refused=refused)

    @final
    def _without_absent_removals(self, props: DavProps) -> DavProps:
        """Return the properties a PROPPATCH sets and removes but the removals of a property the resource does not
        have: they change nothing, and are not an error (RFC 4918 section 14.23)."""
        return DavProps(values=props.values, removed=props.removed & frozenset(self.property_names()))

    def _own_properties(self) -> dict[DavName, DavPropValue]:
        """Return the properties specific to the resource, by name: properties() adds them to the ones of every
        resource."""
        return {}

    def _asked_properties(self) -> dict[DavName, DavPropValue]:
        """Return the properties of the resource answered only when they are asked by name: neither by an allprop nor
        by a propname, as the ones of the managed attachments (RFC 8607 section 6)."""
        return {}

    def _properties_without_content(self) -> dict[DavName, DavPropValue]:
        """Return the properties of every resource, then the own ones of the resource."""
        properties: dict[DavName, DavPropValue] = {
            DAV_RESOURCETYPE: DavResourceType(types=self._resource_types()),
            DAV_CURRENT_USER_PRINCIPAL: DavHrefs(hrefs=(DavHref(path=DavPath.principal(self._account)),)),
            DAV_SUPPORTED_REPORT_SET: DavReportSet(reports=self.reports()),
        }
        properties.update(self._own_properties())
        return properties

    @abstractmethod
    def _resource_types(self) -> tuple[DavName, ...]:
        """Return the types of the resource."""
