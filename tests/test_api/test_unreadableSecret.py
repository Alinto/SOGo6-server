"""
API when a secret setting can't be decrypted (SOGO_AES_ENC_KEY has changed)
"""
import pytest

from app.api import create_app as create_app_module
from app.api.create_app import create_app
from app.utils import constants as cs
from app.utils.errors import ERROR_CONFIG_ERROR
from app.utils.exceptions import UnreadableSecretException


@pytest.fixture
def client(monkeypatch):
    def fake_request_settings(keep_unreadable_secrets=False):
        if not keep_unreadable_secrets:
            raise UnreadableSecretException("unreadable", ERROR_CONFIG_ERROR)
        return {}, {}, {}
    monkeypatch.setattr(create_app_module, "init_get_request_settings", fake_request_settings)
    app = create_app(cs.SOGO_OK)
    app.testing = True
    return app.test_client()


def test_basic_api_answers_a_config_error(client):
    resp = client.get("/api/user/v1/system")
    assert resp.status_code == 500
    assert ERROR_CONFIG_ERROR.c in resp.get_data(as_text=True)


def test_admin_api_still_works(client):
    """The admin login is not blocked: wrong credentials are refused as usual"""
    resp = client.post("/api/admin/v1/auth/login", json={"username": "nobody", "password": "wrong"})
    assert resp.status_code != 404
    assert ERROR_CONFIG_ERROR.c not in resp.get_data(as_text=True)
