from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from app.module.calendar.model.CalAttachment import CalAttachment
from app.module.calendar.serializer.CalObjectDeserializerIcal import CalObjectDeserializerIcal

if TYPE_CHECKING:
    from app.module.calendar.model.CalAttendee import CalAttendee
    from app.module.calendar.model.CalEvent import CalEvent


class CalObjectDeserializerIcalApple(CalObjectDeserializerIcal):
    """Deserializes the objects Apple Calendar writes, which rewrites the parameters of the attendees of the copy of an
    attendee, and the link of an event it is shown as its URL."""

    @staticmethod
    def link_shown_as_url(event: CalEvent) -> CalAttachment | None:
        """Return the link Apple Calendar is shown as the URL of an event, as it shows a link there only: the first web
        page attached (an http or https URL, of no type or HTML), for an event without URL; None otherwise. A document
        attached by its URL stays a file to download."""
        if event.url:
            return None
        return next(
            (
                attachment
                for attachment in event.attachments
                if attachment.data is None
                and (attachment.url or "").lower().startswith(("http://", "https://"))
                and attachment.mime_type in (None, "text/html")
            ),
            None,
        )

    @staticmethod
    def with_link_as_url(event: CalEvent) -> CalEvent:
        """Return an event as Apple Calendar is shown it, its link as its URL (see link_shown_as_url), taken out of its
        attachments; the event itself without such a link. _give_back_shown gives it back."""
        link: CalAttachment | None = CalObjectDeserializerIcalApple.link_shown_as_url(event)
        if link is None:
            return event
        return replace(
            event, url=link.url, attachments=[attachment for attachment in event.attachments if attachment is not link]
        )

    def _give_back_shown(self, stored: CalEvent, written: CalEvent) -> None:
        """Give back as the link of a component the URL Apple Calendar writes, shown the link there (see
        with_link_as_url): at the place of the link among its attachments, changed if the URL changed. A URL
        removed removes the link; a component written without URL, from a version read before, keeps its attachments.

        :param stored: The component replaced, or the series for a new occurrence
        :type stored: CalEvent
        :param written: The component Apple Calendar writes, changed in place
        :type written: CalEvent
        """
        link: CalAttachment | None = CalObjectDeserializerIcalApple.link_shown_as_url(stored)
        if link is None or written.url is None:
            return
        if all(attachment.url != written.url for attachment in written.attachments):
            attachments: list[CalAttachment] = list(written.attachments)
            attachments.insert(
                stored.attachments.index(link), link if written.url == link.url else CalAttachment(url=written.url)
            )
            written.attachments = attachments
        written.url = None

    def _keep_rewritten_by_attendee(self, stored: CalEvent, written: CalEvent) -> None:
        """Give back to a component of the copy of an attendee the CUTYPE and the RSVP of its attendees: Apple Calendar
        answers with CUTYPE=UNKNOWN and without RSVP. The other parameters are taken, the answer of the user among
        them.

        :param stored: The component replaced, or the series for a new occurrence
        :type stored: CalEvent
        :param written: The component Apple Calendar writes, changed in place
        :type written: CalEvent
        """
        attendees: list[CalAttendee] = []
        for attendee in written.attendees:
            kept: CalAttendee | None = stored.attendee_for(attendee.email)
            attendees.append(
                attendee
                if kept is None
                else replace(attendee, cutype=kept.cutype, cutype_explicit=kept.cutype_explicit, rsvp=kept.rsvp)
            )
        written.attendees = attendees
