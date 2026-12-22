from __future__ import annotations

import dataclasses
from datetime import timedelta
from typing import TYPE_CHECKING

from app.module.calendar.CalendarConst import MAX_EVENT_ICS_OCCURRENCES
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.serializer.CalEventsDeserializer import CalEventsDeserializer
from app.utils import errors as err
from app.utils.exceptions import BugException, RequestException

if TYPE_CHECKING:
    from datetime import datetime

    from app.module.calendar.model.CalAttendee import CalAttendee
    from app.module.calendar.model.CalendarUser import CalendarUser
    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.serializer.CalEventsDeserializerIcal import CalEventsDeserializerIcal


class CalObjectDeserializerIcal(CalEventsDeserializer[str]):
    """Deserializes the VCALENDAR of one event and its modified occurrences, or of one task, as a client of a calendar
    keeps it (RFC 4791 section 4.1): the reverse of CalObjectSerializerIcal. Delegates the components to an injected
    CalEventsDeserializerIcal. A client that rewrites the copy of an attendee without the user changing it has its
    own subclass, which overrides _keep_rewritten_by_attendee (see CalObjectDeserializerIcalApple,
    CalObjectDeserializerIcalOutlook): this one reads the iCalendar of the RFCs.
    """

    def __init__(
        self, events_deserializer: CalEventsDeserializerIcal, calendar_user: CalendarUser | None = None
    ) -> None:
        self._events_deserializer: CalEventsDeserializerIcal = events_deserializer
        # The user writing the object, who organizes it or answers on its copy: None for an object read alone
        self._calendar_user: CalendarUser | None = calendar_user

    def deserialize(self, text: str) -> list[CalEvent]:  # pylint: disable=arguments-renamed
        """
        Return the components of the VCALENDAR, but its time zones: an event, a task, or a series then its modified
        occurrences by RECURRENCE-ID.

        :raises RequestException: ERROR_CALENDAR_ICS_PARSE_FAILED for a text that is not iCalendar, without component
            or with a component without UID; ERROR_CALENDAR_ICS_EVENTS_INVALID for components of several UIDs or
            types, two series or two occurrences of one RECURRENCE-ID; ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED for
            occurrences without series, of a series without recurrence rule or of a task, or more than
            MAX_EVENT_ICS_OCCURRENCES of them
        :return: The components, the series first: never empty
        :rtype: list[CalEvent]
        """
        return self._components(text=text, with_series=True)

    def _components(self, text: str, with_series: bool) -> list[CalEvent]:
        """Return the components of the VCALENDAR as deserialize does. Without series, they are the occurrences of an
        invitation to some of them only: a series is refused (ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED)."""
        events: list[CalEvent] = self._events_deserializer.deserialize(text)
        if not events or not all(event.uid for event in events):
            raise RequestException(error=err.ERROR_CALENDAR_ICS_PARSE_FAILED)
        if len({(event.uid, event.component_type) for event in events}) > 1:
            raise RequestException(error=err.ERROR_CALENDAR_ICS_EVENTS_INVALID)
        series: list[CalEvent] = [event for event in events if event.recurrence_id is None]
        occurrences: list[CalEvent] = sorted(
            (event for event in events if event.recurrence_id is not None),
            key=lambda event: event.require_recurrence_id,
        )
        if len(series) > 1 or len({event.recurrence_id for event in occurrences}) < len(occurrences):
            raise RequestException(error=err.ERROR_CALENDAR_ICS_EVENTS_INVALID)
        if len(occurrences) > MAX_EVENT_ICS_OCCURRENCES:
            raise RequestException(error=err.ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED)
        if not with_series:
            if series:
                raise RequestException(error=err.ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED)
        elif occurrences and (
            not series or series[0].recurrence_rule is None or series[0].component_type == ComponentType.TASK
        ):
            raise RequestException(error=err.ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED)
        return series + occurrences

    def deserialize_with_update(self, origin: list[CalEvent], update: str | list[CalEvent]) -> list[CalEvent]:
        """
        Apply the VCALENDAR of an event to its stored components, as CalEventDeserializerDict.deserialize_with_update
        does for one event: each component received on the stored one of its RECURRENCE-ID, a new occurrence on the
        series, which the calendar module then writes as "this occurrence". A stored component keeps what the
        iCalendar does not hold (see _applied), and the series the slots of its detached occurrences still received,
        which the database keeps in its EXDATE without serving them (see CalEventsSerializerIcal). The occurrences of
        an invitation to some of them only, stored without series, each take their own component. Components already
        read replace the stored ones as they are.

        :param origin: The stored components of the event, the series first then its detached occurrences, or the
            occurrences of an invitation to some of them only
        :type origin: list[CalEvent]
        :param update: The VCALENDAR received, or its components
        :type update: str | list[CalEvent]
        :raises RequestException: the errors of deserialize; ERROR_CALENDAR_EVENT_DUPLICATE for another UID,
            ERROR_CALENDAR_EVENT_TYPE_CHANGED for a task replacing an event or the reverse,
            ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED for a series or an unknown occurrence received for stored
            occurrences without series, or for a series moved with a detached occurrence named at its former slot,
            or neither sent nor excluded (see _origins)
        :raises BugException: for an event without stored components
        :return: The components updated, the series first then the occurrences received by RECURRENCE-ID
        :rtype: list[CalEvent]
        """
        if isinstance(update, list):
            return update
        if not origin:
            raise BugException("An event is updated from its stored components")
        stored: list[CalEvent] = origin
        with_series: bool = stored[0].recurrence_id is None
        received: list[CalEvent] = self._components(text=update, with_series=with_series)
        if received[0].uid != stored[0].uid:
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_DUPLICATE)
        if received[0].component_type != stored[0].component_type:
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_TYPE_CHANGED)
        by_slot: dict[datetime | None, CalEvent] = {component.recurrence_id: component for component in stored}
        if not with_series:
            if any(component.recurrence_id not in by_slot for component in received):
                raise RequestException(error=err.ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED)
            return self._given_back(
                stored=stored,
                updated=[
                    CalObjectDeserializerIcal._applied(stored=by_slot[component.recurrence_id], received=component)
                    for component in received
                ],
            )
        series: CalEvent = stored[0]
        origins: dict[datetime | None, datetime | None] = CalObjectDeserializerIcal._origins(
            stored=stored, received=received
        )
        updated: list[CalEvent] = [
            CalObjectDeserializerIcal._applied(
                stored=by_slot.get(origins[component.recurrence_id], series), received=component
            )
            for component in received
        ]
        moved: timedelta = CalObjectDeserializerIcal._moved(series=series, received=received[0])
        CalObjectDeserializerIcal._follow_series(
            series=series, by_slot=by_slot, origins=origins, occurrences=updated[1:], moved=moved
        )
        # An occurrence detached for the answers of its attendees alone, which a client may not have read yet, stays
        # unless the client excludes its slot: its answers are kept, and its slot, out of the series, is not reinstated
        sent: set[datetime | None] = set(origins.values())
        answered: list[CalEvent] = [
            occurrence
            for occurrence in stored[1:]
            if occurrence.recurrence_id not in sent
            and occurrence.recurrence_id not in received[0].recurrence_exceptions
            and CalObjectDeserializerIcal._answers_only(series=series, occurrence=occurrence)
        ]
        updated += [dataclasses.replace(occurrence) for occurrence in answered]
        kept: set[datetime | None] = (sent | {occurrence.recurrence_id for occurrence in answered}) & set(by_slot)
        exceptions: list[datetime] = list(updated[0].recurrence_exceptions)
        exceptions += [
            slot + moved for slot in series.recurrence_exceptions if slot in kept and slot + moved not in exceptions
        ]
        # The same slots in another order are a change of the recurrence for the calendar module
        if set(exceptions) == set(series.recurrence_exceptions):
            exceptions = list(series.recurrence_exceptions)
        updated[0].recurrence_exceptions = exceptions
        return self._given_back(stored=stored, updated=updated)

    def _given_back(self, stored: list[CalEvent], updated: list[CalEvent]) -> list[CalEvent]:
        """Give back to each component what its client was shown otherwise (see _give_back_shown), and to each
        component of the copy of an attendee what its client rewrites (see _keep_rewritten_by_attendee), compared with
        the stored one of its RECURRENCE-ID, or the series for a new occurrence. The components of an object the user
        organizes, or of an object read without user, are otherwise taken as received."""
        by_slot: dict[datetime | None, CalEvent] = {component.recurrence_id: component for component in stored}
        for component in updated:
            replaced: CalEvent = by_slot.get(component.recurrence_id, stored[0])
            self._give_back_shown(stored=replaced, written=component)
            if (
                self._calendar_user is not None
                and replaced.organizer is not None
                and not self._calendar_user.organizes(replaced)
            ):
                self._keep_rewritten_by_attendee(stored=replaced, written=component)
        return updated

    # pylint: disable-next=unused-argument
    def _give_back_shown(self, stored: CalEvent, written: CalEvent) -> None:
        """Give back to a component what its client was shown otherwise than stored (see
        InterfaceDavCalendar._shown). A client reading the iCalendar of the RFCs is shown each component as stored:
        the subclass of a client shown otherwise overrides this.

        :param stored: The component replaced, or the series for a new occurrence
        :type stored: CalEvent
        :param written: The component the client writes, changed in place
        :type written: CalEvent
        """

    # pylint: disable-next=unused-argument
    def _keep_rewritten_by_attendee(self, stored: CalEvent, written: CalEvent) -> None:
        """Give back to a component of the copy of an attendee what its client rewrites without the user changing it,
        the calendar module refusing any change of the content of the organizer (RFC 6638 section 3.2.2.1). A client
        writing the iCalendar of the RFCs rewrites nothing: the subclass of a client that does overrides this.

        :param stored: The component replaced, or the series for a new occurrence
        :type stored: CalEvent
        :param written: The component the client writes, changed in place
        :type written: CalEvent
        """

    @staticmethod
    def _moved(series: CalEvent, received: CalEvent) -> timedelta:
        """Return how much a series received moves from the stored one, nothing for a series without start."""
        if series.date_start is None or received.date_start is None:
            return timedelta(0)
        return received.date_start - series.date_start

    @staticmethod
    def _origins(stored: list[CalEvent], received: list[CalEvent]) -> dict[datetime | None, datetime | None]:
        """Return the stored slot each component received names: a client moving a series names its detached
        occurrences at their slots moved as much (RFC 5545 section 3.8.4.4), the slot of a new occurrence is its own.

        :raises RequestException: ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED for a series moved with a detached
            occurrence named at its former slot, or neither sent nor excluded: the slots would no longer match
        """
        moved: timedelta = CalObjectDeserializerIcal._moved(series=stored[0], received=received[0])
        detached: set[datetime | None] = {occurrence.recurrence_id for occurrence in stored[1:]}
        origins: dict[datetime | None, datetime | None] = {None: None}
        for component in received[1:]:
            slot: datetime = component.require_recurrence_id
            if moved and slot - moved in detached:
                origins[slot] = slot - moved
            elif moved and slot in detached:
                raise RequestException(error=err.ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED)
            else:
                origins[slot] = slot
        excluded: set[datetime] = {slot - moved for slot in received[0].recurrence_exceptions}
        if moved and any(slot not in origins.values() and slot not in excluded for slot in detached):
            raise RequestException(error=err.ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED)
        return origins

    @staticmethod
    def _follow_series(
        series: CalEvent,
        by_slot: dict[datetime | None, CalEvent],
        origins: dict[datetime | None, datetime | None],
        occurrences: list[CalEvent],
        moved: timedelta,
    ) -> None:
        """Move with a series moved its occurrences detached for answers alone, which are occurrences of the series, a
        client sending them at the time they had; an occurrence the client moves too keeps the time it gives.

        :param series: The stored series
        :type series: CalEvent
        :param by_slot: The stored components by slot
        :type by_slot: dict[datetime | None, CalEvent]
        :param origins: The stored slot each component received names (see _origins)
        :type origins: dict[datetime | None, datetime | None]
        :param occurrences: The occurrences received, changed in place
        :type occurrences: list[CalEvent]
        :param moved: How much the series moves
        :type moved: timedelta
        """
        if not moved:
            return
        for occurrence in occurrences:
            detached: CalEvent | None = by_slot.get(origins[occurrence.recurrence_id])
            if (
                detached is not None
                and (occurrence.date_start, occurrence.date_end) == (detached.date_start, detached.date_end)
                and CalObjectDeserializerIcal._answers_only(series=series, occurrence=detached)
            ):
                occurrence.date_start = detached.require_date_start + moved
                occurrence.date_end = detached.require_date_end + moved

    @staticmethod
    def _answers_only(series: CalEvent, occurrence: CalEvent) -> bool:
        """Return whether a detached occurrence differs from its series at its slot only by the answers of its
        attendees: one the server detached for an answer to this occurrence alone."""
        slot: datetime = occurrence.require_recurrence_id
        at_slot: CalEvent = dataclasses.replace(
            series,
            date_start=slot,
            date_end=slot + series.duration,
            recurrence_rule=None,
            recurrence_exceptions=[],
            sequence=occurrence.sequence,
            attendees=CalObjectDeserializerIcal._unanswered(series.attendees),
        )
        # The database keeps in a detached occurrence the EXDATE of its series when it was detached, never served
        return not at_slot.has_revision_changes(
            dataclasses.replace(
                occurrence,
                recurrence_exceptions=[],
                attendees=CalObjectDeserializerIcal._unanswered(occurrence.attendees),
            )
        )

    @staticmethod
    def _unanswered(attendees: list[CalAttendee]) -> list[CalAttendee]:
        """Return the attendees without their answers, the start they propose and the revision of their last answer."""
        return [
            dataclasses.replace(
                attendee,
                status=AttendeeStatus.NEEDS_ACTION,
                proposed_date_start=None,
                reply_sequence=None,
                reply_dtstamp=None,
            )
            for attendee in attendees
        ]

    @staticmethod
    def _applied(stored: CalEvent, received: CalEvent) -> CalEvent:
        """Return a stored component taking a component received. It keeps what the iCalendar does not hold: its key,
        its calendar and its name, its conference, the revision and the date of the last answer of each attendee, the
        order of its attendees, which the order of the ATTENDEE properties does not give, its organizer when the
        component names none, and for a detached occurrence the exceptions of its series, which the database keeps in
        it without serving them (see CalEventSerializerIcal)."""
        update: CalEvent = dataclasses.replace(stored)
        update.apply_organizer_content(received)
        update.reminders = received.reminders
        update.show_as = received.show_as
        # Resolved by the calendar module, which never takes them as they are (see EventFileProcessor)
        update.files_cited = received.files_cited
        update.organizer = received.organizer or stored.organizer
        update.recurrence_id = received.recurrence_id
        if stored.recurrence_id is not None:
            update.recurrence_exceptions = stored.recurrence_exceptions
        answers: dict[str, CalAttendee] = {attendee.email: attendee for attendee in stored.attendees}
        order: dict[str, int] = {email: index for index, email in enumerate(answers)}
        attendees: list[CalAttendee] = sorted(
            received.attendees, key=lambda attendee: order.get(attendee.email, len(order))
        )
        update.attendees = [
            (
                attendee
                if attendee.email not in answers
                else dataclasses.replace(
                    attendee,
                    reply_sequence=answers[attendee.email].reply_sequence,
                    reply_dtstamp=answers[attendee.email].reply_dtstamp,
                )
            )
            for attendee in attendees
        ]
        return update
