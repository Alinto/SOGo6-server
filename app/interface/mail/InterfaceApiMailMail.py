from __future__ import annotations
import copy
from typing import TYPE_CHECKING, Any

from io import BytesIO

from marshmallow import ValidationError
from http import HTTPStatus

from app.auth.User import User
from app.utils.exceptions import RequestException
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.module.mail.ModuleMail import ModuleMail
from app.module.calendar.ModuleCalendar import ModuleCalendar
from app.module.calendar.model.CalendarUser import CalendarUser
from app.config.settings.DomainSettings import MailSettings, MailSettingsObj
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils import errors as err
from app.utils.logger.logger import logger_api
from app.utils import constants as cs

if TYPE_CHECKING:
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.utils.api.paginate_sort_filter import CollectionPaginateArgs


class InterfaceApiMailMail:
    """
    Interface for the ApiMailDetail API.
    Handles mail retrieval for one or multiple configured IMAP accounts.
    """

    def __init__(self, process_setting: ProcessSetting, user_domain_settings: dict, user: User) -> None:
        self.process_setting = process_setting
        self.user_domain_settings = user_domain_settings
        self.mail_settings = MailSettingsObj(user_domain_settings[MailSettings.subparent])
        self.user = user

        self.mail_module = ModuleMail(self.user, self.mail_settings, self.process_setting)

    def get_mail_list(self, account_id: str, folder_name: str, collection_param: CollectionPaginateArgs, deleted: bool = False,
                      filters: list[str] | None = None) -> tuple[int, dict[str, Any], int]:
        """Retrieve a list of mails in a specific folder.

        :param account_id: The ID of the account
        :type account_id: str
        :param folder_name: The ID of the folder
        :type folder_name: str
        :param first: The first item index (0-based)
        :type first: int
        :param last: The last item index (0-based, exclusive)
        :type last: int
        :param deleted: If False (default), mails flagged as deleted are excluded. If
            True, they are included alongside non-deleted mails (no filtering on the
            deleted flag).
        :type deleted: bool
        :param filters: Filters (keys of MAIL_LIST_FILTER_TO_SEARCH_PARAM) every listed mail must match
        :type filters: list[str] | None
        :return: A tuple of (total_count, API response dict, status code)
        :rtype: tuple[int, dict[str, Any], int]
        """
        try:
            result, total_count = self.mail_module.get_folder_mails(account_id, folder_name, collection_param, deleted, filters)
            return total_count, *create_api_base_response(result)
        except RequestException as ex:
            logger_api.error("Request exception in get_mail_list: %s", str(ex))
            return 0, *create_api_base_response(None, ex.error)


    def get_mail_detail(self, account_id: str, folder_name: str, mail_uid: str) -> tuple[dict[str, Any], int]:
        """Retrieve detailed information about a specific mail.

        :param account_id: The ID of the account
        :type account_id: str
        :param folder_name: The ID of the folder
        :type folder_name: str
        :param mail_uid: The unique identifier of the mail
        :type mail_uid: str
        :return: A tuple of (API response dict, status code)
        :rtype: tuple[dict[str, Any], int]
        """
        try:
            mail_detail = self.mail_module.get_mail_detail(account_id, folder_name, mail_uid, with_rights=True)
            self._process_inbound_imip(account_id, folder_name, mail_detail)
            return create_api_base_response(mail_detail)
        except RequestException as ex:
            logger_api.error("Request exception in get_mail_detail: %s", str(ex))
            return create_api_base_response(None, ex.error)

    def _process_inbound_imip(self, account_id: str, folder_name: str, mail_detail: dict[str, Any]) -> None:
        """Feed an opened mail's calendar part to the calendar module (iMIP inbound), if any.

        An iMIP REPLY updates the organizer's event with the attendee's response, a REQUEST adds or
        updates the event, a CANCEL removes it. Most mails carry no calendar data, so the calendar
        module - and the DB connection it opens - is built only when the mail actually holds a
        text/calendar part. Processing is best-effort: a failure must never prevent the mail from
        being displayed.

        Nothing is processed for a mail opened in a folder shared by another user: the message is
        addressed to the folder's owner, so reading it must not change the reader's calendars.
        """
        if "event" not in mail_detail.get("mail_type", []):
            return
        ics_payloads: list[str] = [
            item["ics_content"]
            for item in mail_detail.get("mail_type_data", [])
            if item.get("ics_content")
        ]
        if not ics_payloads:
            return
        from_email: str = (mail_detail.get("from") or {}).get("email", "")
        try:
            if not self.mail_module.is_folder_owned(account_id, folder_name):
                return
            user: User = self._user_with_aliases()
            calendar_user: CalendarUser = CalendarUser(user=user, owner=user)
            calendar: ModuleCalendar = ModuleCalendar(self.process_setting)
            for ics in ics_payloads:
                calendar.process_imip(calendar_user, ics.encode(), from_email)
        except Exception:  # pylint: disable=broad-exception-caught
            logger_api.exception("Inbound iMIP processing failed for an opened mail")

    def _user_with_aliases(self) -> User:
        """Return a copy of the user with the other addresses its user source gives it, which its session does not
        keep: CalendarUser.owner_organizes reads them when ImipProcessor applies a REPLY or a COUNTER to an event the
        user organizes under an alias, as its DAV client may write it. Without them when the user source does not find
        it."""
        found: User = User(uid=self.user.uid)
        user_source: ModuleUserSource = ModuleUserSource.init_from_domain_settings(self.user_domain_settings)
        user_source.get_contact_info_for_user(self.user, found)
        user: User = copy.copy(self.user)
        user.extra_mail = list(found.extra_mail)
        return user

    def delete_mail(self, account_id: str, folder_name: str, mail_uid: str) -> tuple[str|dict, int]:
        """Delete a specific mail (mark as deleted).

        :param account_id: The ID of the account
        :type account_id: str
        :param folder_name: The ID of the folder
        :type folder_name: str
        :param mail_uid: The unique identifier of the mail
        :type mail_uid: str
        :return: A tuple of (API response dict with deleted mail UID, status code)
        :rtype: tuple[dict[str, Any], int]
        """
        try:
            self.mail_module.delete_mails(account_id, folder_name, mail_uid)
            return "", 204
        except RequestException as ex:
            logger_api.error("Request exception in delete_mail: %s", str(ex))
            return create_api_base_response(None, ex.error)

    def reply_mail(self, account_id: str, folder_name: str, mail_uid: str) -> tuple[dict[str, Any], int]:
        """Reply to a specific mail.

        :param account_id: The ID of the account
        :type account_id: str
        :param folder_name: The ID of the folder
        :type folder_name: str
        :param mail_uid: The unique identifier of the mail
        :type mail_uid: str
        :return: A tuple of (API response dict, status code)
        :rtype: tuple[dict[str, Any], int]
        """
        try:
            reply_data = self.mail_module.reply_mail(account_id, folder_name, mail_uid)
            return create_api_base_response(reply_data)
        except RequestException as ex:
            logger_api.error("Request exception in reply_mail: %s", str(ex))
            return create_api_base_response(None, ex.error)


    def get_mail_raw(self, account_id: str, folder_name: str, mail_uid: str) -> tuple[dict[str, Any], int]:
        """Retrieve the raw content of a specific mail.

        :param account_id: The ID of the account
        :type account_id: str
        :param folder_name: The ID of the folder
        :type folder_name: str
        :param mail_uid: The unique identifier of the mail
        :type mail_uid: str
        :return: A tuple of (API response dict, status code)
        :rtype: tuple[dict[str, Any], int]
        """
        try:
            raw_content = self.mail_module.get_mail_raw(account_id, folder_name, mail_uid)
            return create_api_base_response(raw_content)
        except RequestException as ex:
            logger_api.error("Request exception in get_mail_raw: %s", str(ex))
            return create_api_base_response(None, ex.error)

    def get_mail_signer(self, account_id: str, folder_name: str, mail_uid: str) -> tuple[dict[str, Any], int]:
        """Retrieve the signer certificate details of a signed mail.

        :param account_id: The ID of the account
        :type account_id: str
        :param folder_name: The ID of the folder
        :type folder_name: str
        :param mail_uid: The unique identifier of the mail
        :type mail_uid: str
        :return: A tuple of (API response dict, status code)
        :rtype: tuple[dict[str, Any], int]
        """
        try:
            return create_api_base_response(self.mail_module.get_mail_signer(account_id, folder_name, mail_uid))
        except RequestException as ex:
            logger_api.error("Request exception in get_mail_signer: %s", str(ex))
            return create_api_base_response(None, ex.error)

    def download_mail_signer_certificate(self, account_id: str, folder_name: str,
                                         mail_uid: str) -> tuple[bytes, str, str] | tuple[dict[str, Any], int]:
        """Download the certificate of the signer of a S/MIME signed mail.

        :param account_id: The ID of the account
        :type account_id: str
        :param folder_name: The ID of the folder
        :type folder_name: str
        :param mail_uid: The unique identifier of the mail
        :type mail_uid: str
        :return: (certificate as PEM, file name, mimetype), or an error response tuple
        :rtype: tuple[bytes, str, str] | tuple[dict[str, Any], int]
        """
        try:
            return self.mail_module.get_mail_signer_certificate(account_id, folder_name, mail_uid)
        except RequestException as ex:
            logger_api.error("Request exception in download_mail_signer_certificate: %s", str(ex))
            return create_api_base_response(None, ex.error)

    def mail_action(self, account_id: str, folder_name: str, mail_uid: str, action_data: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Perform an action on a specific mail.

        :param account_id: The ID of the account
        :type account_id: str
        :param folder_name: The ID of the folder
        :type folder_name: str
        :param mail_uid: The unique identifier of the mail
        :type mail_uid: str
        :param action_data: Dictionary containing 'action' and optional 'data' fields
        :type action_data: dict[str, Any]
        :return: A tuple of (API response dict, status code)
        :rtype: tuple[dict[str, Any], int]
        """
        try:
            result = self.mail_module.perform_mail_action(account_id, folder_name, mail_uid, action_data)
            #TODO : Some action may need other modules (like mail_outgong when spam_action)
            return create_api_base_response(result)
        except ValidationError as ex:
            logger_api.error("Validation error in mail_action: %s", ex.messages)
            return create_api_base_response(None, err.ERROR_VALIDATION_ERROR)
        except RequestException as ex:
            logger_api.error("Request exception in mail_action: %s", str(ex))
            return create_api_base_response(None, ex.error)

    def mail_batch_action(self, account_id: str, folder_name: str, batch_action_data: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Perform an action on multiple mails at once.

        :param account_id: The ID of the account
        :type account_id: str
        :param folder_name: The ID of the folder
        :type folder_name: str
        :param batch_action_data: Dictionary containing 'uids', 'action' and optional 'data' fields
        :type batch_action_data: dict[str, Any]
        :return: A tuple of (API response dict, status code)
        :rtype: tuple[dict[str, Any], int]
        """
        try:
            result = self.mail_module.perform_mail_batch_action(account_id, folder_name, batch_action_data)
            return create_api_base_response(result)
        except ValidationError as ex:
            logger_api.error("Validation error in mail_batch_action: %s", ex.messages)
            return create_api_base_response(None, err.ERROR_VALIDATION_ERROR)
        except RequestException as ex:
            logger_api.error("Request exception in mail_batch_action: %s", str(ex))
            return create_api_base_response(None, ex.error)

    def download_mail(self, account_id: str, folder_name: str, mail_uid: str, download_format: str) -> BytesIO | tuple[dict[str, Any], int]:
        """Download a specific mail as .eml or .zip.

        :param account_id: The ID of the account
        :type account_id: str
        :param folder_name: The ID of the folder
        :type folder_name: str
        :param mail_uid: The unique identifier of the mail
        :type mail_uid: str
        :param download_format: The download format ('eml' or 'zip')
        :type download_format: str
        :return: A BytesIO buffer containing the mail file, or an error response tuple
        :rtype: BytesIO | tuple[dict[str, Any], int]
        """
        try:
            return self.mail_module.download_mail(account_id, folder_name, mail_uid, download_format)
        except RequestException as ex:
            logger_api.error("Request exception in download_mail: %s", str(ex))
            return create_api_base_response(None, ex.error)

    def download_mails(self, account_id: str, folder_name: str, mail_uids: list) -> BytesIO | tuple[dict[str, Any], int]:
        """Download several mails of a folder as a single .zip archive of .eml files.

        :param account_id: The ID of the account
        :type account_id: str
        :param folder_name: The ID of the folder
        :type folder_name: str
        :param mail_uids: The unique identifiers of the mails
        :type mail_uids: list
        :return: A BytesIO buffer containing the zip archive, or an error response tuple
        :rtype: BytesIO | tuple[dict[str, Any], int]
        """
        try:
            return self.mail_module.download_mails(account_id, {folder_name: mail_uids}, folder_subdirs=False)
        except RequestException as ex:
            logger_api.error("Request exception in download_mails: %s", str(ex))
            return create_api_base_response(None, ex.error)

    def download_attachment(self, account_id: str, folder_name: str, mail_uid: str, filename: str) -> tuple[bytes, str] | tuple[dict[str, Any], int]:
        """Download a specific attachment from a mail.

        :param account_id: The ID of the account
        :type account_id: str
        :param folder_name: The ID of the folder
        :type folder_name: str
        :param mail_uid: The unique identifier of the mail
        :type mail_uid: str
        :param filename: The filename of the attachment to retrieve
        :type filename: str
        :return: A tuple of (attachment bytes, content_type), or an error response tuple
        :rtype: tuple[bytes, str] | tuple[dict[str, Any], int]
        """
        try:
            return self.mail_module.download_attachment(account_id, folder_name, mail_uid, filename)
        except RequestException as ex:
            logger_api.error("Request exception in download_attachment: %s", str(ex))
            return create_api_base_response(None, ex.error)

    def open_mail_for_edit(self, account_id: str, folder_name: str, mail_uid: str) -> tuple[dict[str, Any], int]:
        """Open an existing mail for editing by copying it into a new tmp_draft entry.

        :param account_id: The ID of the account
        :type account_id: str
        :param folder_name: The ID of the folder containing the source mail
        :type folder_name: str
        :param mail_uid: The unique identifier of the mail to edit
        :type mail_uid: str
        :return: A tuple of (API response dict with mail data and tmp_draft key, status code)
        :rtype: tuple[dict[str, Any], int]
        """
        try:
            result = self.mail_module.open_mail_for_edit(account_id, folder_name, mail_uid)
            return create_api_base_response(result)
        except RequestException as ex:
            logger_api.error("Request exception in open_mail_for_edit: %s", str(ex))
            return create_api_base_response(None, ex.error)
