from __future__ import annotations

import copy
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
    def send_all(mail_outgoing: ModuleMailOutgoing, imip_msgs: list[ImipMessage]) -> None:
        """Send each iMIP message of a list (see send)."""
        for imip_msg in imip_msgs:
            ImipSender.send(mail_outgoing, imip_msg)

    @staticmethod
    def send(mail_outgoing: ModuleMailOutgoing, imip_msg: ImipMessage) -> None:
        """Send an iMIP message to each attendee individually, best-effort.

        iTIP delivers one copy per recipient: the To header then matches the actual recipient and a
        single unreachable address cannot sink the whole batch. The iCalendar payload still lists
        every attendee, as the standard requires. The mail is built once, its files encoded once: each
        recipient gets a copy of it with its own To header. A delivery failure must never break the calendar
        operation that produced it - the event is already persisted, the invitation is a side effect. Errors
        are logged and swallowed per recipient.
        """
        try:
            built: EmailMessage = ImipEmailBuilder.build_email(replace(imip_msg, to_emails=imip_msg.to_emails[:1]))
        except Exception:  # pylint: disable=broad-exception-caught
            logger_calendar.exception("iMIP %s not built for event %s", imip_msg.method.value, imip_msg.event.uid)
            return
        for recipient in imip_msg.to_emails:
            try:
                email_message: EmailMessage = copy.deepcopy(built)
                email_message.replace_header("To", recipient)
                mail_outgoing.send_raw_message(cs.DEFAULT_IDENTITY_KEY_VALUE, email_message)
            except Exception:  # pylint: disable=broad-exception-caught
                logger_calendar.exception(
                    "iMIP %s send failed for event %s to %s",
                    imip_msg.method.value, imip_msg.event.uid, recipient,
                )
