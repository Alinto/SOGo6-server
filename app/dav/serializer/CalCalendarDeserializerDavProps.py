from __future__ import annotations
from typing import TYPE_CHECKING

import dataclasses
import re
from typing import Any

from app.manager.dav.protocol.DavPropertyException import DavPropertyException
from app.manager.dav.protocol.DavProtocolConst import (
    APPLE_ICAL_CALENDAR_COLOR,
    APPLE_ICAL_CALENDAR_ORDER,
    CALDAV_CALENDAR_DESCRIPTION,
    CALDAV_CALENDAR_TIMEZONE,
    CALDAV_SCHEDULE_CALENDAR_TRANSP,
    DAV_DISPLAYNAME,
)
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavScheduleTransp import DavScheduleTransp
from app.manager.dav.protocol.model.DavText import DavText
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.serializer.CalCalendarTimezoneDeserializerIcal import CalCalendarTimezoneDeserializerIcal
from app.utils import errors as err
from app.utils.datetime.DateTimeUtils import iana_tz_names
from app.utils.exceptions import RequestException
from app.utils.serializer.Deserializer import Deserializer

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavName import DavName
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue


class CalCalendarDeserializerDavProps(Deserializer[DavProps, CalCalendar]):
    """Apply to a calendar the properties a PROPPATCH sets and removes, the counterpart of
    CalCalendarSerializerDavProps: its name, its color, its description, its time zone, whether its objects make its
    owner busy (RFC 4791 section 5.2, RFC 6638 section 9.1) and its position among the calendars of the account, which
    Apple Calendar writes. All of them or none (RFC 4918 section 9.2). The time
    zone is read by the calendar module, and must be an IANA one: the module computes the dates in it. The xml:lang of
    a description is not kept, a gap with RFC 4791 section 5.2.1.
    """

    # Color as #RRGGBB, or as #RRGGBBAA, which the Apple clients send, whose alpha the calendar does not keep
    _COLOR: re.Pattern[str] = re.compile(r"#[0-9A-Fa-f]{6}(?:[0-9A-Fa-f]{2})?")
    _COLOR_CHARS: int = 7
    # Position of a calendar, of 9 ASCII digits at most
    _ORDER: re.Pattern[str] = re.compile(r"[0-9]{1,9}")
    # Length of a name at most, as the REST API allows it
    _NAME_MAX_CHARS: int = 255
    # Time zone of the calendar model, taken again when the property is removed
    _DEFAULT_TIMEZONE: str = "UTC"
    # Properties whose value is a text
    _TEXT_PROPERTIES: frozenset[DavName] = frozenset(
        {
            DAV_DISPLAYNAME,
            APPLE_ICAL_CALENDAR_COLOR,
            APPLE_ICAL_CALENDAR_ORDER,
            CALDAV_CALENDAR_DESCRIPTION,
            CALDAV_CALENDAR_TIMEZONE,
        }
    )

    def __init__(self) -> None:
        self._timezone_deserializer: CalCalendarTimezoneDeserializerIcal = CalCalendarTimezoneDeserializerIcal()

    def deserialize(self, data: DavProps) -> CalCalendar:
        """Return a new calendar with the properties set, its other fields keeping the defaults of the model."""
        return self.deserialize_with_update(CalCalendar(user_uid="", name=""), data)

    def deserialize_with_update(self, origin: CalCalendar, update: DavProps | CalCalendar) -> CalCalendar:
        """
        Return a copy of the calendar with the properties set and removed, or the calendar given whole.

        :param origin: The calendar, left unchanged
        :type origin: CalCalendar
        :param update: The properties a PROPPATCH sets and removes, or a calendar replacing the origin
        :type update: DavProps | CalCalendar
        :raises DavPropertyException: naming each property refused: ERROR_DAV_PROPERTY_NOT_WRITABLE for a property
            the calendar does not store or a protected one, and for the removal of its name, which is required;
            ERROR_DAV_PROPERTY_VALUE_INVALID for a value that is not one of the property
        :return: The calendar updated
        :rtype: CalCalendar
        """
        if isinstance(update, CalCalendar):
            return update
        changes: dict[str, Any] = {}
        refused: dict[DavName, err.E] = {}
        for name, value in update.values.items():
            try:
                field, field_value = self._set(name, value)
                changes[field] = field_value
            except RequestException as ex:
                refused[name] = ex.error
        for name in update.removed:
            try:
                field, field_value = CalCalendarDeserializerDavProps._removed(name)
                changes[field] = field_value
            except RequestException as ex:
                refused[name] = ex.error
        if refused:
            raise DavPropertyException(refused=refused)
        updated: CalCalendar = dataclasses.replace(origin)
        updated.apply_update(changes)
        return updated

    def _set(self, name: DavName, value: DavPropValue) -> tuple[str, Any]:
        """Return the field of the calendar a property set changes, and its new value.

        :raises RequestException: ERROR_DAV_PROPERTY_NOT_WRITABLE or ERROR_DAV_PROPERTY_VALUE_INVALID
        """
        if name == CALDAV_SCHEDULE_CALENDAR_TRANSP:
            if not isinstance(value, DavScheduleTransp):
                raise RequestException(error=err.ERROR_DAV_PROPERTY_VALUE_INVALID)
            return "include_in_freebusy", value.opaque
        if name not in CalCalendarDeserializerDavProps._TEXT_PROPERTIES:
            raise RequestException(error=err.ERROR_DAV_PROPERTY_NOT_WRITABLE)
        if not isinstance(value, DavText):
            raise RequestException(error=err.ERROR_DAV_PROPERTY_VALUE_INVALID)
        if name == DAV_DISPLAYNAME:
            return "name", CalCalendarDeserializerDavProps._name(value.value)
        if name == APPLE_ICAL_CALENDAR_COLOR:
            return "color", CalCalendarDeserializerDavProps._color(value.value)
        if name == CALDAV_CALENDAR_DESCRIPTION:
            return "description", value.value or None
        if name == APPLE_ICAL_CALENDAR_ORDER:
            return "display_order", CalCalendarDeserializerDavProps._order(value.value)
        return "timezone", self._timezone(value.value)

    @staticmethod
    def _removed(name: DavName) -> tuple[str, Any]:
        """Return the field of the calendar a property removed changes, and its value once removed: no color nor
        description, a calendar in UTC and opaque (RFC 6638 section 9.1).

        :raises RequestException: ERROR_DAV_PROPERTY_NOT_WRITABLE for the name, required, or another property
        """
        if name == APPLE_ICAL_CALENDAR_COLOR:
            return "color", None
        if name == CALDAV_CALENDAR_DESCRIPTION:
            return "description", None
        if name == APPLE_ICAL_CALENDAR_ORDER:
            return "display_order", None
        if name == CALDAV_CALENDAR_TIMEZONE:
            return "timezone", CalCalendarDeserializerDavProps._DEFAULT_TIMEZONE
        if name == CALDAV_SCHEDULE_CALENDAR_TRANSP:
            return "include_in_freebusy", True
        raise RequestException(error=err.ERROR_DAV_PROPERTY_NOT_WRITABLE)

    @staticmethod
    def _order(order: str) -> int:
        """Return the position of the calendar, a number of 9 digits at most."""
        if not CalCalendarDeserializerDavProps._ORDER.fullmatch(order.strip()):
            raise RequestException(error=err.ERROR_DAV_PROPERTY_VALUE_INVALID)
        return int(order)

    @staticmethod
    def _name(name: str) -> str:
        """Return the name of the calendar, of 1 to 255 characters."""
        if not name or len(name) > CalCalendarDeserializerDavProps._NAME_MAX_CHARS:
            raise RequestException(error=err.ERROR_DAV_PROPERTY_VALUE_INVALID)
        return name

    @staticmethod
    def _color(color: str) -> str:
        """Return the color of the calendar, without the alpha of Apple."""
        if not CalCalendarDeserializerDavProps._COLOR.fullmatch(color):
            raise RequestException(error=err.ERROR_DAV_PROPERTY_VALUE_INVALID)
        return color[: CalCalendarDeserializerDavProps._COLOR_CHARS]

    def _timezone(self, vcalendar: str) -> str:
        """Return the name of the time zone of the VCALENDAR received, an IANA one."""
        try:
            name: str = self._timezone_deserializer.deserialize(vcalendar)
        except RequestException as ex:
            raise RequestException(error=err.ERROR_DAV_PROPERTY_VALUE_INVALID) from ex
        if name not in iana_tz_names():
            raise RequestException(error=err.ERROR_DAV_PROPERTY_VALUE_INVALID)
        return name
