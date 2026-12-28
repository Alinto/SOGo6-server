"""
API when SOGO_AES_ENC_KEY is not the key of the encrypted data (state SOGO_BAD_KEY)
"""
from unittest.mock import MagicMock

import pytest

from app.api.create_app import create_app
from app.config.settings.ProcessSetting import process_config
from app.interface.admin import InterfaceApiAdminConfig as interface_file
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.exceptions import RequestException

URL = "/api/admin/v1/config/encryption-key"
OLD_KEY = "old-key-0123456789abcdef"


@pytest.fixture
def key_module(monkeypatch):
    module = MagicMock()
    module.change_key.return_value = {"converted": 3, "unreadable": 0}
    monkeypatch.setattr(interface_file, "ModuleEncryptionKey", lambda _: module)
    monkeypatch.setattr(interface_file, "ModuleAdminConfig", MagicMock())
    return module


@pytest.fixture
def client():
    app = create_app(cs.SOGO_BAD_KEY)
    app.testing = True
    return app.test_client()


@pytest.fixture
def admin_headers(client):
    resp = client.post("/api/admin/v1/auth/login", json={"username": process_config.SOGO_P_ADMIN,
                                                         "password": process_config.SOGO_P_ADMIN_PWD})
    assert resp.status_code == 200, resp.get_json()
    return {"Authorization": f"Bearer {resp.get_json()['data']['jwt_token']}"}


def test_basic_api_is_blocked(client):
    resp = client.get("/api/user/v1/system")
    assert resp.status_code == 503
    assert resp.get_json()["error_code"] == err.ERROR_ENCRYPTION_KEY_CHANGED.c


def test_change_key(client, admin_headers, key_module):
    resp = client.post(URL, json={"old_key": OLD_KEY}, headers=admin_headers)
    assert resp.status_code == 200
    assert resp.get_json()["data"] == {"converted": 3, "unreadable": 0}
    key_module.change_key.assert_called_once_with(OLD_KEY)
    key_module.close.assert_called_once()


def test_change_key_refused(client, admin_headers, key_module):
    key_module.change_key.side_effect = RequestException(error=err.ERROR_ENCRYPTION_KEY_WRONG_OLD)
    resp = client.post(URL, json={"old_key": OLD_KEY}, headers=admin_headers)
    assert resp.status_code == 400
    assert resp.get_json()["error_code"] == err.ERROR_ENCRYPTION_KEY_WRONG_OLD.c
    key_module.close.assert_called_once()


def test_change_key_needs_an_admin(client, key_module):
    assert client.post(URL, json={"old_key": OLD_KEY}).status_code == 401
    key_module.change_key.assert_not_called()


def test_change_key_does_not_echo_the_key(client, admin_headers, key_module):
    resp = client.post(URL, json={"old_key": "short-secret"}, headers=admin_headers)
    assert resp.status_code == 400
    assert "short-secret" not in resp.get_data(as_text=True)
    key_module.change_key.assert_not_called()


LOST = {"settings": [{"domain": None, "setting": "USER_SOURCE.ldap1.US_LDAP_BIND_DN_PWD"}],
        "external_accounts": [{"uid": "jdoe", "account_id": "a1", "server": "mail_server"}],
        "mail_keys": [{"uid": "jdoe", "protocol": "pgp", "email": "jdoe@example.org", "fingerprint": "ab12"}]}


@pytest.mark.parametrize("body, confirm", [({}, False), ({"confirm": False}, False), ({"confirm": True}, True)])
def test_reset(client, admin_headers, key_module, body, confirm):
    key_module.reset.return_value = {"is_reset": confirm, **LOST}
    resp = client.post(f"{URL}/reset", json=body, headers=admin_headers)
    assert resp.status_code == 200
    assert resp.get_json()["data"] == {"is_reset": confirm, **LOST}
    key_module.reset.assert_called_once_with(confirm)
    key_module.close.assert_called_once()


def test_reset_refused(client, admin_headers, key_module):
    key_module.reset.side_effect = RequestException(error=err.ERROR_ENCRYPTION_KEY_UNCHANGED)
    resp = client.post(f"{URL}/reset", json={"confirm": True}, headers=admin_headers)
    assert resp.status_code == 409
    key_module.close.assert_called_once()


def test_reset_needs_an_admin(client, key_module):
    assert client.post(f"{URL}/reset", json={"confirm": True}).status_code == 401
    key_module.reset.assert_not_called()
