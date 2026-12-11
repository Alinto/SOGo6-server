"""
ClientSmtp timeout (SOGO_D_SMTP_TIMEOUT): used for the connection and for every answer.
"""
import smtplib
import socket
import time
from email.message import EmailMessage
from unittest import mock

import pytest

from app.manager.outgoing.ClientSmtp import ClientSmtp
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.exceptions import RequestException


def make_client(port: int = 587, encryption: str = cs.SOCKET_ENC_PLAIN, **kwargs) -> ClientSmtp:
    return ClientSmtp(server="127.0.0.1", port=port, encryption=encryption, auth_mech="None", **kwargs)


@pytest.fixture
def silent_server():
    """A TCP server that accepts connections (kernel backlog) but never says anything."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(5)
    yield server.getsockname()[1]
    server.close()


@pytest.mark.parametrize("encryption, smtp_class", [
    (cs.SOCKET_ENC_PLAIN, "SMTP"),
    (cs.SOCKET_ENC_EXPLICIT_TLS, "SMTP"),
    (cs.SOCKET_ENC_IMPLICIT_TLS, "SMTP_SSL"),
])
def test_timeout_is_given_to_smtplib(encryption, smtp_class):
    client = make_client(encryption=encryption, timeout=7)
    with mock.patch(f"app.manager.outgoing.ClientSmtp.smtplib.{smtp_class}") as mock_smtp:
        client.connect()
    assert mock_smtp.call_args.kwargs["timeout"] == 7


def test_default_timeout():
    assert make_client().timeout == 20


def test_silent_server_fails_after_the_timeout(silent_server):
    """The server never sends its greeting: connect fails after the timeout instead of waiting for ever."""
    client = make_client(port=silent_server, timeout=1)

    start = time.monotonic()
    with pytest.raises(RequestException) as exc_info:
        client.connect()

    assert time.monotonic() - start < 5
    assert exc_info.value.error in (err.ERROR_SMTP_SERVER_DISCONNECTED, err.ERROR_SMTP_CONNECTION_FAILED)


def test_read_timeout_while_sending_is_a_request_exception():
    """smtplib turns a read timeout into SMTPServerDisconnected: send_mail raises a RequestException."""
    client = make_client()
    client.connection = mock.MagicMock()
    client.connected = True
    client.authenticated = True
    client.connection.send_message.side_effect = smtplib.SMTPServerDisconnected(
        "Connection unexpectedly closed: timed out")
    message = EmailMessage()
    message["From"] = "a@example.com"
    message["To"] = "b@example.com"

    with pytest.raises(RequestException):
        client.send_mail(message)
