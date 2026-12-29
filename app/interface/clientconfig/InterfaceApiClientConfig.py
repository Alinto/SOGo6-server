from __future__ import annotations

from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from app.config.settings.DomainSettings import CalendarContactSettings, CalendarContactSettingsObj
from app.interface.clientconfig.InterfaceClientConfig import InterfaceClientConfig
from app.interface.share.AnyoneChecker import AnyoneChecker
from app.manager.clientconfig.model.ClientConfig import ClientConfig
from app.manager.clientconfig.model.ClientConfigAddressBook import ClientConfigAddressBook
from app.manager.clientconfig.model.ClientConfigDav import ClientConfigDav
from app.manager.clientconfig.model.enums.ClientConfigClient import ClientConfigClient
from app.manager.clientconfig.serializer.ClientConfigSerializerDavx5Url import ClientConfigSerializerDavx5Url
from app.manager.clientconfig.serializer.ClientConfigSerializerDict import ClientConfigSerializerDict
from app.manager.clientconfig.serializer.ClientConfigSerializerMobileconfig import ClientConfigSerializerMobileconfig
from app.manager.clientconfig.serializer.ClientConfigSerializerMobileconfigMacos import (
    ClientConfigSerializerMobileconfigMacos,
)
from app.manager.dav.DavConst import DAV_ROOT_PATH
from app.manager.dav.DavLayout import DavLayout
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.module.clientconfig.ClientConfigConst import CLIENT_CONFIG_DOWNLOAD_SECONDS
from app.module.clientconfig.ModuleClientConfig import ModuleClientConfig
from app.module.clientconfig.model.ClientConfigDownload import ClientConfigDownload
from app.module.contact.ModuleContact import ModuleContact
from app.service import sogo_agent, sogo_cache
from app.utils import errors as err
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.api.external_url import build_external_url
from app.utils.exceptions import RequestException
from app.utils.strings import get_domain_from_mail

if TYPE_CHECKING:
    from app.auth.User import User
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.manager.clientconfig.model.ClientConfigMail import ClientConfigMail

_MOBILECONFIG_MEDIA_TYPE: str = "application/x-apple-aspen-config"


