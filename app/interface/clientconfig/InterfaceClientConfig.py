from __future__ import annotations

from typing import TYPE_CHECKING

from app.auth.User import UserAnonymous
from app.config.init_config import init_get_system_and_default_domain_settings, init_get_user_domain_settings
from app.config.settings.DomainSettings import (
    AuthSettings,
    AuthSettingsObj,
    MailSettings,
    MailSettingsObj,
    UserModuleSettings,
    UserModuleSettingsObj,
)
from app.config.settings.SystemSettings import SystemSettings, SystemSettingsObj
from app.manager.clientconfig.model.ClientConfig import ClientConfig
from app.manager.clientconfig.model.ClientConfigMail import ClientConfigMail
from app.manager.clientconfig.model.ClientConfigServer import ClientConfigServer
from app.manager.clientconfig.model.enums.ClientConfigSecurity import ClientConfigSecurity
from app.manager.clientconfig.serializer.AutodiscoverRequestDeserializerXml import AutodiscoverRequestDeserializerXml
from app.manager.clientconfig.serializer.ClientConfigSerializerAutoconfigXml import ClientConfigSerializerAutoconfigXml
from app.manager.clientconfig.serializer.ClientConfigSerializerAutodiscoverXml import (
    ClientConfigSerializerAutodiscoverXml,
)
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.strings import get_domain_from_mail, lower_login_domain

if TYPE_CHECKING:
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.manager.clientconfig.model.AutodiscoverRequest import AutodiscoverRequest

# Answer of a discovery that has nothing to give: no body, the client tries its next way
_NOT_FOUND: tuple[str, int, dict[str, str]] = ("", 404, {})
_BAD_REQUEST: tuple[str, int, dict[str, str]] = ("", 400, {})
_XML_HEADERS: dict[str, str] = {"Content-Type": "text/xml; charset=utf-8"}


