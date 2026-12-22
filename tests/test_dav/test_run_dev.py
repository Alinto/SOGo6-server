from unittest.mock import patch

from click.testing import CliRunner
from flask import Flask, request

from app.dav import run_dev


def test_dev_server_reads_the_scheme_of_the_relay():
    """A local relay terminates TLS and sends X-Forwarded-Proto, as the reverse proxy does in front of gunicorn: the
    URLs the server writes, as the ATTACH of a file, keep its https scheme."""
    app = Flask(__name__)
    app.add_url_rule("/origin", view_func=lambda: request.host_url)
    with patch.object(run_dev, "init_once"), patch.object(run_dev, "build_app", return_value=app), patch.object(
        Flask, "run"
    ):
        result = CliRunner().invoke(run_dev.main, [])
    assert result.exit_code == 0
    response = app.test_client().get("/origin", headers={"X-Forwarded-Proto": "https", "Host": "127.0.0.1:8443"})
    assert response.get_data(as_text=True) == "https://127.0.0.1:8443/"