class InterfaceApiClientConfig(InterfaceClientConfig):
    """Configuration of the clients of the user: the configuration profiles of the Apple clients, given by a link used
    once, the link of DAVx5 and the parameters to type in any other client.

    The interface reads the user, the settings of its domain and its address books, builds the configuration
    (ClientConfig) and hands it to the serializer of the client. Besides the mail account, a domain gives the DAV
    accounts when its public DAV URL is set and it serves CalDAV (the DAV server refuses the logins of a domain without
    CalDAV), CardDAV as well when it serves it. The mail clients discover the mail servers from an address, out of
    the API (see InterfaceClientConfig).
    """

    # Relative to the blueprint of the request: the link is given in the version of the API it was asked from.
    _DOWNLOAD_ENDPOINT: str = ".ApiClientConfigDownloadFile"

    def __init__(self, process_setting: ProcessSetting, user_domain_settings: dict, user: User) -> None:
        super().__init__(process_setting)
        self.user: User = user
        self._user_domain_settings: dict = user_domain_settings
        self._module: ModuleClientConfig = ModuleClientConfig(cache=sogo_cache())
        self._profile_serializers: dict[ClientConfigClient, ClientConfigSerializerMobileconfig] = {
            ClientConfigClient.IOS: ClientConfigSerializerMobileconfig(),
            ClientConfigClient.MACOS: ClientConfigSerializerMobileconfigMacos(),
        }
        self._davx5_serializer: ClientConfigSerializerDavx5Url = ClientConfigSerializerDavx5Url()
        self._manual_serializer: ClientConfigSerializerDict = ClientConfigSerializerDict()

    def get_client_configs(self) -> tuple[dict[str, Any], int]:
        """Return the clients the user can configure, the link of DAVx5 when the domain gives a DAV account, and the
        parameters to type in any other client.

        :return: API envelope with ``clients`` and ``manual``, or ERROR_CLIENT_CONFIG_DISABLED,
            ERROR_CLIENT_CONFIG_NOTHING_TO_CONFIGURE
        :rtype: tuple[dict[str, Any], int]
        """
        try:
            config: ClientConfig = self._client_config()
        except RequestException as ex:
            return create_api_base_response(None, ex.error)
        clients: list[dict[str, str]] = [{"client": client.value} for client in self._profile_serializers]
        if config.caldav is not None or config.carddav is not None:
            clients.append({"client": ClientConfigClient.DAVX5.value, "link": self._davx5_serializer.serialize(config)})
        return create_api_base_response({"clients": clients, "manual": self._manual_serializer.serialize(config)})

    def create_download(self, client: str) -> tuple[dict[str, Any], int]:
        """Build the configuration profile of a client and return the link that downloads it, used once.

        :param client: The client, "ios" or "macos"
        :type client: str
        :return: API envelope with the absolute ``url`` of the download and the seconds it lasts (``expires_in``), or
            ERROR_CLIENT_CONFIG_UNKNOWN_CLIENT, ERROR_CLIENT_CONFIG_NOT_A_FILE, ERROR_CLIENT_CONFIG_DISABLED,
            ERROR_CLIENT_CONFIG_NOTHING_TO_CONFIGURE
        :rtype: tuple[dict[str, Any], int]
        """
        try:
            serializer: ClientConfigSerializerMobileconfig = self._profile_serializer(client)
            config: ClientConfig = self._client_config()
            token: str = self._module.create_download(
                self.user,
                ClientConfigDownload(
                    content=serializer.serialize(config),
                    media_type=_MOBILECONFIG_MEDIA_TYPE,
                    filename=f"{config.organization}.mobileconfig",
                    user_uid=self.user.uid,
                ),
            )
        except RequestException as ex:
            return create_api_base_response(None, ex.error)
        url: str = build_external_url(
            self._DOWNLOAD_ENDPOINT, self._process_setting.SOGO_P_PUBLIC_BASE_URL, token=token
        )
        return create_api_base_response({"url": url, "expires_in": CLIENT_CONFIG_DOWNLOAD_SECONDS})

    def take_download(self, token: str) -> tuple[str, int, dict[str, str]] | tuple[dict[str, Any], int]:
        """Serve the configuration profile of a download, once, without credentials: the token is the capability.

        :param token: The token of the download, a secret
        :type token: str
        :return: The profile, its media type and its file name, or ERROR_CLIENT_CONFIG_DOWNLOAD_NOT_FOUND
        :rtype: tuple[str, int, dict[str, str]] | tuple[dict[str, Any], int]
        """
        try:
            download: ClientConfigDownload = self._module.take_download(token)
        except RequestException as ex:
            return create_api_base_response(None, ex.error)
        return (
            download.content,
            200,
            {"Content-Type": download.media_type, "Content-Disposition": self._attachment(download)},
        )

    @staticmethod
    def _attachment(download: ClientConfigDownload) -> str:
        """Return the Content-Disposition of a download: its file name as is when ASCII, else encoded (RFC 6266)."""
        if download.filename.isascii():
            return f'attachment; filename="{download.filename}"'
        return f"attachment; filename*=UTF-8''{quote(download.filename, safe='')}"

    def _profile_serializer(self, client: str) -> ClientConfigSerializerMobileconfig:
        """Return the serializer of the configuration profile of a client.

        :raises RequestException: ERROR_CLIENT_CONFIG_UNKNOWN_CLIENT, or ERROR_CLIENT_CONFIG_NOT_A_FILE for a client
            configured otherwise
        """
        try:
            kind: ClientConfigClient = ClientConfigClient(client)
        except ValueError as ex:
            raise RequestException(error=err.ERROR_CLIENT_CONFIG_UNKNOWN_CLIENT) from ex
        if not kind.is_file:
            raise RequestException(error=err.ERROR_CLIENT_CONFIG_NOT_A_FILE)
        return self._profile_serializers[kind]

    def _client_config(self) -> ClientConfig:
        """Return the configuration of the clients of the user.

        :raises RequestException: ERROR_CLIENT_CONFIG_DISABLED for a domain that does not configure the clients,
            ERROR_CLIENT_CONFIG_NOTHING_TO_CONFIGURE for a domain without password or that gives neither a mail account
            nor a DAV account
        """
        refusal: err.E | None = self._domain_refusal(self._user_domain_settings)
        if refusal is not None:
            raise RequestException(error=refusal)
        mail: ClientConfigMail | None = self._mail(
            self._user_domain_settings,
            incoming_username=self.user.login_mail_server or self.user.mail,
            outgoing_username=self.user.login_mail_outgoing or self.user.mail,
        )
        settings: CalendarContactSettingsObj = CalendarContactSettingsObj(
            self._user_domain_settings.get(CalendarContactSettings.subparent, {})
        )
        caldav: ClientConfigDav | None = None
        carddav: ClientConfigDav | None = None
        address_books: tuple[ClientConfigAddressBook, ...] = ()
        if settings.SOGO_D_DAV_URL_PUBLIC and settings.SOGO_D_CALDAV_ENABLED:
            caldav = ClientConfigDav(
                origin=settings.SOGO_D_DAV_URL_PUBLIC,
                principal_path=DavLayout.principal_path(root=DAV_ROOT_PATH, login=self.user.uid, alias=None),
                username=self.user.uid,
            )
            if settings.SOGO_D_CARDAV_ENABLED:
                carddav = caldav
                address_books = self._address_books()
        if mail is None and caldav is None:
            raise RequestException(error=err.ERROR_CLIENT_CONFIG_NOTHING_TO_CONFIGURE)
        address: str = self.user.mail or self.user.uid
        return ClientConfig(
            login=self.user.uid,
            address=address,
            display_name=self.user.cn or address,
            organization=get_domain_from_mail(address) or self.user.domain,
            mail=mail,
            caldav=caldav,
            carddav=carddav,
            address_books=address_books,
        )

    def _address_books(self) -> tuple[ClientConfigAddressBook, ...]:
        """Return the address books given an account of their own by Contacts of macOS: the ones of the user and the
        ones it subscribed to, then the directories listed whole (US_AUTO_SEARCH), each on the alias of its name in the
        DAV paths."""
        user_sources: ModuleUserSource = ModuleUserSource.init_from_domain_settings(self._user_domain_settings)
        contact_module: ModuleContact = ModuleContact(self._process_setting, cache=sogo_cache(), agent=sogo_agent())
        # "anyone" shares apply to the user of the request when they can see the owner (checked per owner, cached)
        contact_module.set_anyone_scope(
            AnyoneChecker(
                self._process_setting, self._user_domain_settings, self.user, user_sources, "contact", sogo_cache()
            ).scope()
        )
        names: list[tuple[str, str]] = [
            (
                DavLayout.addressbook_name(
                    key=book.require_key,
                    is_default=book.is_default,
                    owner_uid=book.user_uid,
                    user_uid=self.user.uid,
                    is_directory=False,
                ),
                book.name,
            )
            for book in contact_module.get_all_addressbooks(self.user)
        ]
        names += [
            (source["key"], source["name"])
            for source in user_sources.list_user_sources()
            if user_sources.all_user_sources[source["key"]].US_AUTO_SEARCH
        ]
        return tuple(
            ClientConfigAddressBook(
                display_name=display_name,
                username=DavLayout.account_login(login=self.user.uid, alias=name),
                principal_path=DavLayout.principal_path(root=DAV_ROOT_PATH, login=self.user.uid, alias=name),
            )
            for name, display_name in names
        )
