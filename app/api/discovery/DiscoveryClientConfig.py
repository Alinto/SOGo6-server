from __future__ import annotations

from flask import Blueprint, g, request
from flask.typing import ResponseReturnValue
from flask.views import MethodView

from app.config.settings.ProcessSetting import process_config
from app.interface.clientconfig.InterfaceClientConfig import InterfaceClientConfig
from app.utils.logger.logger import logger_api

# Addresses the protocols set, asked of the domain of the address: the Mozilla autoconfig of autoconfig.<domain> then
# of <domain>, the Autodiscover of autodiscover.<domain>, spelled in lowercase by Outlook and capitalized by other
# clients. Out of the API: no version, no JSON envelope, no authentication.
AUTOCONFIG_PATHS: tuple[str, ...] = ("/mail/config-v1.1.xml", "/.well-known/autoconfig/mail/config-v1.1.xml")
AUTODISCOVER_PATHS: tuple[str, ...] = ("/autodiscover/autodiscover.xml", "/Autodiscover/Autodiscover.xml")

# A Flask blueprint, not a Smorest one: these routes are not part of the documented API
blp = Blueprint("DiscoveryClientConfig", __name__)


@blp.before_request
def init_discovery() -> None:  # pylint: disable=missing-function-docstring
    g.inter = InterfaceClientConfig(process_setting=process_config)


class DiscoveryAutoconfig(MethodView):
    """Public Mozilla autoconfig of the domain of an address (clientConfig 1.1)."""

    def get(self) -> ResponseReturnValue:
        """Serve the autoconfig document of the domain of ``emailaddress``, or an empty 404."""
        logger_api.debug("GET %s (autoconfig)", request.path)
        interface: InterfaceClientConfig = g.inter
        return interface.get_autoconfig(request.args.get("emailaddress"))


class DiscoveryAutodiscover(MethodView):
    """Public Autodiscover POX of the domain of an address. The body is XML."""

    def post(self) -> ResponseReturnValue:
        """Serve the Autodiscover answer for the address of the request, or an empty 400 or 404."""
        logger_api.debug("POST %s (autodiscover)", request.path)
        interface: InterfaceClientConfig = g.inter
        return interface.get_autodiscover(request.get_data())


# One view per document, served at each of its addresses
for _view, _paths in (
    (DiscoveryAutoconfig.as_view("DiscoveryAutoconfig"), AUTOCONFIG_PATHS),
    (DiscoveryAutodiscover.as_view("DiscoveryAutodiscover"), AUTODISCOVER_PATHS),
):
    for _path in _paths:
        blp.add_url_rule(_path, view_func=_view)