class InterfaceClientConfig:
    """Configuration of the clients: what a domain gives them, read from its settings, and the mail servers the mail
    clients discover from an address, without credentials, at the addresses the protocols set (the Mozilla autoconfig
    document, the Autodiscover POX answer of Outlook). InterfaceApiClientConfig adds what the webmail gives its user.

    A discovery answers for the domain of the address, from the settings of that domain, read once the address is
    checked. The address is not looked up, so that a discovery tells nothing of the accounts: the login given is the
    address. A discovery with nothing to give is answered with an empty 404, the client trying its next way.
    """

    def __init__(self, process_setting: ProcessSetting) -> None:
        self._process_setting: ProcessSetting = process_setting
        self._autoconfig_serializer: ClientConfigSerializerAutoconfigXml = ClientConfigSerializerAutoconfigXml()
        self._autodiscover_serializer: ClientConfigSerializerAutodiscoverXml = ClientConfigSerializerAutodiscoverXml()
        self._autodiscover_deserializer: AutodiscoverRequestDeserializerXml = AutodiscoverRequestDeserializerXml()

    def get_autoconfig(self, address: str | None) -> tuple[str, int, dict[str, str]]:
        """Return the Mozilla autoconfig document of the domain of an address.

        :param address: The address the client asks the servers of (``emailaddress``)
        :type address: str | None
        :return: The document, or an empty 404 when there is nothing to give (see _discovered_config)
        :rtype: tuple[str, int, dict[str, str]]
        """
        config: ClientConfig | None = self._discovered_config(address)
        if config is None:
            return _NOT_FOUND
        return self._autoconfig_serializer.serialize(config), 200, _XML_HEADERS

    def get_autodiscover(self, body: bytes) -> tuple[str, int, dict[str, str]]:
        """Return the Autodiscover POX answer for the address of a request.

        :param body: The body of the request
        :type body: bytes
        :return: The answer; an empty 400 for a body that cannot be read; an empty 404 for a schema of answer other
            than the one of Outlook, or when there is nothing to give (see _discovered_config)
        :rtype: tuple[str, int, dict[str, str]]
        """
        try:
            request: AutodiscoverRequest = self._autodiscover_deserializer.deserialize(body)
        except ValueError:
            return _BAD_REQUEST
        if request.response_schema != ClientConfigSerializerAutodiscoverXml.RESPONSE_SCHEMA:
            return _NOT_FOUND
        config: ClientConfig | None = self._discovered_config(request.address)
        if config is None:
            return _NOT_FOUND
        return self._autodiscover_serializer.serialize(config), 200, _XML_HEADERS

    def _discovered_config(self, address: str | None) -> ClientConfig | None:
        """Return the configuration a mail client discovers from an address: the mail account of its domain, the login
        being the address. None for an address refused (see _login), a domain that does not configure the clients
        (see _domain_refusal) or without mail account."""
        system_settings, default_domain_settings = init_get_system_and_default_domain_settings()
        login: str | None = self._login(address, SystemSettingsObj(system_settings.get(SystemSettings.subparent, {})))
        domain: str | None = get_domain_from_mail(login) if login is not None else None
        if login is None or not domain:
            return None
        user: UserAnonymous = UserAnonymous()
        user.domain = domain
        domain_settings: dict = init_get_user_domain_settings(user, default_domain_settings)
        if self._domain_refusal(domain_settings) is not None:
            return None
        mail: ClientConfigMail | None = self._mail(domain_settings, incoming_username=None, outgoing_username=None)
        if mail is None:
            return None
        return ClientConfig(
            login=login, address=login, display_name="", organization=domain, mail=mail, caldav=None, carddav=None
        )

    @staticmethod
    def _login(address: str | None, system_settings: SystemSettingsObj) -> str | None:
        """Return the address as a login, its domain in lower case, its local part kept as is. None, before any
        setting of its domain is read, for an address that is not one of a domain: without a single "@", with a space
        or a character that is not printable, or of a domain the login rules refuse (SOGO_S_REJECT_UNKNOWN_DOMAIN)."""
        login: str = lower_login_domain(address or "")
        if login.count("@") != 1 or not login.isprintable() or any(char.isspace() for char in login):
            return None
        if not get_domain_from_mail(login) or not system_settings.is_login_domain_allowed(login):
            return None
        return login

    @staticmethod
    def _domain_refusal(domain_settings: dict) -> err.E | None:
        """Return the error refusing to configure the clients of a domain, None when the domain configures them:
        ERROR_CLIENT_CONFIG_DISABLED for a domain that turned it off (SOGO_D_CLIENT_CONFIG_ENABLED),
        ERROR_CLIENT_CONFIG_NOTHING_TO_CONFIGURE for a domain whose users do not sign in with a password (an identity
        provider): they have no password to type in a client."""
        user_module: UserModuleSettingsObj = UserModuleSettingsObj(
            domain_settings.get(UserModuleSettings.subparent, {})
        )
        if not user_module.SOGO_D_CLIENT_CONFIG_ENABLED:
            return err.ERROR_CLIENT_CONFIG_DISABLED
        auth: AuthSettingsObj = AuthSettingsObj(domain_settings.get(AuthSettings.subparent, {}))
        if auth.SOGO_D_AUTH_TYPE != cs.AUTH_KIND_PLAIN:
            return err.ERROR_CLIENT_CONFIG_NOTHING_TO_CONFIGURE
        return None

    @staticmethod
    def _mail(
        domain_settings: dict, incoming_username: str | None, outgoing_username: str | None
    ) -> ClientConfigMail | None:
        """Return the mail account a domain gives, None when its public IMAP or submission server is not set. The
        logins are the ones of the user on each server (login_mail_server, login_mail_outgoing), None for the address
        the user types."""
        settings: MailSettingsObj = MailSettingsObj(domain_settings.get(MailSettings.subparent, {}))
        if not (settings.SOGO_D_IMAP_SERVER_PUBLIC and settings.SOGO_D_SMTP_SERVER_PUBLIC):
            return None
        return ClientConfigMail(
            incoming=ClientConfigServer(
                host=settings.SOGO_D_IMAP_SERVER_PUBLIC,
                port=settings.SOGO_D_IMAP_PORT_PUBLIC,
                security=ClientConfigSecurity(settings.SOGO_D_IMAP_ENCRYPTION_PUBLIC),
                username=incoming_username,
            ),
            outgoing=ClientConfigServer(
                host=settings.SOGO_D_SMTP_SERVER_PUBLIC,
                port=settings.SOGO_D_SMTP_PORT_PUBLIC,
                security=ClientConfigSecurity(settings.SOGO_D_SMTP_ENCRYPTION_PUBLIC),
                username=outgoing_username,
            ),
        )
