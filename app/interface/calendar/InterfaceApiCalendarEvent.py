from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from app.module.calendar.imip.ImipSender import ImipSender
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.CalendarPermissionAction import CalendarPermissionAction
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.errors import ERROR_CALENDAR_ACCESS_DENIED, ERROR_CALENDAR_JSON_PARSE_FAILED
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_api
from app.interface.calendar.InterfaceApiCalendarBase import InterfaceApiCalendarBase

if TYPE_CHECKING:
    from app.module.calendar.imip.ImipMessage import ImipMessage
    from app.module.calendar.model.CalEvent import CalEvent


class InterfaceApiCalendarEvent(InterfaceApiCalendarBase):
    """Interface of the events of the REST API: their writing, the answers of the attendees and the new times
    they propose."""

    def create_event(self, calendar_key: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Create a new event in the given calendar, sending an iMIP invitation when it has attendees."""
        try:
            calendar_user: CalendarUser = self._calendar_user_for(calendar_key)
            event: CalEvent = self._event_deserializer.deserialize(body)
            organizer: CalOrganizer = CalOrganizer(email=calendar_user.owner.mail)
            created: CalEvent = self.module.create_event(calendar_user, calendar_key, event, organizer)
            ImipSender.send_all(
                self._mail_outgoing,
                self.module.build_imip_requests(calendar_user, created.require_key, self.settings),
            )
            return create_api_base_response(self._event_serializer.serialize(created), code=201)
        except RequestException as ex:
            logger_api.error("create_event failed for user %s calendar %s: %s", self.user.uid, calendar_key, ex)
            return create_api_base_response(None, ex.error)
        except (ValueError, KeyError) as exc:
            logger_api.error("Failed to parse event body for user %s calendar %s: %s", self.user.uid, calendar_key, exc)
            return create_api_base_response(None, ERROR_CALENDAR_JSON_PARSE_FAILED)

    def get_event(self, event_key: str) -> tuple[dict[str, Any], int]:
        """Get a single event by key."""
        try:
            calendar_user: CalendarUser = self._event_user_for(event_key)
            event: CalEvent = self.module.get_event(calendar_user, event_key)
            event_dict: dict[str, Any] = self._event_serializer.serialize(event)
            event_dict["rights"] = self._permissions_serializer.serialize(
                self.module.get_event_permissions(calendar_user, event_key),
            )
            return create_api_base_response(event_dict)
        except RequestException as ex:
            logger_api.error("get_event failed for user %s event %s: %s", self.user.uid, event_key, ex)
            return create_api_base_response(None, ex.error)

    def patch_event(self, event_key: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Apply partial updates to an event, sending an iMIP invitation when its organizer writes a new revision of
        it, or a reply when an attendee changes their answer."""
        try:
            calendar_user: CalendarUser = self._event_user_for(event_key)
            existing: CalEvent = self.module.get_event(calendar_user, event_key, action=CalendarPermissionAction.MODIFY)
            answer: AttendeeStatus | None = existing.attendance_status_for(calendar_user.owner.mail)
            event_update: CalEvent = self._event_deserializer.deserialize_with_update(existing, body)
            if "attendees" in body:
                # A form read before the answers of the attendees sends them back as they were
                self.module.keep_answers(calendar_user=calendar_user, stored=[existing], events=[event_update])
            organizer: CalOrganizer = CalOrganizer(email=calendar_user.owner.mail)
            updated: CalEvent = self.module.update_event(calendar_user, event_key, event_update, organizer)
            messages: list[ImipMessage | None] = []
            if calendar_user.organizes(updated):
                # The following occurrences of a series changed are a new object, and the series cut before them a new
                # revision (see CalendarSourceDb.split_event)
                if updated.uid != existing.uid:
                    messages.extend(self.module.build_imip_requests(calendar_user, event_key, self.settings))
                # A new revision only: the reminders and the TRANSP of the organizer are its own
                if updated.uid != existing.uid or updated.sequence > existing.sequence:
                    messages.extend(self.module.build_imip_requests(calendar_user, updated.require_key, self.settings))
                # The attendees taken off are told (RFC 6638 section 3.2.1.2); the ones the following occurrences cut
                # off leave out never received them, and the REQUEST of the series cut tells them
                if updated.uid == existing.uid:
                    messages.extend(self.module.build_imip_removal_cancels([(existing, updated)]))
            elif updated.attendance_status_for(calendar_user.owner.mail) != answer:
                # An attendee replies when their answer changed
                messages.append(self.module.build_imip_reply(updated, calendar_user))
            for imip_msg in messages:
                if imip_msg is not None:
                    ImipSender.send(self._mail_outgoing, imip_msg)
            return create_api_base_response(self._event_serializer.serialize(updated))
        except RequestException as ex:
            logger_api.error("patch_event failed for user %s event %s: %s", self.user.uid, event_key, ex)
            return create_api_base_response(None, ex.error)
        except (ValueError, KeyError) as exc:
            logger_api.error("Failed to parse patch body for user %s event %s: %s", self.user.uid, event_key, exc)
            return create_api_base_response(None, ERROR_CALENDAR_JSON_PARSE_FAILED)

    def set_attendance_status(self, event_key: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Set the current user's attendance status for an event.

        :param event_key: Opaque key of the event in the user's calendar.
        :param body: Validated request body with ``status`` (accepted / declined / tentative / delegated)
            and ``sequence``, the event revision the client was shown.
        :return: API envelope with the updated event, plus HTTP status code.
        """
        try:
            attendance: AttendeeStatus = AttendeeStatus(body["status"])
            recurrence_id: datetime | None = body.get("recurrence_id")
            calendar_user: CalendarUser = self._event_user_for(event_key)
            updated: CalEvent = self.module.set_attendance_status(
                calendar_user=calendar_user,
                event_key=event_key,
                status=attendance,
                sequence=body["sequence"],
                recurrence_id=recurrence_id,
            )
            imip_msg: ImipMessage | None = self.module.build_imip_reply(updated, calendar_user)
            if imip_msg is not None:
                ImipSender.send(self._mail_outgoing, imip_msg)
            return create_api_base_response(self._event_serializer.serialize(updated))
        except RequestException as ex:
            logger_api.error("set_attendance_status failed for user %s event %s: %s", self.user.uid, event_key, ex)
            return create_api_base_response(None, ex.error)
        except ValueError as exc:
            logger_api.error("Invalid attendance status value for event %s: %s", event_key, exc)
            return create_api_base_response(None, ERROR_CALENDAR_JSON_PARSE_FAILED)

    def propose_new_time(self, event_key: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Record the start the current user proposes for an event it is invited to, and send the organizer the
        COUNTER (RFC 5546 section 3.2.7).

        :param event_key: Opaque key of the event in the user's calendar.
        :param body: Validated request body with ``date_start`` (UTC), ``sequence``, the event revision the client
            was shown, and an optional ``recurrence_id``.
        :return: API envelope with the updated event, plus HTTP status code.
        """
        try:
            calendar_user: CalendarUser = self._event_user_for(event_key)
            updated: CalEvent = self.module.propose_new_time(
                calendar_user=calendar_user,
                event_key=event_key,
                date_start=body["date_start"],
                sequence=body["sequence"],
                recurrence_id=body.get("recurrence_id"),
            )
            imip_msg: ImipMessage | None = self.module.build_imip_counter(updated, calendar_user)
            if imip_msg is not None:
                ImipSender.send(self._mail_outgoing, imip_msg)
            return create_api_base_response(self._event_serializer.serialize(updated))
        except RequestException as ex:
            logger_api.error("propose_new_time failed for user %s event %s: %s", self.user.uid, event_key, ex)
            return create_api_base_response(None, ex.error)

    def decline_new_time(self, event_key: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Decline the start an attendee proposed for an event the current user organizes, and send the attendee the
        DECLINECOUNTER (RFC 5546 section 3.2.8).

        :param event_key: Opaque key of the event in the user's calendar.
        :param body: Validated request body with ``attendee``, the address of the attendee, and an optional
            ``recurrence_id``.
        :return: API envelope with the updated event, plus HTTP status code.
        """
        try:
            updated: CalEvent = self.module.answer_proposal(
                calendar_user=self._event_user_for(event_key),
                event_key=event_key,
                attendee_email=body["attendee"],
                accept=False,
                recurrence_id=body.get("recurrence_id"),
            )
            imip_msg: ImipMessage | None = self.module.build_imip_decline_counter(updated, body["attendee"])
            if imip_msg is not None:
                ImipSender.send(self._mail_outgoing, imip_msg)
            return create_api_base_response(self._event_serializer.serialize(updated))
        except RequestException as ex:
            logger_api.error("decline_new_time failed for user %s event %s: %s", self.user.uid, event_key, ex)
            return create_api_base_response(None, ex.error)

    def accept_new_time(self, event_key: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Move an event the current user organizes to the start an attendee proposed, and send the attendees the
        REQUEST of the new revision (RFC 5546 section 3.2.7).

        :param event_key: Opaque key of the event in the user's calendar.
        :param body: Validated request body with ``attendee``, the address of the attendee, and an optional
            ``recurrence_id``.
        :return: API envelope with the event moved, plus HTTP status code.
        """
        try:
            calendar_user: CalendarUser = self._event_user_for(event_key)
            updated: CalEvent = self.module.answer_proposal(
                calendar_user=calendar_user,
                event_key=event_key,
                attendee_email=body["attendee"],
                accept=True,
                recurrence_id=body.get("recurrence_id"),
            )
            ImipSender.send_all(
                self._mail_outgoing,
                self.module.build_imip_requests(calendar_user, updated.require_key, self.settings),
            )
            return create_api_base_response(self._event_serializer.serialize(updated))
        except RequestException as ex:
            logger_api.error("accept_new_time failed for user %s event %s: %s", self.user.uid, event_key, ex)
            return create_api_base_response(None, ex.error)

    def delete_event(self, event_key: str) -> tuple[dict[str, Any], int]:
        """Delete an event, sending an iMIP cancellation to attendees when the organizer deletes it. An invitation its
        attendee deletes is declined first (RFC 6638 section 3.2.2.4), as DAV does, the organizer receiving the REPLY
        once it is deleted: a delegate allowed to delete the event but not to answer for its owner deletes it without
        answering, another failure of the answer deletes nothing."""
        try:
            calendar_user: CalendarUser = self._event_user_for(event_key)
            # Read as the user sees it: an event the share hides is unknown, 404, one shown masked declines nothing
            event: CalEvent = self.module.get_event(calendar_user, event_key)
            refused: bool = False
            # A delegate not allowed to delete answers nothing: its deletion is refused below
            if self.module.declined_by_removal(calendar_user=calendar_user, event=event) and (
                self.module.get_event_permissions(calendar_user, event_key).can_delete
            ):
                try:
                    self.module.set_attendance_status(
                        calendar_user, event_key=event_key, status=AttendeeStatus.DECLINED, sequence=event.sequence
                    )
                except RequestException as ex:
                    if ex.error is not ERROR_CALENDAR_ACCESS_DENIED:
                        raise
                    refused = True
            cancelled: CalEvent | None = self.module.delete_event(calendar_user, event_key)
            imip_msg: ImipMessage | None = None
            if cancelled is not None:
                imip_msg = self.module.build_imip_cancel(cancelled)
            # The REPLY declining an invitation goes as the DAV server sends it, unless the answer is refused
            elif not refused and not calendar_user.organizes(event):
                imip_msg = self.module.build_imip_decline(event, calendar_user)
            if imip_msg is not None:
                ImipSender.send(self._mail_outgoing, imip_msg)
            return create_api_base_response(None)
        except RequestException as ex:
            logger_api.error("delete_event failed for user %s event %s: %s", self.user.uid, event_key, ex)
            return create_api_base_response(None, ex.error)

    def get_events(self, key: str | None, query_args: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """List events in a calendar, applying optional date range and search filters.

        When no dates are provided and there is no search query, defaults to the current calendar day (UTC).

        :param key: Calendar key, or None to query all user calendars.
        :param query_args: Parsed query arguments: ``start_date_time``, ``end_date_time``, ``search``,
            ``only_subscribe`` (all optional).
        :return: API envelope with ``events`` list and ``total_count``, plus HTTP status code.
        """
        try:
            start: datetime | None = query_args.get("start_date_time")
            end: datetime | None = query_args.get("end_date_time")
            search: str | None = query_args.get("search")
            if search is None and start is None and end is None:
                today = datetime.now(timezone.utc).date()
                start = datetime(today.year, today.month, today.day, 0, 0, 0, tzinfo=timezone.utc)
                end = datetime(today.year, today.month, today.day, 23, 59, 59, tzinfo=timezone.utc)
            calendar_user: CalendarUser = self._calendar_user_for(key) if key else CalendarUser(user=self.user, owner=self.user)
            subscribed_keys: set[str] | None = self._subscribed_calendar_keys() if query_args.get("only_subscribe") else None
            events: list[CalEvent] = self.module.get_all_events(calendar_user, start, end, search, key, subscribed_keys)
            event_list: list[dict[str, Any]] = self._events_serializer.serialize(events)
            return create_api_base_response({"events": event_list, "total_count": len(event_list)})
        except RequestException as ex:
            logger_api.error("get_events failed for user %s, calendar %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def _subscribed_calendar_keys(self) -> set[str]:
        """Return the calendar keys displayed under folders.CALENDAR (any of OWNER/SUBS/EXT/...).

        ``folders`` is the raw JSON blob from sogo_user_profile: ``{"CALENDAR": {"OWNER": {key: {"display": bool}, ...},
        "SUBS": {key: {"display": bool, "name": str}, ...}, ...}}`` (an entry may still be a bare bool in
        the legacy format).
        Only the "CALENDAR" branch is relevant here; every sub-group is scanned generically so a
        calendar counts as subscribed regardless of which group (owned, shared, external) it lives in.
        """
        calendar_groups: dict[str, Any] = self.user.folders.get("CALENDAR", {})
        return {
            calendar_key
            for group in calendar_groups.values()
            if isinstance(group, dict)
            for calendar_key, entry in group.items()
            if entry is True or (isinstance(entry, dict) and entry.get("display") is True)
        }
