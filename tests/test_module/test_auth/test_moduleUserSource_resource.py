"""
Resource detection in the user sources (US_HAS_RESOURCE, US_FIELD_KIND, US_RESOURCE_KINDS, LDAP objectClass
calendarResource), maximum simultaneous bookings (US_RESOURCE_MULTIBOOKING) and the lookup by address.
"""
from unittest.mock import MagicMock

import pytest

from app.auth.User import User
from app.config.settings.DomainSettings import UserSourceSettingsObj
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.exceptions import AggravatedException


def _us(**settings) -> UserSourceSettingsObj:
    base = {"US_UID": "ldap", "US_TYPE": "ldap", "US_FIELD_UID": "uid", "US_FIELD_CN": "cn", "US_MAIL": ["mail"],
            "US_HAS_RESOURCE": True}
    base.update(settings)
    return UserSourceSettingsObj(base)


# ---------- Detection ----------

@pytest.mark.parametrize("record, expected", [
    ({"objectClass": ["top", "calendarResource"]}, True),
    ({"objectclass": ["CALENDARRESOURCE"]}, True),      # attribute name and value case ignored
    ({"objectClass": ["inetOrgPerson"]}, False),
    ({}, False),
])
def test_ldap_object_class_calendar_resource(record, expected):
    assert ModuleUserSource.is_resource_record(record, _us()) is expected


def test_object_class_is_ldap_only():
    assert ModuleUserSource.is_resource_record({"objectClass": ["calendarResource"]}, _us(US_TYPE="db")) is False


@pytest.mark.parametrize("record, expected", [
    ({"kind": ["location"]}, True),
    ({"kind": ["Thing"]}, True),                        # case ignored
    ({"kind": ["resource"]}, True),
    ({"kind": ["person", "location"]}, True),           # one value of a multi-valued field is enough
    ({"kind": ["group"]}, False),                       # no longer a resource kind by default
    ({"kind": [""]}, False),
    ({"kind": [None]}, False),
    ({}, False),                                        # missing: a normal user
])
def test_kind_field(record, expected):
    for us_type in ("ldap", "db"):
        assert ModuleUserSource.is_resource_record(record, _us(US_TYPE=us_type, US_FIELD_KIND="kind")) is expected


def test_custom_resource_kinds():
    us = _us(US_FIELD_KIND="kind", US_RESOURCE_KINDS=["group", "Room"])
    assert ModuleUserSource.is_resource_record({"kind": ["group"]}, us) is True
    assert ModuleUserSource.is_resource_record({"kind": ["room"]}, us) is True
    assert ModuleUserSource.is_resource_record({"kind": ["location"]}, us) is False


def test_kind_without_us_field_kind_is_ignored():
    assert ModuleUserSource.is_resource_record({"kind": ["location"]}, _us()) is False


def test_nothing_checked_without_us_has_resource():
    us = _us(US_HAS_RESOURCE=False, US_FIELD_KIND="kind")
    assert ModuleUserSource.is_resource_record({"objectClass": ["calendarResource"], "kind": ["location"]}, us) is False


def test_us_has_resource_defaults_to_false():
    assert UserSourceSettingsObj({"US_UID": "ldap"}).US_HAS_RESOURCE is False


def test_resource_user_class_is_set_on_fill():
    us = _us(US_FIELD_KIND="kind")
    user = User("room1", domain="acme.org")
    user.source_id = "ldap"
    user.mail = "room1@acme.org"
    ModuleUserSource({"ldap": us}).fill_user_with_source_info(user, {"kind": ["location"]})
    assert user.user_class == cs.USER_CLASS_RES


# ---------- Maximum simultaneous bookings ----------

@pytest.mark.parametrize("record, expected", [
    ({"nb": ["3"]}, 3),
    ({"nb": [2]}, 2),                                   # SQL integer
    ({"nb": ["0"]}, 0),
    ({"nb": ["-1"]}, -1),
    ({"nb": ["-5"]}, -1),
    ({"nb": ["many"]}, 0),
    ({}, 0),
])
def test_max_bookings(record, expected):
    assert ModuleUserSource.get_max_bookings(record, _us(US_RESOURCE_MULTIBOOKING="nb")) == expected


def test_max_bookings_without_setting_is_unlimited():
    assert ModuleUserSource.get_max_bookings({"nb": ["3"]}, _us()) == 0


# ---------- Lookup by address ----------

def _module_with_records(records: dict, **settings) -> tuple[ModuleUserSource, MagicMock]:
    client = MagicMock()
    client.get_user_info.side_effect = lambda email, *args, **kwargs: records.get(email, {})
    module = ModuleUserSource({"ldap": _us(US_FIELD_KIND="kind", US_RESOURCE_MULTIBOOKING="nb", **settings)})
    module._get_manager_for_user_source = MagicMock(return_value=client)  # pylint: disable=protected-access
    return module, client


def test_find_resources_by_email():
    room = {"uid": ["room1"], "cn": ["Room 1"], "mail": ["room1@acme.org"], "kind": ["location"], "nb": ["2"]}
    bob = {"uid": ["bob"], "cn": ["Bob"], "mail": ["bob@acme.org"]}
    module, _ = _module_with_records({"room1@acme.org": room, "bob@acme.org": bob},
                                     US_RESOURCE_DEFAULT_ACL="view-all")

    found = module.find_resources_by_email(User("alice@acme.org"), ["Room1@acme.org", "bob@acme.org", "ext@other.org"])

    assert list(found) == ["room1@acme.org"]
    resource = found["room1@acme.org"]
    assert (resource.uid, resource.email, resource.cn, resource.source_id) == ("room1", "room1@acme.org", "Room 1", "ldap")
    assert resource.max_bookings == 2
    assert resource.default_acl == "view-all"


