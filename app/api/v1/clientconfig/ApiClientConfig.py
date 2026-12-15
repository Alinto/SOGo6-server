from __future__ import annotations

from flask import g
from flask.typing import ResponseReturnValue
from flask.views import MethodView
from flask_smorest import Blueprint

from app.interface.clientconfig.InterfaceApiClientConfig import InterfaceApiClientConfig
from app.utils.logger.logger import logger_api

from .schemas.clientconfig import ClientConfigDownloadResponseSchema, ClientConfigListResponseSchema

blp = Blueprint("ClientConfig", __name__, url_prefix="/client-configs")


@blp.before_request
def init_clientconfig() -> None:  # pylint: disable=missing-function-docstring
    g.inter = InterfaceApiClientConfig(
        process_setting=g.process_settings,
        user_domain_settings=g.user_domain_settings,
        user=g.user,
    )


@blp.route("")
class ApiClientConfigList(MethodView):
    """API to list the clients the user can configure."""

    @blp.response(200, ClientConfigListResponseSchema)
    def get(self) -> ResponseReturnValue:
        """List the clients the user can configure, the link of DAVx5 and the parameters to type in the other ones."""
        logger_api.debug("GET /client-configs user=%s", g.user.uid)
        interface: InterfaceApiClientConfig = g.inter
        return interface.get_client_configs()


@blp.route("/<string:client>/download")
class ApiClientConfigDownload(MethodView):
    """API to ask the download of the configuration profile of a client."""

    @blp.response(200, ClientConfigDownloadResponseSchema)
    def post(self, client: str) -> ResponseReturnValue:
        """Build the configuration profile of a client ("ios", "macos") and return the link that downloads it, used
        once within a few minutes, which a browser opens without credentials."""
        logger_api.debug("POST /client-configs/%s/download user=%s", client, g.user.uid)
        interface: InterfaceApiClientConfig = g.inter
        return interface.create_download(client)


@blp.route("/downloads/<string:token>")
class ApiClientConfigDownloadFile(MethodView):
    """Public download of a configuration profile, once: the token in the URL is the capability. ``public_access``
    lets the auth middleware serve this route without a bearer token."""

    public_access: bool = True

    def get(self, token: str) -> ResponseReturnValue:
        """Serve the configuration profile of the token as an attachment, or 404."""
        # The token is a secret; never log it in full
        logger_api.debug("GET /client-configs/downloads/%s... (public download)", token[:8])
        interface: InterfaceApiClientConfig = g.inter
        return interface.take_download(token)
