"""
Attributes the MethodView of the current request declares on its class.
"""
from __future__ import annotations

from typing import Any, TypeVar

from flask import current_app, request

from app.utils.exceptions import BugException

_Interface = TypeVar("_Interface")


def view_class_attribute(name: str) -> Any:
    """Return an attribute the MethodView of the current request declares on its class, None when it declares none
    or when the request reached no view: a route declares what it needs the way it declares accepted_content_types,
    read by introspection."""
    view: Any = current_app.view_functions.get(request.endpoint or "")
    return getattr(getattr(view, "view_class", None), name, None)


def view_interface_class(base: type[_Interface]) -> type[_Interface]:
    """Return the interface the MethodView of the current request declares as interface_class, the one of its
    sub-domain among the subclasses of base.

    :raises BugException: when the view declares none, or one that is not a subclass of base
    """
    interface_class: Any = view_class_attribute("interface_class")
    if not (isinstance(interface_class, type) and issubclass(interface_class, base)):
        raise BugException(f"The view of {request.endpoint} declares no interface_class of {base.__name__}")
    return interface_class
