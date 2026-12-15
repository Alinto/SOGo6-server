"""Unit tests for the configurations the users download or open: Apple profiles, DAVx5 link, manual parameters."""

import plistlib
from dataclasses import replace

import pytest

from app.manager.clientconfig.model.ClientConfig import ClientConfig
from app.manager.clientconfig.model.ClientConfigAddressBook import ClientConfigAddressBook
from app.manager.clientconfig.model.ClientConfigDav import ClientConfigDav
from app.manager.clientconfig.model.ClientConfigMail import ClientConfigMail
from app.manager.clientconfig.model.ClientConfigServer import ClientConfigServer
from app.manager.clientconfig.model.enums.ClientConfigSecurity import ClientConfigSecurity
from app.manager.clientconfig.serializer.ClientConfigSerializerDavx5Url import ClientConfigSerializerDavx5Url
from app.manager.clientconfig.serializer.ClientConfigSerializerDict import ClientConfigSerializerDict
from app.manager.clientconfig.serializer.ClientConfigSerializerMobileconfig import ClientConfigSerializerMobileconfig
from app.manager.clientconfig.serializer.ClientConfigSerializerMobileconfigMacos import (
    ClientConfigSerializerMobileconfigMacos,
)

LOGIN = "jdoe@example.org"
MAIL = ClientConfigMail(
    incoming=ClientConfigServer("imap.example.org", 993, ClientConfigSecurity.SSL_TLS, "jdoe"),
    outgoing=ClientConfigServer("smtp.example.org", 587, ClientConfigSecurity.STARTTLS, "jdoe"),
)
DAV = ClientConfigDav(origin="https://dav.example.org", principal_path=f"/dav/{LOGIN}/", username=LOGIN)
CONFIG = ClientConfig(
    login=LOGIN,
    address=LOGIN,
    display_name="R&D <équipe>",
    organization="example.org",
    mail=MAIL,
    caldav=DAV,
    carddav=DAV,
    address_books=(
        ClientConfigAddressBook("Personal contacts", f"{LOGIN}!personal", f"/dav/{LOGIN}!personal/"),
        ClientConfigAddressBook("R&D <équipe>", f"{LOGIN}!k2", f"/dav/{LOGIN}!k2/"),
    ),
)


def _profile(serializer, config=CONFIG):
    return plistlib.loads(serializer.serialize(config).encode("utf-8"))


def _payloads(profile, payload_type):
    return [payload for payload in profile["PayloadContent"] if payload["PayloadType"] == payload_type]


def test_profile_accounts():
    profile = _profile(ClientConfigSerializerMobileconfig())
    assert profile["PayloadType"] == "Configuration"
    assert profile["PayloadIdentifier"].startswith("org.example.sogo6.")
    (mail,) = _payloads(profile, "com.apple.mail.managed")
    assert (mail["IncomingMailServerHostName"], mail["IncomingMailServerPortNumber"]) == ("imap.example.org", 993)
    assert mail["IncomingMailServerUseSSL"] and mail["OutgoingMailServerUseSSL"]
    assert (mail["IncomingMailServerUsername"], mail["EmailAddress"]) == ("jdoe", LOGIN)
    assert mail["EmailAccountName"] == "R&D <équipe>"
    (caldav,) = _payloads(profile, "com.apple.caldav.account")
    assert (caldav["CalDAVHostName"], caldav["CalDAVPort"], caldav["CalDAVUseSSL"]) == ("dav.example.org", 443, True)
    assert (caldav["CalDAVPrincipalURL"], caldav["CalDAVUsername"]) == ("/dav/jdoe@example.org/", LOGIN)
    (carddav,) = _payloads(profile, "com.apple.carddav.account")
    assert carddav["CardDAVUsername"] == LOGIN


def test_profile_principal_path_encoded_once():
    dav = replace(DAV, principal_path="/dav/jean+test@example.org/")
    profile = _profile(ClientConfigSerializerMobileconfig(), replace(CONFIG, caldav=dav))
    (caldav,) = _payloads(profile, "com.apple.caldav.account")
    assert caldav["CalDAVPrincipalURL"] == "/dav/jean+test@example.org/"
    dav = replace(DAV, principal_path="/dav/jean test/")
    profile = _profile(ClientConfigSerializerMobileconfig(), replace(CONFIG, caldav=dav))
    (caldav,) = _payloads(profile, "com.apple.caldav.account")
    assert caldav["CalDAVPrincipalURL"] == "/dav/jean%20test/"


@pytest.mark.parametrize(
    "config, absent",
    [
        (replace(CONFIG, mail=None), "com.apple.mail.managed"),
        (replace(CONFIG, caldav=None), "com.apple.caldav.account"),
        (replace(CONFIG, carddav=None), "com.apple.carddav.account"),
    ],
)
def test_profile_without_an_account(config, absent):
    assert not _payloads(_profile(ClientConfigSerializerMobileconfig(), config), absent)


def test_profile_identifiers_stable():
    serializer = ClientConfigSerializerMobileconfig()
    assert serializer.serialize(CONFIG) == serializer.serialize(CONFIG)
    identifiers = [payload["PayloadUUID"] for payload in _profile(serializer)["PayloadContent"]]
    assert len(set(identifiers)) == len(identifiers)


def test_macos_one_carddav_account_per_address_book():
    accounts = _payloads(_profile(ClientConfigSerializerMobileconfigMacos()), "com.apple.carddav.account")
    assert [account["CardDAVUsername"] for account in accounts] == [f"{LOGIN}!personal", f"{LOGIN}!k2"]
    assert accounts[1]["CardDAVPrincipalURL"] == "/dav/jdoe@example.org!k2/"
    assert accounts[1]["CardDAVAccountDescription"] == "R&D <équipe>"
    single = _payloads(
        _profile(ClientConfigSerializerMobileconfigMacos(), replace(CONFIG, address_books=())),
        "com.apple.carddav.account",
    )
    assert [account["CardDAVUsername"] for account in single] == [LOGIN]


@pytest.mark.parametrize(
    "origin, login, link",
    [
        ("https://dav.example.org", LOGIN, "davx5://jdoe%40example.org@dav.example.org/dav/jdoe%40example.org/"),
        (
            "https://dav.example.org:8443",
            "jean+test@example.org",
            "davx5://jean%2Btest%40example.org@dav.example.org:8443/dav/jean%2Btest%40example.org/",
        ),
        ("http://h:8080", LOGIN, "caldav://jdoe%40example.org@h:8080/dav/jdoe%40example.org/"),
    ],
)
def test_davx5_link(origin, login, link):
    dav = ClientConfigDav(origin=origin, principal_path=f"/dav/{login}/", username=login)
    assert ClientConfigSerializerDavx5Url().serialize(replace(CONFIG, caldav=dav, carddav=dav)) == link


def test_davx5_link_without_dav():
    with pytest.raises(ValueError):
        ClientConfigSerializerDavx5Url().serialize(replace(CONFIG, caldav=None, carddav=None))


def test_manual_parameters():
    manual = ClientConfigSerializerDict().serialize(replace(CONFIG, carddav=None))
    assert manual["mail"]["imap"] == {
        "host": "imap.example.org",
        "port": 993,
        "security": "SSL/TLS",
        "username": "jdoe",
    }
    assert manual["mail"]["smtp"]["security"] == "StartTLS"
    assert manual["caldav"] == {"url": "https://dav.example.org/dav/jdoe@example.org/", "username": LOGIN}
    assert manual["carddav"] is None
    assert ClientConfigSerializerDict().serialize(replace(CONFIG, mail=None))["mail"] is None
