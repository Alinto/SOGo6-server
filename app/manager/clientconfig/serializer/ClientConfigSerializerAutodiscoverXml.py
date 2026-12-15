from __future__ import annotations

from typing import TYPE_CHECKING
from xml.etree.ElementTree import Element, SubElement, tostring

from app.manager.clientconfig.model.enums.ClientConfigSecurity import ClientConfigSecurity
from app.utils.serializer.Serializer import Serializer

if TYPE_CHECKING:
    from app.manager.clientconfig.model.ClientConfig import ClientConfig
    from app.manager.clientconfig.model.ClientConfigServer import ClientConfigServer

_AUTODISCOVER_NAMESPACE: str = "http://schemas.microsoft.com/exchange/autodiscover/responseschema/2006"


class ClientConfigSerializerAutodiscoverXml(Serializer["ClientConfig", str]):
    """Serialize the mail account of a configuration to the answer of Autodiscover POX for an IMAP account, which Outlook
    and eM Client ask the domain of an address (schema outlook/responseschema/2006a): an IMAP and an SMTP protocol, the
    login being the address asked when the configuration gives none."""

    RESPONSE_SCHEMA: str = "http://schemas.microsoft.com/exchange/autodiscover/outlook/responseschema/2006a"

    def serialize(self, data: ClientConfig) -> str:
        """Return the Autodiscover answer. The namespaces are written as default namespaces, as Microsoft writes them.

        :raises ValueError: for a configuration without mail account
        """
        if data.mail is None:
            raise ValueError("no mail account to configure")
        root: Element = Element("Autodiscover", xmlns=_AUTODISCOVER_NAMESPACE)
        response: Element = SubElement(root, "Response", xmlns=self.RESPONSE_SCHEMA)
        account: Element = SubElement(response, "Account")
        SubElement(account, "AccountType").text = "email"
        SubElement(account, "Action").text = "settings"
        self._protocol(account, "IMAP", data.mail.incoming, data.address)
        self._protocol(account, "SMTP", data.mail.outgoing, data.address)
        return tostring(root, encoding="unicode", xml_declaration=True)

    @staticmethod
    def _protocol(account: Element, protocol_type: str, server: ClientConfigServer, address: str) -> None:
        protocol: Element = SubElement(account, "Protocol")
        SubElement(protocol, "Type").text = protocol_type
        SubElement(protocol, "Server").text = server.host
        SubElement(protocol, "Port").text = str(server.port)
        SubElement(protocol, "DomainRequired").text = "off"
        SubElement(protocol, "LoginName").text = server.username or address
        SubElement(protocol, "SPA").text = "off"
        SubElement(protocol, "SSL").text = "off" if server.security is ClientConfigSecurity.NONE else "on"
        if server.security is not ClientConfigSecurity.NONE:
            SubElement(protocol, "Encryption").text = (
                "SSL" if server.security is ClientConfigSecurity.SSL_TLS else "TLS"
            )
        SubElement(protocol, "AuthRequired").text = "on"
