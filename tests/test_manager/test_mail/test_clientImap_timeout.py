"""
ClientImap timeout (SOGO_D_IMAP_TIMEOUT): used for the connection and for every answer.
"""
import imaplib
import socket
import time
from unittest import mock

import pytest

from app.manager.mail.ClientImap import ClientImap
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.exceptions import RequestException

FOLDERS_MAP = {cs.MAIL_FOLDER_INBOX: "INBOX"}


def make_client(port: int = 143, encryption: str = cs.SOCKET_ENC_PLAIN, **kwargs) -> ClientImap:
    return ClientImap(server="127.0.0.1", port=port, encryption=encryption, auth_mech="login",
                      folders_map=FOLDERS_MAP, **kwargs)


@pytest.fixture
def silent_server():
    """A TCP server that accepts connections (kernel backlog) but never says anything."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(5)
    yield server.getsockname()[1]
    server.close()


@pytest.mark.parametrize("encryption, imap_class", [
    (cs.SOCKET_ENC_PLAIN, "IMAP4"),
    (cs.SOCKET_ENC_EXPLICIT_TLS, "IMAP4"),
    (cs.SOCKET_ENC_IMPLICIT_TLS, "IMAP4_SSL"),
])
def test_timeout_is_given_to_imaplib(encryption, imap_class):
    client = make_client(encryption=encryption, timeout=7)
    with mock.patch(f"app.manager.mail.ClientImap.imaplib.{imap_class}") as mock_imap:
        client.connect()
    assert mock_imap.call_args.kwargs["timeout"] == 7


def test_default_timeout():
    assert make_client().timeout == 10


def test_silent_server_fails_after_the_timeout(silent_server):
    """The server never sends its greeting: connect fails after the timeout instead of waiting for ever."""
    client = make_client(port=silent_server, timeout=1)

    start = time.monotonic()
    with pytest.raises(RequestException) as exc_info:
        client.connect()

    assert time.monotonic() - start < 5
    assert exc_info.value.error is err.ERROR_IMAP_CONNECTION_FAILED


def test_read_timeout_during_a_command_closes_the_connection():
    """imaplib lets read errors through: they become ERROR_IMAP_UNAIVALABLE and the socket is closed."""
    client = make_client()
    client.connection = mock.MagicMock()
    client.connected = True
    client.authenticated = True
    command = mock.MagicMock(side_effect=TimeoutError("timed out"))

    with pytest.raises(RequestException) as exc_info:
        client._exec_imap4_method(command)  # pylint: disable=protected-access

    assert exc_info.value.error is err.ERROR_IMAP_UNAIVALABLE
    client.connection.shutdown.assert_called_once()
    assert client.broken is True
    assert client.connected is False
    assert client.authenticated is False


def test_logout_after_a_broken_connection_does_not_talk_to_the_server():
    client = make_client()
    client.connection = mock.MagicMock()
    client.connected = True
    with pytest.raises(RequestException):
        client._exec_imap4_method(mock.MagicMock(side_effect=TimeoutError("timed out")))  # pylint: disable=protected-access

    client.logout()

    client.connection.logout.assert_not_called()


def test_send_error_after_close_is_still_imap_unavailable():
    """After the socket is closed, imaplib raises abort on send: still ERROR_IMAP_UNAIVALABLE, no wait."""
    client = make_client()
    client.connection = mock.MagicMock()
    command = mock.MagicMock(side_effect=imaplib.IMAP4.abort("socket error: [Errno 9] Bad file descriptor"))

    with pytest.raises(RequestException) as exc_info:
        client._exec_imap4_method(command)  # pylint: disable=protected-access

    assert exc_info.value.error is err.ERROR_IMAP_UNAIVALABLE