def test_find_resources_does_nothing_without_resource_source():
    module, client = _module_with_records({}, US_HAS_RESOURCE=False)
    assert module.has_resource_source() is False
    assert not module.find_resources_by_email(User("alice@acme.org"), ["room1@acme.org"])
    client.get_user_info.assert_not_called()


def test_find_resources_skips_ambiguous_address():
    client = MagicMock()
    client.get_user_info.side_effect = AggravatedException(error=err.ERROR_US_NOT_UNIQUE_USER)
    module = ModuleUserSource({"ldap": _us(US_FIELD_KIND="kind")})
    module._get_manager_for_user_source = MagicMock(return_value=client)  # pylint: disable=protected-access
    assert not module.find_resources_by_email(User("alice@acme.org"), ["room1@acme.org"])


# ---------- Lookup by uid, listing and search ----------

_ROOM = {"uid": ["room1"], "cn": ["Room 1"], "mail": ["room1@acme.org"], "kind": ["location"], "nb": ["2"],
         "description": ["2nd floor"]}
_BOB = {"uid": ["bob"], "cn": ["Bob"], "mail": ["bob@acme.org"]}


def test_find_resources_by_uid():
    module, client = _module_with_records({"room1": _ROOM, "bob": _BOB})

    found = module.find_resources_by_uid(User("alice@acme.org"), ["room1", "bob", "nobody"])

    assert list(found) == ["room1"]
    assert (found["room1"].email, found["room1"].max_bookings) == ("room1@acme.org", 2)
    condition = client.get_user_info.call_args_list[0].args[1]
    assert (condition.param_name, condition.param_value) == ("uid", client.get_user_info.call_args_list[0].args[0])


def test_find_resources_by_uid_without_resource_source():
    module, client = _module_with_records({"room1": _ROOM}, US_HAS_RESOURCE=False)
    assert not module.find_resources_by_uid(User("alice@acme.org"), ["room1"])
    client.get_user_info.assert_not_called()


def _searching_module(records: list[dict], **settings) -> tuple[ModuleUserSource, MagicMock]:
    client = MagicMock()
    client.search_user.side_effect = lambda *args, **kwargs: iter([{"total": None}, *records])
    module = ModuleUserSource({"ldap": _us(**{"US_FIELD_KIND": "kind", "US_RESOURCE_MULTIBOOKING": "nb", **settings})})
    module._get_manager_for_user_source = MagicMock(return_value=client)  # pylint: disable=protected-access
    return module, client


def test_list_all_resources_keeps_resources_only():
    module, client = _searching_module([_BOB, _ROOM, {"uid": ["beamer"], "cn": ["beamer"], "mail": ["b@acme.org"],
                                                      "kind": ["thing"]}])

    resources = module.list_all_resources(User("", domain="acme.org"))

    assert [r.uid for r in resources] == ["beamer", "room1"]          # sorted by name, Bob left out
    condition = client.search_user.call_args.args[1]
    assert {c.param_value for c in condition.conditions} == {"location", "thing", "resource", "calendarResource"}


def test_list_all_resources_skips_source_that_cannot_tell_resources():
    module, client = _searching_module([_ROOM], US_TYPE="db", US_FIELD_KIND="")
    assert not module.list_all_resources(User("", domain="acme.org"))
    client.search_user.assert_not_called()


def test_search_resources():
    module, client = _searching_module([_ROOM, _BOB], US_RESOURCE_SEARCH=["cn", "description"],
                                       US_RESOURCE_EXTRA_INFO="Description")

    found = module.search_resources("floor", User("alice@acme.org"), limit=10)

    assert found == [{"us_uid": "ldap", "uid": "room1", "name": "Room 1", "email": "room1@acme.org",
                      "description": "2nd floor", "kind": "location", "max_bookings": 2}]
    text_condition = client.search_user.call_args.args[1].conditions[1]
    assert [(c.param_name, c.pattern) for c in text_condition.conditions] == [("cn", "*floor*"), ("description", "*floor*")]


def test_search_resources_without_search_fields_uses_uid_name_and_mail():
    module, client = _searching_module([_ROOM], US_TYPE="db")
    module.search_resources("roo", User("alice@acme.org"))
    text_condition = client.search_user.call_args.args[1].conditions[1]
    assert [(c.param_name, c.pattern) for c in text_condition.conditions] == [
        ("uid", "%roo%"), ("cn", "%roo%"), ("mail", "%roo%")]


def test_search_resources_respects_the_limit_and_skips_sources_without_resources():
    module, client = _searching_module([_ROOM, _ROOM])
    assert len(module.search_resources("", User("alice@acme.org"), limit=1)) == 1
    module_off, client_off = _searching_module([_ROOM], US_HAS_RESOURCE=False)
    assert not module_off.search_resources("", User("alice@acme.org"))
    client_off.search_user.assert_not_called()
    assert client.search_user.call_count == 1
