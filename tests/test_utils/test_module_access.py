"""
Tests for SOGO_D_MODULE_ACCESS: the helper and the before_request of each module's blueprints
"""
from http import HTTPStatus

import pytest
from flask import Flask, g

from app.api.v1.calendar.ApiCalendar import init_calendar_config
from app.api.v1.contact.ApiContact import init_contact_config
from app.api.v1.mail.ApiMailFilter import init_filter_config
from app.api.v1.mail.ApiMailFolder import init_mail_config as init_mail_folder_config
from app.api.v1.mail.ApiMailKeys import init_mail_contact_keys, init_mail_keys
from app.api.v1.mail.ApiMailMail import init_mail_config as init_mail_mail_config
from app.api.v1.mail.ApiMailMailbox import init_mail_config as init_mail_mailbox_config
from app.api.v1.mail.ApiMailSend import init_mail_config as init_mail_send_config
from app.config.settings.DomainSettings import UserModuleSettings
from app.utils import errors as err
from app.utils.api.module_access import is_module_disabled


@pytest.fixture(name="flask_app")
def fixture_flask_app() -> Flask:
    return Flask(__name__)


def _set_module_access(modules: list[str]) -> None:
    g.user_domain_settings = {UserModuleSettings.subparent: {"SOGO_D_MODULE_ACCESS": modules}}


@pytest.mark.parametrize("allowed, module, expected", [
    (["mail", "calendar", "contact"], "mail", False),
    (["calendar", "contact"], "mail", True),
    (["calendar", "contact"], "calendar", False),
    ([], "contact", True),
])
def test_is_module_disabled(flask_app, allowed, module, expected):
    with flask_app.app_context():
        _set_module_access(allowed)
        assert is_module_disabled(module) is expected


@pytest.mark.parametrize("domain_settings", [None, {}, {UserModuleSettings.subparent: {}}])
def test_is_module_disabled_without_setting_allows_all(flask_app, domain_settings):
    """No domain settings (anonymous request) or no SOGO_D_MODULE_ACCESS: the schema default, all modules"""
    with flask_app.app_context():
        if domain_settings is not None:
            g.user_domain_settings = domain_settings
        for module in ("mail", "calendar", "contact"):
            assert is_module_disabled(module) is False


@pytest.mark.parametrize("hook, module", [
    (init_mail_mailbox_config, "mail"),
    (init_mail_folder_config, "mail"),
    (init_mail_mail_config, "mail"),
    (init_mail_send_config, "mail"),
    (init_filter_config, "mail"),
    (init_mail_keys, "mail"),
    (init_mail_contact_keys, "mail"),
    (init_calendar_config, "calendar"),
    (init_contact_config, "contact"),
])
def test_before_request_refuses_disabled_module(flask_app, hook, module):
    """Every blueprint of a module returns 403 ERROR_MODULE_DISABLED when the domain disabled it"""
    with flask_app.test_request_context("/"):
        _set_module_access([m for m in ("mail", "calendar", "contact") if m != module])
        body, status = hook()
    assert status == HTTPStatus.FORBIDDEN
    assert body["error_code"] == err.ERROR_MODULE_DISABLED.c
