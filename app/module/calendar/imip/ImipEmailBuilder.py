"""Turns an ImipMessage into the RFC 6047 email that carries it (text/calendar; method=...)."""
from __future__ import annotations

from email.message import EmailMessage
from typing import TYPE_CHECKING

from app.module.calendar.CalendarConst import (
    IMIP_SUBJECT_PREFIX_CANCEL,
    IMIP_SUBJECT_PREFIX_PROPOSAL,
    IMIP_SUBJECT_PREFIX_PROPOSAL_DECLINE,
    IMIP_SUBJECT_PREFIX_REPLY,
    IMIP_SUBJECT_PREFIX_REQUEST,
)
from app.module.calendar.imip.ImipEmailTemplate import ImipEmailTemplate
from app.module.calendar.imip.ImipMethod import ImipMethod

if TYPE_CHECKING:
    from app.module.calendar.imip.ImipMessage import ImipMessage

# Media types a file of an event cannot be attached as: their parts are not encoded in base64
_NOT_ENCODED: frozenset[str] = frozenset({"message", "multipart"})
# Subject prefix per method - the human-facing hint, the machine part is the text/calendar body.
_SUBJECT_PREFIX: dict[ImipMethod, str] = {
    ImipMethod.REQUEST: IMIP_SUBJECT_PREFIX_REQUEST,
    ImipMethod.REPLY: IMIP_SUBJECT_PREFIX_REPLY,
    ImipMethod.CANCEL: IMIP_SUBJECT_PREFIX_CANCEL,
    ImipMethod.COUNTER: IMIP_SUBJECT_PREFIX_PROPOSAL,
    ImipMethod.DECLINECOUNTER: IMIP_SUBJECT_PREFIX_PROPOSAL_DECLINE,
}


class ImipEmailBuilder:
    """Builds the outgoing email (multipart/alternative: text/plain + text/html + text/calendar, then the files of a
    REQUEST in a multipart/mixed) for an iMIP message."""

    @staticmethod
    def build_email(message: ImipMessage) -> EmailMessage:
        """Wrap an ImipMessage in an RFC 6047 email ready for the outgoing mail client.

        The body is a multipart/alternative, as most senders of invitations write it: the text and the HTML
        a mail client shows (see ImipEmailTemplate), then the iCalendar object itself (``text/calendar``
        carrying the iTIP ``method`` and ``component`` parameters), which calendar-aware clients render the
        invitation from. The calendar part has no file name: the webmail of SOGo takes a named part for an attachment
        and would no longer read the invitation (ModuleMail.get_mail_detail). The files a REQUEST carries follow it in
        a multipart/mixed, each one with the Content-ID its ATTACH cites (RFC 6047 section 5.1): every mail client
        lists them, whereas some take the parts of a multipart/related for resources of the message.

        :param message: the iMIP message to deliver (method, ical_content, from/to).
        :return: the email to hand to ``ClientOutgoing.send_mail``.
        """
        email_message: EmailMessage = EmailMessage()
        email_message["From"] = message.from_email
        email_message["To"] = ", ".join(message.to_emails)
        title: str = message.event.title or message.event.uid or "Untitled"
        email_message["Subject"] = f"{_SUBJECT_PREFIX[message.method]}: {title}"
        email_message.set_content(ImipEmailTemplate.text(message=message, title=title))
        email_message.add_alternative(ImipEmailTemplate.html(message=message, title=title), subtype="html")
        email_message.add_alternative(
            message.ical_content,
            subtype="calendar",
            params={"method": message.method.value, "component": "VEVENT"},
        )
        if message.files.attached:
            email_message.make_mixed()
            for attached in message.files.attached:
                maintype: str
                subtype: str
                maintype, _, subtype = attached.file.mime_type.partition("/")
                # A message or a multipart attached is never encoded in base64 (RFC 2046 section 5.2.1): sent as bytes
                if maintype in _NOT_ENCODED:
                    maintype, subtype = "application", "octet-stream"
                email_message.add_attachment(
                    attached.data,
                    maintype=maintype,
                    subtype=subtype,
                    filename=attached.file.filename,
                    cid=f"<{attached.content_id}>",
                )
        return email_message
