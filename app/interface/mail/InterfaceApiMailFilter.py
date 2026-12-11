from __future__ import annotations
from typing import TYPE_CHECKING, Any

from app.config.settings.DomainSettings import MailSettings, MailSettingsObj
from app.config.settings.UserSettings import UserGeneralSettings
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.module.mail.ModuleFilter import ModuleFilter
from app.module.user.ModuleUserProfile import ModuleUserProfile
from app.utils.constants import (
    FILTER_ACTION_NOTIFY,
    FILTER_ACTION_REDIRECT,
    FILTER_SECTION_FILTERS,
    FILTER_SECTION_VACATION,
    FILTER_SECTION_FORWARD,
    FILTER_SECTION_NOTIFICATION,
    RECIPIENT_SCOPE_ALL,
    RECIPIENT_SCOPE_DOMAIN,
)
from app.utils.exceptions import RequestException
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.errors import ERROR_MAIL_FILTER_ADDRESS_NOT_ALLOWED
from app.utils.logger.logger import logger_api
from app.utils.strings import get_domain_from_mail

if TYPE_CHECKING:
    from app.auth.User import User
    from app.config.settings.ProcessSetting import ProcessSetting


class InterfaceApiMailFilter:
    """
    Interface for mail filter operations.

    Pass-through layer between the API and ModuleFilter.
    """

    def __init__(self, process_setting: ProcessSetting, user_domain_settings: dict, user: User) -> None:
        self.process_setting = process_setting
        self.user_domain_settings = user_domain_settings
        self.mail_settings = MailSettingsObj(user_domain_settings[MailSettings.subparent])
        self.user = user
        self.filter_module = ModuleFilter(user, self.mail_settings, process_setting)
        self.user_module = ModuleUserProfile(process_setting, user_domain_settings)
        #Only built when a forward / notify address must be looked up
        self._user_source_module: ModuleUserSource | None = None

    def set_filters(self, filters: list[dict[str, Any]]) -> tuple[dict[str, Any], int]:
        """Replace the ``filters`` list for the current user.

        :param filters: Validated list of filter dicts.
        :type filters: list[dict[str, Any]]
        :return: Tuple of (API response dict, HTTP status code).
        :rtype: tuple[dict[str, Any], int]
        """
        redirect_addresses, notify_addresses = self._filter_action_addresses(filters)
        if refused := self._refused_forward_addresses(redirect_addresses) + self._refused_notify_addresses(notify_addresses):
            return create_api_base_response({"refused_addresses": refused}, ERROR_MAIL_FILTER_ADDRESS_NOT_ALLOWED)
        try:
            saved = self.filter_module.set_section(FILTER_SECTION_FILTERS, filters)
        except RequestException as ex:
            logger_api.error("Request exception in set_filters: %s", str(ex))
            return create_api_base_response(None, ex.error)
        return create_api_base_response(saved)

    def set_vacation(self, vacation: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Replace the ``Vacation`` section for the current user.

        Automatically adds the user's timezone to the vacation config if not specified,
        so that start_date/end_date without explicit timezone use the user's timezone.

        :param vacation: Validated vacation settings dict.
        :type vacation: dict[str, Any]
        :return: Tuple of (API response dict, HTTP status code).
        :rtype: tuple[dict[str, Any], int]
        """
        if vacation.get("days", None) is not None:
            if vacation.get("days") == 0 and not self.mail_settings.SOGO_D_VACATION_ALLOW_RESPONSE_ALWAYS:
                return create_api_base_response(code=400, error_msg="Vacation value days must be greater than 0")

        # Ensure timezone is set: if not provided, use user's timezone
        if not vacation.get("timezone"):
            vacation["timezone"] = self._get_user_timezone()
        try:
            saved = self.filter_module.set_section(FILTER_SECTION_VACATION, vacation)
        except RequestException as ex:
            logger_api.error("Request exception in set_vacation: %s", str(ex))
            return create_api_base_response(None, ex.error)
        return create_api_base_response(saved)

    def _get_user_timezone(self) -> str:
        """Get the user's IANA timezone from preferences, defaulting to UTC.
        
        :return: IANA timezone string (e.g., 'Europe/Paris', 'UTC')
        :rtype: str
        """
        try:
            raw_gen: dict = self.user_module.get_partial_user_preferences(
                self.user.uid, UserGeneralSettings.subparent.lower()
            )
            return raw_gen.get(UserGeneralSettings.subparent, {}).get("SOGO_U_TIMEZONE", "UTC")
        except Exception as e:
            logger_api.warning("Failed to get user timezone for %s: %s. Defaulting to UTC.", self.user.uid, e)
            return "UTC"

    def set_forward(self, forward: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Replace the ``Forward`` section for the current user.

        :param forward: Validated forward settings dict.
        :type forward: dict[str, Any]
        :return: Tuple of (API response dict, HTTP status code).
        :rtype: tuple[dict[str, Any], int]
        """
        if refused := self._refused_forward_addresses(forward.get("forward_address", [])):
            return create_api_base_response({"refused_addresses": refused}, ERROR_MAIL_FILTER_ADDRESS_NOT_ALLOWED)
        try:
            saved = self.filter_module.set_section(FILTER_SECTION_FORWARD, forward)
        except RequestException as ex:
            logger_api.error("Request exception in set_forward: %s", str(ex))
            return create_api_base_response(None, ex.error)
        return create_api_base_response(saved)

    def set_notification(self, notification: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Replace the ``Notification`` section for the current user.

        :param notification: Validated notification settings dict.
        :type notification: dict[str, Any]
        :return: Tuple of (API response dict, HTTP status code).
        :rtype: tuple[dict[str, Any], int]
        """
        if refused := self._refused_notify_addresses(notification.get("notify_addresses", [])):
            return create_api_base_response({"refused_addresses": refused}, ERROR_MAIL_FILTER_ADDRESS_NOT_ALLOWED)
        try:
            saved = self.filter_module.set_section(FILTER_SECTION_NOTIFICATION, notification)
        except RequestException as ex:
            logger_api.error("Request exception in set_notification: %s", str(ex))
            return create_api_base_response(None, ex.error)
        return create_api_base_response(saved)

    # ------------------------------------------------------------------ #
    # Forward / notify address constraints                                 #
    # ------------------------------------------------------------------ #

    def _refused_forward_addresses(self, addresses: list[str]) -> list[str]:
        """Addresses refused by SOGO_D_FORWARD_SCOPE / _WHITELIST / _BLACKLIST (forward, filter redirect)."""
        return self._refused_addresses(addresses, self.mail_settings.SOGO_D_FORWARD_SCOPE,
                                       self.mail_settings.SOGO_D_FORWARD_WHITELIST,
                                       self.mail_settings.SOGO_D_FORWARD_BLACKLIST)

    def _refused_notify_addresses(self, addresses: list[str]) -> list[str]:
        """Addresses refused by SOGO_D_NOTIFY_SCOPE / _WHITELIST / _BLACKLIST (notification, filter notify)."""
        return self._refused_addresses(addresses, self.mail_settings.SOGO_D_NOTIFY_SCOPE,
                                       self.mail_settings.SOGO_D_NOTIFY_WHITELIST,
                                       self.mail_settings.SOGO_D_NOTIFY_BLACKLIST)

    def _refused_addresses(self, addresses: list[str], scope: str,
                           whitelist: list[str], blacklist: list[str]) -> list[str]:
        """Return the addresses the user may not forward / notify to.

        Order: the blacklist (mail domain or full address) refuses, then the whitelist allows,
        then the scope decides: "all" allows, "domain" needs a user the current user can see,
        "user_sources" a user of any user source of the domain (visibility rules ignored).

        :param addresses: Addresses to check
        :type addresses: list[str]
        :param scope: One of cs.RECIPIENT_SCOPES
        :type scope: str
        :param whitelist: Mail domains or addresses always allowed
        :type whitelist: list[str]
        :param blacklist: Mail domains or addresses always refused
        :type blacklist: list[str]
        :return: The refused addresses, in the given order
        :rtype: list[str]
        """
        if not addresses or (scope == RECIPIENT_SCOPE_ALL and not blacklist):
            return []
        denied = {entry.strip().lower() for entry in blacklist}
        allowed = {entry.strip().lower() for entry in whitelist}
        refused: list[str] = []
        for address in addresses:
            keys = {address.strip().lower(), (get_domain_from_mail(address.strip()) or "").lower()}
            if keys & denied:
                refused.append(address)
            elif scope == RECIPIENT_SCOPE_ALL or keys & allowed:
                continue
            elif not self._get_user_source_module().is_email_known(self.user, address.strip(),
                                                                   visible_only=scope == RECIPIENT_SCOPE_DOMAIN):
                refused.append(address)
        return refused

    def _get_user_source_module(self) -> ModuleUserSource:
        """The user source module, built on first use."""
        if self._user_source_module is None:
            self._user_source_module = ModuleUserSource.init_from_domain_settings(self.user_domain_settings)
        return self._user_source_module

    @staticmethod
    def _filter_action_addresses(filters: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
        """Addresses used by the filter actions: (redirect addresses, notify mailto addresses).

        A notify action carries its recipients in ``method`` (``mailto:a@x.org,b@y.org?...``).
        """
        redirect: list[str] = []
        notify: list[str] = []
        for filter_item in filters:
            for action in filter_item.get("actions", []):
                method = (action.get("method") or "").lower()
                arguments = action.get("arguments") or {}
                if method == FILTER_ACTION_REDIRECT:
                    redirect.extend(arguments.get("addresses") or [])
                    if arguments.get("address"):
                        redirect.append(arguments["address"])
                elif method == FILTER_ACTION_NOTIFY:
                    target = arguments.get("method") or ""
                    if target.lower().startswith("mailto:"):
                        notify.extend(addr for addr in target[len("mailto:"):].split("?", 1)[0].split(",") if addr)
        return redirect, notify

    # ------------------------------------------------------------------ #
    # GET methods                                                          #
    # ------------------------------------------------------------------ #

    def get_filters(self) -> tuple[dict[str, Any], int]:
        """Return the ``filters`` list for the current user.

        :return: Tuple of (API response dict, HTTP status code).
        :rtype: tuple[dict[str, Any], int]
        """
        try:
            value = self.filter_module.get_section(FILTER_SECTION_FILTERS)
        except RequestException as ex:
            logger_api.error("Request exception in get_filters: %s", str(ex))
            return create_api_base_response(None, ex.error)
        return create_api_base_response({"filters": value})

    def get_vacation(self) -> tuple[dict[str, Any], int]:
        """Return the ``Vacation`` section for the current user.

        While the user has no subject / text of their own, the domain templates
        (SOGO_D_VACATION_TEMPLATE_SUBJECT / _TEXT) are proposed instead. Nothing is stored:
        the user edits them freely and saves them as their own.

        :return: Tuple of (API response dict, HTTP status code).
        :rtype: tuple[dict[str, Any], int]
        """
        try:
            value = self.filter_module.get_section(FILTER_SECTION_VACATION)
        except RequestException as ex:
            logger_api.error("Request exception in get_vacation: %s", str(ex))
            return create_api_base_response(None, ex.error)
        return create_api_base_response({"vacation": self._with_vacation_templates(value)})

    def _with_vacation_templates(self, vacation: dict[str, Any] | None) -> dict[str, Any] | None:
        """Fill the empty subject / text of a vacation section with the domain templates."""
        templates = {
            "custom_subject": self.mail_settings.SOGO_D_VACATION_TEMPLATE_SUBJECT,
            "auto_reply_text": self.mail_settings.SOGO_D_VACATION_TEMPLATE_TEXT,
        }
        missing = {key: template for key, template in templates.items()
                   if template and not (vacation or {}).get(key)}
        if not missing:
            return vacation
        full_name = self.user.cn or self.user.uid
        return {**(vacation or {}),
                **{key: template.replace("%{username}", full_name) for key, template in missing.items()}}

    def get_forward(self) -> tuple[dict[str, Any], int]:
        """Return the ``Forward`` section for the current user.

        :return: Tuple of (API response dict, HTTP status code).
        :rtype: tuple[dict[str, Any], int]
        """
        try:
            value = self.filter_module.get_section(FILTER_SECTION_FORWARD)
        except RequestException as ex:
            logger_api.error("Request exception in get_forward: %s", str(ex))
            return create_api_base_response(None, ex.error)
        return create_api_base_response({"forward": value})

    def get_notification(self) -> tuple[dict[str, Any], int]:
        """Return the ``Notification`` section for the current user.

        :return: Tuple of (API response dict, HTTP status code).
        :rtype: tuple[dict[str, Any], int]
        """
        try:
            value = self.filter_module.get_section(FILTER_SECTION_NOTIFICATION)
        except RequestException as ex:
            logger_api.error("Request exception in get_notification: %s", str(ex))
            return create_api_base_response(None, ex.error)
        return create_api_base_response({"notification": value})
