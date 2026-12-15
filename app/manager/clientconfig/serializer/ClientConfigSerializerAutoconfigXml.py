from __future__ import annotations

from typing import TYPE_CHECKING
from xml.etree.ElementTree import Element, SubElement, tostring

from app.manager.clientconfig.model.enums.ClientConfigSecurity import ClientConfigSecurity
from app.utils.serializer.Serializer import Serializer

if TYPE_CHECKING:
    from app.manager.clientconfig.model.ClientConfig import ClientConfig
    from app.manager.clientconfig.model.ClientConfigServer import ClientConfigServer

# Placeholder the client replaces with the address the user typed (Mozilla autoconfig format)
_ADDRESS_PLACEHOLDER: str = "%EMAILADDRESS%"
_SOCKET_TYPES: dict[ClientConfigSecurity, str] = {
    ClientConfigSecurity.NONE: "plain",
    ClientConfigSecurity.SSL_TLS: "SSL",
    ClientConfigSecurity.STARTTLS: "STARTTLS",
}


class ClientConfigSerializerAutoconfigXml(Serializer["ClientConfig", str]):
    """Serialize the mail account of a configuration to the autoconfig document of Mozilla (clientConfig 1.1), which
    Thunderbird, K-9, Evolution and KMail read from the domain of an address. The CalDAV and CardDAV accounts are not
    written: Thunderbird ignores the elements for them and discovers them through the well-known URIs (RFC 6764)."""

    def serialize(self, data: ClientConfig) -> str:
        """Return the autoconfig document.

        :raises ValueError: for a configuration without mail account
        """
        if data.mail is None:
            raise ValueError("no mail account to configure")
        root: Element = Element("clientConfig", version="1.1")
        provider: Element = SubElement(root, "emailProvider", id=data.organization)
        for name in ("domain", "displayName", "displayShortName"):
            SubElement(provider, name).text = data.organization
        self._server(provider, "incomingServer", "imap", data.mail.incoming)
        self._server(provider, "outgoingServer", "smtp", data.mail.outgoing)
        return tostring(root, encoding="unicode", xml_declaration=True)

    @staticmethod
    def _server(provider: Element, tag: str, server_type: str, server: ClientConfigServer) -> None:
        element: Element = SubElement(provider, tag, type=server_type)
        SubElement(element, "hostname").text = server.host
        SubElement(element, "port").text = str(server.port)
        SubElement(element, "socketType").text = _SOCKET_TYPES[server.security]
        SubElement(element, "username").text = server.username or _ADDRESS_PLACEHOLDER
        SubElement(element, "authentication").text = "password-cleartext"
