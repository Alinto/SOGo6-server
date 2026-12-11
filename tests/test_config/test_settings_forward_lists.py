"""
Forward / notify whitelist and blacklist of MailSettings: an entry cannot be in both lists.
"""
import pytest
from marshmallow import ValidationError

from app.config.settings.DomainSettings import MailSettings


@pytest.mark.parametrize("kind", ["FORWARD", "NOTIFY"])
def test_entry_in_both_lists_is_refused(kind):
    with pytest.raises(ValidationError) as error:
        MailSettings().load({f"SOGO_D_{kind}_WHITELIST": ["partner.org", "Bob@Acme.org"],
                             f"SOGO_D_{kind}_BLACKLIST": [" bob@acme.org", "gmail.com"]})

    assert error.value.messages == {f"SOGO_D_{kind}_BLACKLIST": [f"Also in SOGO_D_{kind}_WHITELIST: bob@acme.org"]}


def test_disjoint_lists_and_cross_kind_entries_are_accepted():
    data = MailSettings().load({"SOGO_D_FORWARD_WHITELIST": ["partner.org"], "SOGO_D_FORWARD_BLACKLIST": ["gmail.com"],
                                "SOGO_D_NOTIFY_BLACKLIST": ["partner.org"]})

    assert data["SOGO_D_FORWARD_WHITELIST"] == ["partner.org"]
    assert data["SOGO_D_NOTIFY_BLACKLIST"] == ["partner.org"]


def test_one_list_alone_is_accepted():
    assert MailSettings().load({"SOGO_D_FORWARD_BLACKLIST": ["gmail.com"]})["SOGO_D_FORWARD_BLACKLIST"] == ["gmail.com"]
