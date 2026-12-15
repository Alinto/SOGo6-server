"""Unit tests for InterfaceClientConfig: the mail servers the mail clients discover from an address."""

from types import SimpleNamespace
from xml.etree import ElementTree

import pytest

import app.interface.clientconfig.InterfaceClientConfig as interface_module
from app.config.settings.DomainSettings import AuthSettings, MailSettings, UserModuleSettings
from app.config.settings.SystemSettings import SystemSettings
from app.interface.clientconfig.InterfaceClientConfig import InterfaceClientConfig

LOGIN = "jdoe@example.org"
OUTLOOK = "http://schemas.microsoft.com/exchange/autodiscover/outlook/responseschema/2006a"
MAIL = {
    "SOGO_D_IMAP_SERVER_PUBLIC": "imap.example.org",
    "SOGO_D_IMAP_PORT_PUBLIC": 993,
    "SOGO_D_IMAP_ENCRYPTION_PUBLIC": "SSL/TLS",
    "SOGO_D_SMTP_SERVER_PUBLIC": "smtp.example.org",
    "SOGO_D_SMTP_PORT_PUBLIC": 587,
    "SOGO_D_SMTP_ENCRYPTION_PUBLIC": "StartTLS",
}
KNOWN = ["example.org", "sso.org", "nomail.org", "off.org"]
DEFAULT_DOMAIN = {"default": True}


def _settings(mail=None, auth="plain", enabled=True):
    return {
        MailSettings.subparent: mail if mail is not None else MAIL,
        AuthSettings.subparent: {"SOGO_D_AUTH_TYPE": auth},
        UserModuleSettings.subparent: {"SOGO_D_CLIENT_CONFIG_ENABLED": enabled},
    }


DOMAINS = {
    "example.org": _settings(),
    "sso.org": _settings(auth="openid"),
    "nomail.org": _settings(mail={}),
    "off.org": _settings(enabled=False),
}


SYSTEM = {
    SystemSettings.subparent: {
        "SOGO_S_DOMAINLESS_LOGIN": False,
        "SOGO_S_REJECT_UNKNOWN_DOMAIN": True,
        "SOGO_S_KNOWN_DOMAIN": KNOWN,
    }
}


@pytest.fixture(autouse=True)
def read_domains(monkeypatch):
    read = []

    def domain_settings(user, default_domain_settings):
        read.append((user.domain, default_domain_settings))
        return DOMAINS[user.domain]

    monkeypatch.setattr(
        interface_module, "init_get_system_and_default_domain_settings", lambda: (SYSTEM, DEFAULT_DOMAIN)
    )
    monkeypatch.setattr(interface_module, "init_get_user_domain_settings", domain_settings)
    return read


def _interface():
    return InterfaceClientConfig(SimpleNamespace())


def _autodiscover_body(address, schema=OUTLOOK):
    return (
        '<Autodiscover xmlns="http://schemas.microsoft.com/exchange/autodiscover/outlook/requestschema/2006">'
        f"<Request><EMailAddress>{address}</EMailAddress>"
        f"<AcceptableResponseSchema>{schema}</AcceptableResponseSchema></Request></Autodiscover>"
    ).encode("utf-8")


def test_autoconfig(read_domains):
    content, status, headers = _interface().get_autoconfig("JDoe@Example.ORG")
    assert status == 200 and headers == {"Content-Type": "text/xml; charset=utf-8"}
    provider = ElementTree.fromstring(content).find("emailProvider")
    assert provider.get("id") == "example.org"
    assert provider.find("incomingServer").findtext("username") == "%EMAILADDRESS%"
    assert read_domains == [("example.org", DEFAULT_DOMAIN)]


def test_autodiscover_keeps_the_case_of_the_local_part():
    content, status, _ = _interface().get_autodiscover(_autodiscover_body("JDoe@Example.ORG"))
    assert status == 200 and "<LoginName>JDoe@example.org</LoginName>" in content


@pytest.mark.parametrize("address", ["jdoe@sso.org", "jdoe@nomail.org", "jdoe@off.org"])
def test_domain_gives_nothing(address):
    assert _interface().get_autoconfig(address) == ("", 404, {})
    assert _interface().get_autodiscover(_autodiscover_body(address)) == ("", 404, {})


@pytest.mark.parametrize(
    "address",
    [
        None,
        "",
        "jdoe",
        "jdoe@unknown.org",
        "jdoe@exa mple.org",
        " jdoe@example.org",
        "jdoe@example.org\x00",
        "a@b@example.org",
    ],
)
def test_address_refused_before_its_domain_is_read(read_domains, address):
    assert _interface().get_autoconfig(address) == ("", 404, {})
    assert read_domains == []


def test_unknown_domain_allowed_gets_its_settings(read_domains, monkeypatch):
    monkeypatch.setitem(DOMAINS, "gmail.com", _settings())
    monkeypatch.setitem(SYSTEM[SystemSettings.subparent], "SOGO_S_REJECT_UNKNOWN_DOMAIN", False)
    _, status, _ = _interface().get_autoconfig("jdoe@gmail.com")
    assert status == 200 and read_domains == [("gmail.com", DEFAULT_DOMAIN)]


def test_autodiscover_other_schema_not_found(read_domains):
    body = _autodiscover_body(LOGIN, schema="http://schemas.microsoft.com/exchange/autodiscover/mobilesync/x")
    assert _interface().get_autodiscover(body) == ("", 404, {})
    assert read_domains == []


@pytest.mark.parametrize("body", [b"not xml", b"<!DOCTYPE a []><a/>", _autodiscover_body("jdoe@example.org&#0;")])
def test_autodiscover_unreadable_body(body):
    assert _interface().get_autodiscover(body) == ("", 400, {})
