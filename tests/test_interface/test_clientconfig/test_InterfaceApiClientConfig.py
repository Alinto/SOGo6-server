"""Unit tests for InterfaceApiClientConfig: what each client receives and the downloads."""

import plistlib
from types import SimpleNamespace

import pytest
from flask import Flask
from flask_smorest import Api

import app.api.create_app as create_app_module
import app.interface.clientconfig.InterfaceApiClientConfig as interface_module
from app.api.v1.clientconfig.ApiClientConfig import blp as clientconfig_blp
from app.auth.User import User
from app.config.settings.DomainSettings import AuthSettings, CalendarContactSettings, MailSettings, UserModuleSettings
from app.interface.clientconfig.InterfaceApiClientConfig import InterfaceApiClientConfig
from app.module.contact.model.CardAddressBook import CardAddressBook
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.api.external_url import build_external_url

LOGIN = "jdoe@example.org"
MAIL = {
    "SOGO_D_IMAP_SERVER_PUBLIC": "imap.example.org",
    "SOGO_D_IMAP_PORT_PUBLIC": 993,
    "SOGO_D_IMAP_ENCRYPTION_PUBLIC": "SSL/TLS",
    "SOGO_D_SMTP_SERVER_PUBLIC": "smtp.example.org",
    "SOGO_D_SMTP_PORT_PUBLIC": 587,
    "SOGO_D_SMTP_ENCRYPTION_PUBLIC": "StartTLS",
}
DAV = {"SOGO_D_DAV_URL_PUBLIC": "https://dav.example.org", "SOGO_D_CALDAV_ENABLED": True, "SOGO_D_CARDAV_ENABLED": True}


def _settings(mail=None, dav=None, auth="plain"):
    return {
        MailSettings.subparent: mail if mail is not None else MAIL,
        CalendarContactSettings.subparent: dav if dav is not None else DAV,
        AuthSettings.subparent: {"SOGO_D_AUTH_TYPE": auth},
    }


class FakeCache:
    def __init__(self):
        self.values = {}

    def set(self, key, value, ttl, nx=False):
        self.values[key] = value
        return True

    def pop(self, key, expected_type):
        return self.values.pop(key, None)


class FakeModuleContact:
    def __init__(self, *args, **kwargs):
        pass

    def set_anyone_scope(self, scope):
        self.anyone_scope = scope

    def get_all_addressbooks(self, user, user_sources=None):
        return [
            CardAddressBook(user_uid=LOGIN, name="Personal contacts", key="k1", is_default=True),
            CardAddressBook(user_uid="bob@example.org", name="Bob's team", key="k2"),
        ]


class FakeUserSources:
    calls = []

    def __init__(self):
        self.all_user_sources = {
            "ldap_ex": SimpleNamespace(US_AUTO_SEARCH=True),
            "db_ex": SimpleNamespace(US_AUTO_SEARCH=False),
        }

    @staticmethod
    def init_from_domain_settings(settings):
        FakeUserSources.calls.append(settings)
        return FakeUserSources()

    def list_user_sources(self):
        return [{"key": "db_ex", "name": "DB"}, {"key": "ldap_ex", "name": "Directory"}]


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    cache = FakeCache()
    FakeUserSources.calls = []
    monkeypatch.setattr(interface_module, "sogo_cache", lambda: cache)
    monkeypatch.setattr(interface_module, "sogo_agent", lambda: None)
    monkeypatch.setattr(interface_module, "ModuleContact", FakeModuleContact)
    monkeypatch.setattr(interface_module, "ModuleUserSource", FakeUserSources)
    monkeypatch.setattr(
        interface_module, "build_external_url", lambda endpoint, base, **values: f"https://sogo/d/{values['token']}"
    )


def _interface(settings=None):
    user = User(LOGIN)
    user.mail = LOGIN
    user.cn = "John Doe"
    user.login_mail_server = "jdoe"
    process = SimpleNamespace(SOGO_P_PUBLIC_BASE_URL="")
    return InterfaceApiClientConfig(process, settings or _settings(), user)


def test_clients_and_manual_parameters():
    body, status = _interface().get_client_configs()
    assert status == 200
    clients = body["data"]["clients"]
    assert [client["client"] for client in clients] == ["ios", "macos", "davx5"]
    assert clients[2]["link"] == "davx5://jdoe%40example.org@dav.example.org/dav/jdoe%40example.org/"
    manual = body["data"]["manual"]
    assert manual["mail"]["imap"]["username"] == "jdoe"
    assert manual["caldav"]["url"] == "https://dav.example.org/dav/jdoe@example.org/"


