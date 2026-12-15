"""Unit tests for the configurations the mail clients discover from an address: Mozilla autoconfig, Autodiscover."""

from dataclasses import replace
from xml.etree import ElementTree

import pytest

from app.manager.clientconfig.model.ClientConfig import ClientConfig
from app.manager.clientconfig.model.ClientConfigMail import ClientConfigMail
from app.manager.clientconfig.model.ClientConfigServer import ClientConfigServer
from app.manager.clientconfig.model.enums.ClientConfigSecurity import ClientConfigSecurity
from app.manager.clientconfig.serializer.AutodiscoverRequestDeserializerXml import AutodiscoverRequestDeserializerXml
from app.manager.clientconfig.serializer.ClientConfigSerializerAutoconfigXml import ClientConfigSerializerAutoconfigXml
from app.manager.clientconfig.serializer.ClientConfigSerializerAutodiscoverXml import (
    ClientConfigSerializerAutodiscoverXml,
)

RESPONSE = "{http://schemas.microsoft.com/exchange/autodiscover/outlook/responseschema/2006a}"
CONFIG = ClientConfig(
    login="jdoe@example.org",
    address="jdoe@example.org",
    display_name="",
    organization="R&D <example.org>",
    mail=ClientConfigMail(
        incoming=ClientConfigServer("imap.example.org", 993, ClientConfigSecurity.SSL_TLS, None),
        outgoing=ClientConfigServer("smtp.example.org", 587, ClientConfigSecurity.STARTTLS, None),
    ),
    caldav=None,
    carddav=None,
)


def test_autoconfig():
    root = ElementTree.fromstring(ClientConfigSerializerAutoconfigXml().serialize(CONFIG))
    assert root.tag == "clientConfig" and root.get("version") == "1.1"
    provider = root.find("emailProvider")
    assert provider.get("id") == "R&D <example.org>" and provider.findtext("displayName") == "R&D <example.org>"
    incoming = provider.find("incomingServer")
    assert incoming.get("type") == "imap"
    assert [incoming.findtext(name) for name in ("hostname", "port", "socketType", "username", "authentication")] == [
        "imap.example.org",
        "993",
        "SSL",
        "%EMAILADDRESS%",
        "password-cleartext",
    ]
    outgoing = provider.find("outgoingServer")
    assert (outgoing.get("type"), outgoing.findtext("socketType")) == ("smtp", "STARTTLS")


def test_autoconfig_without_mail():
    with pytest.raises(ValueError):
        ClientConfigSerializerAutoconfigXml().serialize(replace(CONFIG, mail=None))


def test_autodiscover():
    root = ElementTree.fromstring(ClientConfigSerializerAutodiscoverXml().serialize(CONFIG))
    account = root.find(f"{RESPONSE}Response/{RESPONSE}Account")
    assert account.findtext(f"{RESPONSE}AccountType") == "email"
    protocols = {protocol.findtext(f"{RESPONSE}Type"): protocol for protocol in account.findall(f"{RESPONSE}Protocol")}
    imap, smtp = protocols["IMAP"], protocols["SMTP"]
    assert [imap.findtext(f"{RESPONSE}{name}") for name in ("Server", "Port", "LoginName", "SSL", "Encryption")] == [
        "imap.example.org",
        "993",
        "jdoe@example.org",
        "on",
        "SSL",
    ]
    assert (smtp.findtext(f"{RESPONSE}Encryption"), smtp.findtext(f"{RESPONSE}AuthRequired")) == ("TLS", "on")


def test_autodiscover_request():
    body = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<Autodiscover xmlns="http://schemas.microsoft.com/exchange/autodiscover/outlook/requestschema/2006">'
        b"<Request><EMailAddress> JDoe@Example.org </EMailAddress>"
        b"<AcceptableResponseSchema>"
        b"http://schemas.microsoft.com/exchange/autodiscover/outlook/responseschema/2006a"
        b"</AcceptableResponseSchema></Request></Autodiscover>"
    )
    request = AutodiscoverRequestDeserializerXml().deserialize(body)
    assert request.address == "JDoe@Example.org"
    assert request.response_schema.endswith("outlook/responseschema/2006a")


@pytest.mark.parametrize(
    "body",
    [
        b"<!DOCTYPE a [<!ENTITY e 'x'>]><Autodiscover><Request><EMailAddress>&e;</EMailAddress></Request></Autodiscover>",
        b"<Autodiscover><Request></Request></Autodiscover>",
        b"not xml",
    ],
)
def test_autodiscover_request_refused(body):
    with pytest.raises(ValueError):
        AutodiscoverRequestDeserializerXml().deserialize(body)
