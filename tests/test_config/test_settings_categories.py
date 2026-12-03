"""
Default calendar, contact and mail categories (SOGO_U_CALENDAR_CATEGORIES, SOGO_U_CONTACT_CATEGORIES, SOGO_U_MAIL_CATEGORIES): SOGo 5 built-ins, is_default, lowercase hex colors.
"""
import re

from app.config.settings.UserSettings import (DEFAULT_CALENDAR_CATEGORIES, DEFAULT_CONTACT_CATEGORIES, UserMailCategorySettings,
                                             UserCalendarCategorySettings, UserContactCategorySettings)


def test_built_in_categories_when_not_set():
    loaded = UserCalendarCategorySettings().load({})
    categories = loaded["SOGO_U_CALENDAR_CATEGORIES"]
    assert len(categories) == 22
    assert categories[0] == {"name": "CAL_CUSTOMER", "color": "#f8d800", "is_default": True}
    assert all(re.fullmatch(r"CAL_[A-Z_]+", c["name"]) for c in categories)
    assert all(c["is_default"] and re.fullmatch(r"#[0-9a-f]{6}", c["color"]) for c in categories)


def test_default_is_not_shared_between_loads():
    first = UserCalendarCategorySettings().load({})
    first["SOGO_U_CALENDAR_CATEGORIES"][0]["color"] = "#000000"
    second = UserCalendarCategorySettings().load({})
    assert second["SOGO_U_CALENDAR_CATEGORIES"][0]["color"] == "#f8d800"
    assert DEFAULT_CALENDAR_CATEGORIES[0]["color"] == "#f8d800"


def test_user_list_replaces_the_default():
    own = [{"name": "Team", "color": "#123456", "is_default": False}]
    loaded = UserCalendarCategorySettings().load({"SOGO_U_CALENDAR_CATEGORIES": own})
    assert loaded["SOGO_U_CALENDAR_CATEGORIES"] == own


def test_built_in_contact_categories_when_not_set():
    categories = UserContactCategorySettings().load({})["SOGO_U_CONTACT_CATEGORIES"]
    assert [c["name"] for c in categories] == [
        "CONTACT_COLLEAGUE", "CONTACT_COMPETITOR", "CONTACT_CUSTOMER", "CONTACT_FRIEND", "CONTACT_FAMILY",
        "CONTACT_BUSINESS_PARTNER", "CONTACT_PROVIDER", "CONTACT_PRESS", "CONTACT_VIP"]
    assert all(c["is_default"] and re.fullmatch(r"#[0-9a-f]{6}", c["color"]) for c in categories)
    assert DEFAULT_CONTACT_CATEGORIES[0]["name"] == "CONTACT_COLLEAGUE"


def test_built_in_mail_labels_are_the_standard_imap_keywords():
    categories = UserMailCategorySettings().load({})["SOGO_U_MAIL_CATEGORIES"]
    assert [c["name"] for c in categories] == ["$label1", "$label2", "$label3", "$label4", "$label5"]
    assert categories[0] == {"name": "$label1", "color": "#ff0000", "is_default": True, "label": ""}


def test_custom_mail_label_keeps_its_display_text():
    own = [{"name": "urgent", "color": "#123456", "is_default": False, "label": "Urgent client"}]
    assert UserMailCategorySettings().load({"SOGO_U_MAIL_CATEGORIES": own})["SOGO_U_MAIL_CATEGORIES"] == own
    # label is optional: categories saved before it existed load with an empty one
    old = [{"name": "urgent", "color": "#123456", "is_default": False}]
    assert UserMailCategorySettings().load({"SOGO_U_MAIL_CATEGORIES": old})["SOGO_U_MAIL_CATEGORIES"][0]["label"] == ""
