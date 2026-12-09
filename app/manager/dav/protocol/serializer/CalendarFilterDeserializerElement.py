from __future__ import annotations
from typing import TYPE_CHECKING

from xml.etree.ElementTree import Element

from app.manager.dav.protocol.DavFilterException import DavFilterException
from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_COMP_FILTER,
    CALDAV_COMPONENTS,
    CALDAV_FILTER,
    CALDAV_PROP_FILTER,
    CALDAV_TIME_RANGE,
    ICAL_VCALENDAR,
    NS_CALDAV,
)
from app.manager.dav.protocol.model.CalendarFilter import CalendarFilter
from app.manager.dav.protocol.model.DavRefusedFilter import DavRefusedFilter
from app.manager.dav.protocol.serializer.DavNameDeserializerElement import DavNameDeserializerElement
from app.manager.dav.protocol.serializer.DavTimeRangeDeserializerElement import DavTimeRangeDeserializerElement
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_dav
from app.utils.serializer.Deserializer import Deserializer

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange
    from app.manager.dav.protocol.model.enums.DavComponent import DavComponent


class CalendarFilterDeserializerElement(Deserializer[Element, CalendarFilter]):
    """Read the filter of a report calendar-query (RFC 4791 section 9.7).

    A filter selects every object, or the events or the tasks, over a time range or not. The elements out of CalDAV
    are ignored (RFC 4918 section 17). Any other condition of CalDAV is refused: ignored, it would answer objects the
    client excludes.
    """

    def __init__(self) -> None:
        self._time_range_deserializer: DavTimeRangeDeserializerElement = DavTimeRangeDeserializerElement()
        self._name_deserializer: DavNameDeserializerElement = DavNameDeserializerElement()

    def deserialize(self, data: Element) -> CalendarFilter:
        """
        Read the type of the objects and their time range.

        :param data: The filter element
        :type data: Element
        :raises RequestException: ERROR_DAV_FILTER_INVALID for a filter not made of one comp-filter on VCALENDAR, a
            condition without name, a component nested in another one, or a time range misplaced, without bound or
            with an invalid one
        :raises DavFilterException: for a condition that is not supported
        :return: The filter
        :rtype: CalendarFilter
        """
        calendar_filter: Element | None = self._condition(data, CALDAV_COMP_FILTER)
        if calendar_filter is None or calendar_filter.get("name") != ICAL_VCALENDAR:
            raise RequestException(error=err.ERROR_DAV_FILTER_INVALID)
        component_filter: Element | None = self._condition(calendar_filter, CALDAV_COMP_FILTER)
        if component_filter is None:
            return CalendarFilter()
        component: DavComponent | None = CalendarFilterDeserializerElement._component(component_filter.get("name"))
        if component is None:
            raise self._refused(calendar_filter, component_filter)
        time_range: Element | None = self._condition(component_filter, CALDAV_TIME_RANGE)
        if time_range is None:
            return CalendarFilter(component=component)
        try:
            bounds: DavTimeRange = self._time_range_deserializer.deserialize(time_range)
        except RequestException as ex:
            raise RequestException(error=err.ERROR_DAV_FILTER_INVALID) from ex
        return CalendarFilter(component=component, start=bounds.start, end=bounds.end)

    def _condition(self, scope: Element, tag: str) -> Element | None:
        """Return the only condition of an element of the filter, None without condition.

        :raises RequestException: for a condition that is not a ``tag``, or a second one
        """
        conditions: list[Element] = [child for child in scope if child.tag.startswith(f"{{{NS_CALDAV}}}")]
        if not conditions:
            return None
        if conditions[0].tag != tag:
            raise self._refused(scope, conditions[0])
        if len(conditions) > 1:
            raise self._refused(scope, conditions[1])
        return conditions[0]

    def _refused(self, scope: Element, condition: Element) -> RequestException:
        """Return the exception refusing a condition of an element of the filter. It names the condition, or this
        element for a condition that is not a filter by itself, as is-not-defined."""
        refused: Element = condition if condition.tag in (CALDAV_COMP_FILTER, CALDAV_PROP_FILTER) else scope
        name: str = refused.get("name", "")
        nested: bool = (
            condition.tag == CALDAV_COMP_FILTER
            and CalendarFilterDeserializerElement._component(name) is not None
            and scope.get("name") != ICAL_VCALENDAR
        )
        if not name or nested or scope.tag == CALDAV_FILTER or condition.tag == CALDAV_TIME_RANGE:
            return RequestException(error=err.ERROR_DAV_FILTER_INVALID)
        logger_dav.warning("Filter not supported: %r in %s %r", condition.tag[:100], refused.tag, name[:100])
        return DavFilterException(DavRefusedFilter(element=self._name_deserializer.deserialize(refused), name=name))

    @staticmethod
    def _component(name: str | None) -> DavComponent | None:
        """Return the component a comp-filter names, None for a component the calendars do not hold."""
        return next((component for component in CALDAV_COMPONENTS if component.value == name), None)
