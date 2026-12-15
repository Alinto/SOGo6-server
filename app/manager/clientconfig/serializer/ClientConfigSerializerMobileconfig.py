from __future__ import annotations

import hashlib
import plistlib
from typing import TYPE_CHECKING, Any
from urllib.parse import quote
from uuid import NAMESPACE_URL, uuid5

from app.manager.clientconfig.model.ClientConfigAddressBook import ClientConfigAddressBook
from app.manager.clientconfig.model.enums.ClientConfigSecurity import ClientConfigSecurity
from app.manager.dav.protocol.DavProtocolConst import DAV_PATH_SAFE
from app.utils.serializer.Serializer import Serializer

if TYPE_CHECKING:
    from app.manager.clientconfig.model.ClientConfig import ClientConfig
    from app.manager.clientconfig.model.ClientConfigDav import ClientConfigDav
    from app.manager.clientconfig.model.ClientConfigMail import ClientConfigMail
    from app.manager.clientconfig.model.ClientConfigServer import ClientConfigServer


class ClientConfigSerializerMobileconfig(Serializer["ClientConfig", str]):
    """Serialize a configuration to the configuration profile of the Apple clients (iOS, iPadOS): its mail account, a
    CalDAV account and a CardDAV account, each left out when the configuration has none. The profile holds no password,
    the client asks it, and is not signed.

    The identifiers of the profile and of its payloads derive from the login and the domain: installing the profile
    again replaces the one installed before instead of adding its accounts twice.
    """

    MAIL_PAYLOAD_TYPE: str = "com.apple.mail.managed"
    CALDAV_PAYLOAD_TYPE: str = "com.apple.caldav.account"
    CARDDAV_PAYLOAD_TYPE: str = "com.apple.carddav.account"

    def serialize(self, data: ClientConfig) -> str:
        identifier: str = self._identifier(data)
        payloads: list[dict[str, Any]] = []
        if data.mail is not None:
            payloads.append(self._mail_payload(data, data.mail, identifier))
        if data.caldav is not None:
            payloads.append(
                self._dav_payload(
                    prefix="CalDAV",
                    payload_type=self.CALDAV_PAYLOAD_TYPE,
                    dav=data.caldav,
                    description=data.organization,
                    username=data.caldav.username,
                    principal_path=data.caldav.principal_path,
                    identifier=f"{identifier}.caldav",
                )
            )
        if data.carddav is not None:
            payloads += self._carddav_payloads(data, data.carddav, identifier)
        profile: dict[str, Any] = {
            "PayloadContent": payloads,
            "PayloadDescription": data.address,
            "PayloadDisplayName": data.organization,
            "PayloadIdentifier": identifier,
            "PayloadOrganization": data.organization,
            "PayloadRemovalDisallowed": False,
            "PayloadType": "Configuration",
            "PayloadUUID": self._uuid(identifier),
            "PayloadVersion": 1,
        }
        return plistlib.dumps(profile, fmt=plistlib.PlistFormat.FMT_XML).decode("utf-8")

    def _carddav_payloads(self, data: ClientConfig, carddav: ClientConfigDav, identifier: str) -> list[dict[str, Any]]:
        """Return the CardDAV accounts of the profile (see _carddav_accounts)."""
        return [
            self._dav_payload(
                prefix="CardDAV",
                payload_type=self.CARDDAV_PAYLOAD_TYPE,
                dav=carddav,
                description=account.display_name,
                username=account.username,
                principal_path=account.principal_path,
                identifier=f"{identifier}.carddav{suffix}",
            )
            for account, suffix in self._carddav_accounts(data, carddav)
        ]

    def _carddav_accounts(
        self, data: ClientConfig, carddav: ClientConfigDav
    ) -> list[tuple[ClientConfigAddressBook, str]]:
        """Return the CardDAV accounts of the profile, each with the suffix of its identifier: a single one, which shows
        every address book of the user."""
        return [
            (
                ClientConfigAddressBook(
                    display_name=data.organization, username=carddav.username, principal_path=carddav.principal_path
                ),
                "",
            )
        ]

    def _dav_payload(  # pylint: disable=too-many-arguments
        self,
        prefix: str,
        payload_type: str,
        dav: ClientConfigDav,
        description: str,
        username: str,
        principal_path: str,
        identifier: str,
    ) -> dict[str, Any]:
        """Return a CalDAV or CardDAV account, its keys starting with the prefix of its type. The principal path is
        encoded as the DAV server encodes its paths: the calendar daemon of macOS encodes it again, so a login sent as
        jdoe%40example.org would reach the server as %2540."""
        return {
            f"{prefix}AccountDescription": description,
            f"{prefix}HostName": dav.host,
            f"{prefix}Port": dav.port,
            f"{prefix}PrincipalURL": quote(principal_path, safe=DAV_PATH_SAFE),
            f"{prefix}UseSSL": dav.is_secure,
            f"{prefix}Username": username,
            "PayloadDisplayName": description,
            "PayloadIdentifier": identifier,
            "PayloadType": payload_type,
            "PayloadUUID": self._uuid(identifier),
            "PayloadVersion": 1,
        }

    def _mail_payload(self, data: ClientConfig, mail: ClientConfigMail, identifier: str) -> dict[str, Any]:
        """Return the IMAP account, its submission server taking the password of its IMAP server."""
        incoming: ClientConfigServer = mail.incoming
        outgoing: ClientConfigServer = mail.outgoing
        return {
            "EmailAccountDescription": data.organization,
            "EmailAccountName": data.display_name,
            "EmailAccountType": "EmailTypeIMAP",
            "EmailAddress": data.address,
            "IncomingMailServerAuthentication": "EmailAuthPassword",
            "IncomingMailServerHostName": incoming.host,
            "IncomingMailServerPortNumber": incoming.port,
            "IncomingMailServerUseSSL": incoming.security is not ClientConfigSecurity.NONE,
            "IncomingMailServerUsername": incoming.username or data.address,
            "OutgoingMailServerAuthentication": "EmailAuthPassword",
            "OutgoingMailServerHostName": outgoing.host,
            "OutgoingMailServerPortNumber": outgoing.port,
            "OutgoingMailServerUseSSL": outgoing.security is not ClientConfigSecurity.NONE,
            "OutgoingMailServerUsername": outgoing.username or data.address,
            "OutgoingPasswordSameAsIncomingPassword": True,
            "PayloadDisplayName": data.address,
            "PayloadIdentifier": f"{identifier}.mail",
            "PayloadType": self.MAIL_PAYLOAD_TYPE,
            "PayloadUUID": self._uuid(f"{identifier}.mail"),
            "PayloadVersion": 1,
        }

    @staticmethod
    def _identifier(data: ClientConfig) -> str:
        """Return the identifier of the profile, in reverse DNS: the domain reversed, then a digest of the login."""
        domain: str = ".".join(reversed(data.organization.lower().split(".")))
        return f"{domain}.sogo6.{hashlib.md5(data.login.encode('utf-8'), usedforsecurity=False).hexdigest()}"

    @staticmethod
    def _uuid(identifier: str) -> str:
        """Return the UUID of a payload, derived from its identifier."""
        return str(uuid5(NAMESPACE_URL, identifier)).upper()
