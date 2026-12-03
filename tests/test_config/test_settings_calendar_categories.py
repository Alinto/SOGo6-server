"""
Default calendar categories (SOGO_U_CALENDAR_CATEGORIES): SOGo 5 built-ins, is_default, lowercase hex colors.
"""
import re

from app.config.settings.UserSettings import DEFAULT_CALENDAR_CATEGORIES, UserCalendarCategorySettings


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
