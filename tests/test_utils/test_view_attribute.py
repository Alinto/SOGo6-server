"""Unit tests for view_attribute - the interface a view of the REST API declares."""
import inspect

import pytest
from flask import Flask
from flask.views import MethodView

from app.api.v1.calendar import ApiCalendar
from app.api.v1.contact import ApiContact
from app.interface.calendar.InterfaceApiCalendarBase import InterfaceApiCalendarBase
from app.interface.calendar.InterfaceApiCalendarEvent import InterfaceApiCalendarEvent
from app.interface.contact.InterfaceApiContactBase import InterfaceApiContactBase
from app.utils.api.view_attribute import view_interface_class
from app.utils.exceptions import BugException


def _views(module):
    return [
        member for _, member in inspect.getmembers(module, inspect.isclass)
        if issubclass(member, MethodView) and member.__module__ == module.__name__
    ]


@pytest.mark.parametrize(
    "module, base", [(ApiCalendar, InterfaceApiCalendarBase), (ApiContact, InterfaceApiContactBase)]
)
def test_every_view_declares_an_interface_of_its_blueprint(module, base):
    views = _views(module)
    assert views
    assert [view.__name__ for view in views if not issubclass(getattr(view, "interface_class", object), base)] == []


class _EventView(MethodView):
    interface_class = InterfaceApiCalendarEvent

    def get(self):
        return ""


class _BareView(MethodView):
    def get(self):
        return ""


def _app():
    app = Flask(__name__)
    app.add_url_rule("/event", view_func=_EventView.as_view("event"))
    app.add_url_rule("/bare", view_func=_BareView.as_view("bare"))
    return app


def test_interface_of_the_view():
    with _app().test_request_context("/event"):
        assert view_interface_class(InterfaceApiCalendarBase) is InterfaceApiCalendarEvent


@pytest.mark.parametrize("path, base", [("/bare", InterfaceApiCalendarBase), ("/event", InterfaceApiContactBase)])
def test_view_without_an_interface_of_the_family_refused(path, base):
    with _app().test_request_context(path):
        with pytest.raises(BugException):
            view_interface_class(base)
