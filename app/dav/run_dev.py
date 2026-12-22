"""DAV server development entry point: ``poetry run dav``.

Production serves the same application through gunicorn, see ``run_server.py``.
"""

from __future__ import annotations
from typing import TYPE_CHECKING

import os

import click
from werkzeug.middleware.proxy_fix import ProxyFix

from app.config.init_config import init_once
from app.dav.build_app import build_app
from app.utils.logger.logger import logger_dav

if TYPE_CHECKING:
    from flask import Flask


@click.command()
@click.option("--host", default="0.0.0.0")
@click.option("--port", default=5001)
@click.option("--debug/--no-debug", default=True)
def main(host: str, port: int, debug: bool) -> None:
    """Start the DAV server on the Werkzeug development server."""
    # The reloader runs this module again in a child process: check the database only once.
    if os.environ.get("WERKZEUG_RUN_MAIN") != "true":
        init_once()
    app: Flask = build_app(require_secure=False)
    # The local relays terminate TLS and send X-Forwarded-Proto, as the reverse proxy does for gunicorn
    # (forwarded_allow_ips): the URLs the server writes, as the ATTACH of a file, keep their https scheme
    app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1)  # type: ignore [method-assign]
    logger_dav.warning("SOGo DAV server accepts Basic authentication without TLS, for development only")
    if debug:
        logger_dav.warning("SOGo DAV server is in debug mode")
    app.run(host=host, port=port, debug=debug)
