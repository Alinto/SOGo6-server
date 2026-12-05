from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from app.module.calendar.imip.ImipEmailBuilder import ImipEmailBuilder
from app.utils import constants as cs
from app.utils.logger.logger import logger_calendar

if TYPE_CHECKING:
    from email.message import EmailMessage

    from app.module.calendar.imip.ImipMessage import ImipMessage
    from app.module.mail.ModuleMailOutgoing import ModuleMailOutgoing


class ImipSender:
    """Sends the iMIP messages through the mail module the interface hands over."""

    @staticmethod
    def send(mail_outgoing: ModuleMailOutgoing, imip_msg: ImipMessage) -> None:
        """Send an iMIP message to each attendee individually, best-effort.

        iTIP delivers one copy per recipient: the To header then matches the actual recipient and a
        single unreachable address cannot sink the whole batch. The iCalendar payload still lists
        every attendee, as the standard requires. A delivery failure must never break the calendar
        operation that produced it - the event is already persisted, the invitation is a side effect.
        Errors are logged and swallowed per recipient.
        """
        for recipient in imip_msg.to_emails:
            try:
                single: ImipMessage = replace(imip_msg, to_emails=[recipient])
                email_message: EmailMessage = ImipEmailBuilder.build_email(single)
                mail_outgoing.send_raw_message(cs.DEFAULT_IDENTITY_KEY_VALUE, email_message)
            except Exception:  # pylint: disable=broad-exception-caught
                logger_calendar.exception(
                    "iMIP %s send failed for event %s to %s",
                    imip_msg.method.value, imip_msg.event.uid, recipient,
                )
