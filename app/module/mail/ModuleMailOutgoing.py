from __future__ import annotations
from typing import TYPE_CHECKING

from email.message import EmailMessage
from email.utils import make_msgid, formatdate, parseaddr

from app.manager.outgoing.ClientOutgoing import ClientOutgoing
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.maths.crypto_utils import decrypt_password
from app.utils.module.importManager import import_and_instantiate_manager
from app.utils.logger.logger import logger_mail_server
from app.utils.strings import get_domain_from_mail

if TYPE_CHECKING:
    from app.auth.User import User
    from app.config.settings.DomainSettings import MailSettingsObj
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.module.mail.crypto.ModuleMailCrypto import ModuleMailCrypto


REGISTRY_MANAGER: dict[str, str] = {
    "smtp": "ClientSmtp",
    "sendmail": "ClientSendmail",
}


class ModuleMailOutgoing:
    """
    Module to handle outgoing mail operations using different client implementations
    (SMTP, Sendmail, ...).
    """

    def __init__(self, user: User, mail_settings: MailSettingsObj, process_setting: ProcessSetting) -> None:
        self.user = user
        self.mail_settings = mail_settings
        self.process_setting = process_setting

    def _get_outgoing_conf(self, account_id: str, is_system:bool = False) -> dict:
        """Build the outgoing client configuration for the given account.

        For the main account (DEFAULT_IDENTITY_KEY_VALUE), use domain SMTP settings
        and the user's outgoing login. For external accounts, use the account's
        mail_outgoing config.

        :param account_id: Account identifier (DEFAULT_IDENTITY_KEY_VALUE or external id)
        :type account_id: str
        :param is_system: True if the message is a system message (notificaiton, noreply...)
        :type is_system: bool
        :return: Configuration dict with keys 'type', 'username', 'password', 'args'
        :rtype: dict
        :raises RequestException: If the external account is not found
        """
        conf: dict = {}

        if account_id == cs.DEFAULT_IDENTITY_KEY_VALUE:
            outgoing_type = self.mail_settings.SOGO_D_MAIL_OUTGOING_TYPE

            conf["username"] = self.user.login_mail_outgoing
            conf["password"] = self.user.password
            conf["type"] = outgoing_type

            if outgoing_type == "smtp":
                # Use master credentials if enabled
                if is_system and self.mail_settings.SOGO_D_SMTP_MASTER_ENABLED:
                    conf["username"] = self.mail_settings.SOGO_D_SMTP_MASTER_LOGIN
                    conf["password"] = decrypt_password(self.mail_settings.SOGO_D_SMTP_MASTER_PWD, self.process_setting.SOGO_AES_ENC_KEY)
                    conf["authname"] = self.user.login_mail_outgoing
                else:
                    conf["authname"] = ""

                conf["args"] = {
                    "server": self.mail_settings.SOGO_D_SMTP_SERVER,
                    "port": self.mail_settings.SOGO_D_SMTP_PORT,
                    "encryption": self.mail_settings.SOGO_D_SMTP_ENCRYPTION,
                    "auth_mech": self.mail_settings.SOGO_D_SMTP_AUTH_MECH,
                    "check_cert": self.mail_settings.SOGO_D_SMTP_CHECK_CERT,
                    "ca_path": self.mail_settings.SOGO_D_SMTP_CA_PATH,
                    "timeout": self.mail_settings.SOGO_D_SMTP_TIMEOUT,
                }
            else:
                # sendmail and future mechanisms: no connection args needed
                conf["args"] = {}
                conf["authname"] = ""

        else:
            if not self.user.profile.external_accounts or account_id not in self.user.profile.external_accounts:
                raise RequestException(
                    err.ERROR_EXTERNAL_ACCOUNT_NOT_FOUND.m,
                    error=err.ERROR_EXTERNAL_ACCOUNT_NOT_FOUND
                )

            ext_account: dict = self.user.profile.external_accounts[account_id]
            outgoing_conf: dict = ext_account["mail_outgoing"]

            conf["type"] = outgoing_conf["type"]
            conf["username"] = outgoing_conf["username"]
            conf["password"] = decrypt_password(outgoing_conf["password"], self.process_setting.SOGO_AES_ENC_KEY)
            conf["authname"] = ""
            conf["args"] = {
                "server": outgoing_conf["server"],
                "port": outgoing_conf["port"],
                "encryption": outgoing_conf["encryption"],
                "auth_mech": outgoing_conf["auth_mech"],
                # External server chosen by the user: always verified against the system CAs
                "check_cert": cs.CERT_TRUSTED,
                "ca_path": "",
                "timeout": self.mail_settings.SOGO_D_SMTP_TIMEOUT,
            }

        return conf

    def _open_client_for(self, account_id: str, do_login: bool = True) -> ClientOutgoing:
        """Open an outgoing mail client for the given account and optionally authenticate.

        :param account_id: Account identifier
        :type account_id: str
        :param do_login: Whether to authenticate after connecting, defaults to True
        :type do_login: bool
        :return: Connected (and optionally authenticated) outgoing client
        :rtype: ClientOutgoing
        """
        conf = self._get_outgoing_conf(account_id)

        client: ClientOutgoing = import_and_instantiate_manager(
            module_path="app.manager.outgoing",
            module_and_class_name=REGISTRY_MANAGER[conf["type"]],
            module_args=conf["args"],
        )
        client.connect()
        if do_login:
            client.login(conf["username"], conf["password"], conf.get("authname", ""))
        return client

    def send_mail(self, account_id: str, mail_data: dict, extra_headers: dict | None = None,
                  crypto: ModuleMailCrypto | None = None) -> EmailMessage:
        """Send an email using the outgoing mail client associated with the given account.

        Steps: MIME body (contents + attachments), then signature / encryption if asked (``crypto``
        field of *mail_data* or account defaults), then the RFC 5322 headers on the outer envelope.

        :param account_id: The account ID to use for sending the email.
        :type account_id: str
        :param mail_data: Dict containing all email fields (validated upstream).
        :type mail_data: dict
        :param extra_headers: Optional RFC 5322 headers to inject into the message
            (e.g. ``{"In-Reply-To": "...", "References": "..."}``). These are added
            after the standard headers so they can never overwrite ``From``, ``To``,
            ``Subject``, ``Message-ID`` or ``Date``.
        :type extra_headers: dict | None
        :param crypto: Module used to sign / encrypt; None means the mail is sent as is.
        :type crypto: ModuleMailCrypto | None
        :return: The message to save in Sent (signed / encrypted if asked; an encrypted mail is sent
            as one copy per recipient and saved encrypted for the sender only).
        :rtype: EmailMessage
        """
        message = self._build_body(mail_data)
        protected = crypto.protect(account_id, mail_data, message) if crypto is not None else None
        if protected is None:
            self._apply_headers(message, mail_data, extra_headers)
            self.send_raw_message(account_id, message)
            return message

        # Same Message-ID and Date on every copy: it is one mail
        message_id = make_msgid(domain=get_domain_from_mail(parseaddr(mail_data.get("from_addr", ""))[1]))
        date = formatdate(localtime=True)
        for copy, envelope_to in protected.copies:
            # A copy for one recipient never lists the Bcc recipients
            self._apply_headers(copy, mail_data, extra_headers, message_id, date, with_bcc=not envelope_to)
        if all(protected.sent_copy is not copy for copy, _ in protected.copies):
            self._apply_headers(protected.sent_copy, mail_data, extra_headers, message_id, date)
        self.send_raw_messages(account_id, protected.copies)
        return protected.sent_copy

    @staticmethod
    def _build_body(mail_data: dict) -> EmailMessage:
        """Build the MIME body of a mail: text/plain (and text/html) + attachments, without RFC 5322 headers.

        Every part is 7 bit (quoted-printable / base64) so its bytes do not change when serialized
        again: needed when the body is signed.

        :param mail_data: Dict containing all email fields (validated upstream).
        :type mail_data: dict
        :return: The body
        :rtype: EmailMessage
        """
        message = EmailMessage()
        # --- Body: multipart/alternative if is_html is True, else text/plain only ---
        body_text = mail_data["body"]
        is_html = mail_data.get("is_html", True)

        if is_html:
            message.set_content(body_text, subtype="plain", cte="quoted-printable")
            message.add_alternative(body_text, subtype="html", cte="quoted-printable")
        else:
            message.set_content(body_text, subtype="plain", cte="quoted-printable")

        for attachment in (mail_data.get("attachments") or []):
            try:
                message.add_attachment(
                    attachment["data"],
                    filename=attachment.get("filename", "file"),
                    maintype="application",
                    subtype="octet-stream",
                )
            except KeyError as exc:
                raise RequestException(
                    err.ERROR_MISSING_ACTION_DATA.m,
                    error=err.ERROR_MISSING_ACTION_DATA,
                ) from exc
        return message

    @staticmethod
    def _apply_headers(message: EmailMessage, mail_data: dict, extra_headers: dict | None,
                       message_id: str | None = None, date: str | None = None, with_bcc: bool = True) -> None:
        """Set the RFC 5322 headers (From, To, Subject, Message-ID, Date...) on the outer message.

        :param message: The message to send (body, possibly signed / encrypted)
        :type message: EmailMessage
        :param mail_data: Dict containing all email fields (validated upstream).
        :type mail_data: dict
        :param extra_headers: Extra headers, never overwrite the standard ones
        :type extra_headers: dict | None
        :param message_id: Message-ID to use (copies of one mail), default a new one
        :type message_id: str | None
        :param date: Date to use (copies of one mail), default now
        :type date: str | None
        :param with_bcc: False for a copy sent to one recipient: the Bcc header would show the Bcc recipients
        :type with_bcc: bool
        """
        message["From"] = mail_data["from_addr"]
        message["To"] = ", ".join(mail_data["to"])
        message["Subject"] = mail_data["subject"]

        if cc := mail_data.get("cc"):
            message["Cc"] = ", ".join(cc)
        if with_bcc and (bcc := mail_data.get("bcc")):
            message["Bcc"] = ", ".join(bcc)
        if mail_data.get("return_receipt", False):
            message["Disposition-Notification-To"] = message["From"]  # RFC 3798
            message["Return-Receipt-To"] = message["From"]             # RFC 3885

        # --- X-Priority header ---
        if priority := mail_data.get("priority"):
            message["X-Priority"] = str(priority)

        # --- Reply-To header ---
        if reply_to := mail_data.get("reply_to"):
            message["Reply-To"] = reply_to

        # --- Message-ID: generate once, never overwrite ---
        if "Message-ID" not in message:
            if message_id is None:
                _, addr = parseaddr(mail_data.get("from_addr", ""))
                message_id = make_msgid(domain=get_domain_from_mail(addr))
            message["Message-ID"] = message_id

        # --- Date: always reflect the actual send time ---
        if "Date" in message:
            del message["Date"]
        message["Date"] = date or formatdate(localtime=True)

        # --- Extra RFC 5322 headers ---
        if extra_headers:
            for header_name, header_value in extra_headers.items():
                if header_name not in message:
                    message[header_name] = header_value

    def send_raw_message(self, account_id: str, message: EmailMessage) -> None:
        """Send an already-built MIME message through the account's outgoing client.

        This is the low-level send shared by every outgoing path: it opens the account's client and
        hands off the message as-is. :meth:`send_mail` builds an ``EmailMessage`` from a field dict
        and delegates here. Callers that must own the full MIME themselves use it directly: ``send_mail``
        can only emit text/plain and text/html bodies and cannot carry an iCalendar body whose
        Content-Type holds the iTIP method (``text/calendar; method=REQUEST``); iMIP invitations
        (RFC 6047) require exactly that part, so the calendar layer assembles the message upstream and
        hands it here verbatim. The mail module stays generic and never learns about iTIP/VEVENT.

        :param account_id: Account identifier (DEFAULT_IDENTITY_KEY_VALUE or external id).
        :param message: The fully built message to send, as-is.
        """
        client = self._open_client_for(account_id)
        logger_mail_server.info(
            "Sending message from account '%s' subject='%s'", account_id, message["Subject"],
        )
        client.send_mail(message)

    def send_raw_messages(self, account_id: str, messages: list[tuple[EmailMessage, list[str]]]) -> None:
        """Send several already-built messages through one connection of the account's outgoing client
        (copies of an encrypted mail, one per recipient).

        :param account_id: Account identifier (DEFAULT_IDENTITY_KEY_VALUE or external id).
        :param messages: (message, envelope recipients); an empty list sends to the recipients of the headers.
        :raises RequestException: a message was refused; the ones before it are already sent
        """
        client = self._open_client_for(account_id)
        logger_mail_server.info("Sending %d messages from account '%s' subject='%s'",
                                len(messages), account_id, messages[0][0]["Subject"] if messages else "")
        for sent, (message, envelope_to) in enumerate(messages):
            try:
                client.send_mail(message, envelope_to or None)
            except RequestException:
                if sent:
                    logger_mail_server.error("Sending stopped from account '%s' after %d of %d messages",
                                             account_id, sent, len(messages))
                raise
