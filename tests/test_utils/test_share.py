"""
Tests for the folder sharing/export policy helpers of app.utils.api.share
"""
import pytest
from flask import Flask, g

from app.config.settings.DomainSettings import UserModuleSettings
from app.utils import constants as cs
from app.utils.api.share import is_export_forbidden, is_export_request, is_share_any_auth_forbidden


@pytest.fixture(name="flask_app")
def fixture_flask_app() -> Flask:
    """Minimal app whose routes mimic the mail folder rules (folder_name is a <path:>)"""
    flask_app = Flask(__name__)
    flask_app.add_url_rule("/mail/<path:folder_name>/export", "export", lambda folder_name: "")
    flask_app.add_url_rule("/mail/<path:folder_name>", "folder", lambda folder_name: "")
    return flask_app


def _set_module_settings(settings: dict) -> None:
    g.user_domain_settings = {UserModuleSettings.subparent: settings}


@pytest.mark.parametrize("path, expected", [
    ("/mail/INBOX/export", True),
    ("/mail/INBOX/sub/export", True),
    ("/mail/export", False),         # a folder named "export", not the export route
    ("/mail/INBOX", False),
    ("/unknown/route/export", False),  # no matching rule
])
def test_is_export_request(flask_app, path, expected):
    """Only the routes whose rule ends with /export are export requests"""
    with flask_app.test_request_context(path):
        assert is_export_request() is expected


@pytest.mark.parametrize("disabled, module, expected", [
    (["mail", "calendar", "contact"], "calendar", True),
    (["contact"], "contact", True),
    (["contact"], "mail", False),
    ([], "mail", False),
])
def test_is_export_forbidden(flask_app, disabled, module, expected):
    """Export is forbidden only for the modules listed in SOGO_D_FOLDER_DISABLE_EXPORT"""
    with flask_app.app_context():
        _set_module_settings({"SOGO_D_FOLDER_DISABLE_EXPORT": disabled})
        assert is_export_forbidden(module) is expected


def test_is_export_forbidden_missing_setting(flask_app):
    """No setting stored for the domain means export is allowed"""
    with flask_app.app_context():
        g.user_domain_settings = {}
        assert is_export_forbidden("mail") is False


@pytest.mark.parametrize("disabled, share_data, expected", [
    (["calendar"], [{"user_class": cs.USER_CLASS_ANY}], True),
    (["calendar"], [{"user_class": "user"}], False),
    ([], [{"user_class": cs.USER_CLASS_ANY}], False),
])
def test_is_share_any_auth_forbidden(flask_app, disabled, share_data, expected):
    """Sharing with anyone is forbidden only when the module is in SOGO_D_FOLDER_DISABLE_SHARING_ANY_AUTH"""
    with flask_app.app_context():
        _set_module_settings({"SOGO_D_FOLDER_DISABLE_SHARING_ANY_AUTH": disabled})
        assert is_share_any_auth_forbidden("calendar", share_data) is expected
