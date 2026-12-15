"""Unit tests for the routes of the discovery of the mail servers, out of the API - the interface is a fake."""

import pytest
from flask import Flask

import app.api.discovery.DiscoveryClientConfig as routes_module
from app.api.create_app import create_app
from app.api.discovery import discovery_blueprint
from app.utils import constants as cs


class FakeInterface:
    def __init__(self):
        self.asked = []

    def __call__(self, process_setting):
        return self

    def get_autoconfig(self, address):
        self.asked.append(("autoconfig", address))
        return "<clientConfig/>", 200, {"Content-Type": "text/xml; charset=utf-8"}

    def get_autodiscover(self, body):
        self.asked.append(("autodiscover", body))
        return "<Autodiscover/>", 200, {"Content-Type": "text/xml; charset=utf-8"}


@pytest.fixture
def interface(monkeypatch):
    fake = FakeInterface()
    monkeypatch.setattr(routes_module, "InterfaceClientConfig", fake)
    return fake


def _client():
    app = Flask(__name__)
    app.register_blueprint(discovery_blueprint)
    return app.test_client()


@pytest.mark.parametrize("path", ["/mail/config-v1.1.xml", "/.well-known/autoconfig/mail/config-v1.1.xml"])
def test_autoconfig(interface, path):
    response = _client().get(f"{path}?emailaddress=jdoe%40example.org")
    assert (response.status_code, response.data) == (200, b"<clientConfig/>")
    assert response.headers["Content-Type"] == "text/xml; charset=utf-8"
    assert interface.asked == [("autoconfig", "jdoe@example.org")]


def test_autoconfig_head_without_body(interface):
    response = _client().head("/mail/config-v1.1.xml?emailaddress=jdoe%40example.org")
    assert (response.status_code, response.data) == (200, b"")


@pytest.mark.parametrize("path", ["/autodiscover/autodiscover.xml", "/Autodiscover/Autodiscover.xml"])
def test_autodiscover(interface, path):
    response = _client().post(path, data=b"<Autodiscover/>", content_type="text/xml")
    assert (response.status_code, response.data) == (200, b"<Autodiscover/>")
    assert interface.asked == [("autodiscover", b"<Autodiscover/>")]


def test_discovery_out_of_the_api_once_configured():
    configured = {rule.rule for rule in create_app(cs.SOGO_OK).url_map.iter_rules()}
    assert {"/mail/config-v1.1.xml", "/autodiscover/autodiscover.xml"} <= configured
    assert not any(rule.startswith("/api/") and "config-v1.1" in rule for rule in configured)
    not_configured = {rule.rule for rule in create_app(cs.SOGO_NOT_INIT).url_map.iter_rules()}
    assert "/mail/config-v1.1.xml" not in not_configured