@pytest.mark.parametrize(
    "settings, mail, caldav, carddav",
    [
        (_settings(mail={**MAIL, "SOGO_D_SMTP_SERVER_PUBLIC": ""}), False, True, True),
        (_settings(dav={**DAV, "SOGO_D_DAV_URL_PUBLIC": ""}), True, False, False),
        (_settings(dav={**DAV, "SOGO_D_CALDAV_ENABLED": False}), True, False, False),
        (_settings(dav={**DAV, "SOGO_D_CARDAV_ENABLED": False}), True, True, False),
    ],
)
def test_accounts_left_out(settings, mail, caldav, carddav):
    manual = _interface(settings).get_client_configs()[0]["data"]["manual"]
    assert (manual["mail"] is not None, manual["caldav"] is not None, manual["carddav"] is not None) == (
        mail,
        caldav,
        carddav,
    )


@pytest.mark.parametrize(
    "settings", [_settings(mail={}, dav={**DAV, "SOGO_D_DAV_URL_PUBLIC": ""}), _settings(auth="openid")]
)
def test_nothing_to_configure(settings):
    body, status = _interface(settings).get_client_configs()
    assert (status, body["error_code"]) == (404, err.ERROR_CLIENT_CONFIG_NOTHING_TO_CONFIGURE.c)


def test_davx5_left_out_without_dav():
    clients = _interface(_settings(dav={**DAV, "SOGO_D_DAV_URL_PUBLIC": ""})).get_client_configs()[0]["data"]["clients"]
    assert [client["client"] for client in clients] == ["ios", "macos"]


def test_macos_download_once():
    interface = _interface()
    body, status = interface.create_download("macos")
    assert status == 200 and body["data"]["expires_in"] == 300
    token = body["data"]["url"].rsplit("/", 1)[1]
    content, status, headers = interface.take_download(token)
    assert status == 200 and headers["Content-Type"] == "application/x-apple-aspen-config"
    assert headers["Content-Disposition"] == 'attachment; filename="example.org.mobileconfig"'
    accounts = [
        payload
        for payload in plistlib.loads(content.encode("utf-8"))["PayloadContent"]
        if payload["PayloadType"] == "com.apple.carddav.account"
    ]
    assert [account["CardDAVUsername"] for account in accounts] == [
        f"{LOGIN}!personal",
        f"{LOGIN}!bob_A_example_D_org_k2",
        f"{LOGIN}!ldap_ex",
    ]
    body, status = interface.take_download(token)
    assert (status, body["error_code"]) == (404, err.ERROR_CLIENT_CONFIG_DOWNLOAD_NOT_FOUND.c)


def test_download_link_in_the_version_of_the_request(monkeypatch):
    monkeypatch.setattr(interface_module, "build_external_url", build_external_url)
    monkeypatch.setattr(create_app_module, "all_apis", {"v2": {cs.API_BASIC: [clientconfig_blp]}})
    app = Flask(__name__)
    app.config.update(BASIC_API_TITLE="SOGo", BASIC_API_VERSION="v2", BASIC_OPENAPI_VERSION="3.0.2")
    create_app_module.register_route(Api(app, config_prefix="BASIC_"), cs.API_BASIC, cs.SOGO_OK)
    with app.test_request_context("/api/user/v2/client-configs/ios/download", method="POST"):
        body, _ = _interface().create_download("ios")
    assert body["data"]["url"].startswith("http://localhost/api/user/v2/client-configs/downloads/")


@pytest.mark.parametrize(
    "client, error",
    [("davx5", err.ERROR_CLIENT_CONFIG_NOT_A_FILE), ("android", err.ERROR_CLIENT_CONFIG_UNKNOWN_CLIENT)],
)
def test_download_refused(client, error):
    body, _ = _interface().create_download(client)
    assert body["error_code"] == error.c


def test_smtp_login_of_the_outgoing_server():
    interface = _interface()
    interface.user.login_mail_outgoing = "jdoe-out"
    manual = interface.get_client_configs()[0]["data"]["manual"]
    assert (manual["mail"]["imap"]["username"], manual["mail"]["smtp"]["username"]) == ("jdoe", "jdoe-out")


def test_download_file_name_not_latin():
    interface = _interface()
    interface.user.mail = "jdoe@exämple.org"
    token = interface.create_download("ios")[0]["data"]["url"].rsplit("/", 1)[1]
    _, status, headers = interface.take_download(token)
    assert status == 200
    assert headers["Content-Disposition"] == "attachment; filename*=UTF-8''ex%C3%A4mple.org.mobileconfig"


def _disabled():
    return {**_settings(), UserModuleSettings.subparent: {"SOGO_D_CLIENT_CONFIG_ENABLED": False}}


def test_disabled_for_the_domain():
    interface = _interface(_disabled())
    body, status = interface.get_client_configs()
    assert (status, body["error_code"]) == (403, err.ERROR_CLIENT_CONFIG_DISABLED.c)
    body, status = interface.create_download("ios")
    assert (status, body["error_code"]) == (403, err.ERROR_CLIENT_CONFIG_DISABLED.c)
