"""Unit tests for DavApp - Flask test client, dispatcher mocked."""

from http import HTTPStatus
from unittest.mock import MagicMock

from app.dav.DavApp import DavApp
from app.dav.model.DavResponse import DavResponse


def _client(response=None, error=None):
    dispatcher = MagicMock()
    dispatcher.dispatch.return_value = response or DavResponse(status=HTTPStatus.OK)
    if error is not None:
        dispatcher.dispatch.side_effect = error
    return DavApp(dispatcher).create_flask_app().test_client(), dispatcher


# ========== Routing ==========


def test_request_converted_for_dispatcher():
    client, dispatcher = _client()
    client.open("/dav/alice%40example.org/Calendar/", method="OPTIONS", data=b"<body/>", headers={"Depth": "1"})
    request = dispatcher.dispatch.call_args.args[0]
    assert request.method == "OPTIONS"
    assert request.path == "alice@example.org/Calendar/"
    assert request.headers["depth"] == "1"
    assert request.body == b"<body/>"
    assert not request.secure


def test_content_type_parsed():
    client, dispatcher = _client()
    for headers, media_type, charset in (
        ({"Content-Type": 'Text/Calendar; Charset="UTF-8"'}, "text/calendar", "UTF-8"),
        ({"Content-Type": "text/calendar;;x"}, "text/calendar", None),
        ({}, "", None),
    ):
        client.open("/dav/alice@example.org/Calendar/personal/e.ics", method="PUT", data=b"x", headers=headers)
        request = dispatcher.dispatch.call_args.args[0]
        assert (request.media_type, request.charset) == (media_type, charset)


def test_request_root():
    client, dispatcher = _client()
    for url, root, path in (
        ("/dav/alice@example.org/", "/dav/", "alice@example.org/"),
        ("/SOGo/dav/alice@example.org/Calendar/personal/", "/SOGo/dav/", "alice@example.org/Calendar/personal/"),
        ("/SOGo/dav/", "/SOGo/dav/", ""),
        ("/SOGo/dav", "/SOGo/dav/", ""),
    ):
        client.open(url, method="PROPFIND")
        request = dispatcher.dispatch.call_args.args[0]
        assert (request.root, request.path) == (root, path)


def test_head_without_body():
    client, _ = _client(DavResponse(status=HTTPStatus.OK, headers={"ETag": '"v1"'}, body=b"BEGIN:VCALENDAR"))
    response = client.open("/dav/alice@example.org/Calendar/personal/k.ics", method="HEAD")
    assert response.status_code == HTTPStatus.OK
    assert response.headers["ETag"] == '"v1"'
    assert response.data == b""


def test_https_request_secure():
    client, dispatcher = _client()
    client.open("/dav/", method="OPTIONS", base_url="https://localhost")
    assert dispatcher.dispatch.call_args.args[0].secure


def test_root_without_trailing_slash_not_redirected():
    client, dispatcher = _client()
    response = client.open("/dav", method="OPTIONS")
    assert response.status_code == HTTPStatus.OK
    assert dispatcher.dispatch.call_args.args[0].path == ""


def test_well_known_redirects_to_root():
    client, dispatcher = _client()
    for path in ("/.well-known/caldav", "/.well-known/carddav"):
        response = client.open(path, method="OPTIONS")
        assert response.status_code == HTTPStatus.MOVED_PERMANENTLY
        assert response.headers["Location"] == "/dav/"
        assert response.headers["Cache-Control"] == "no-cache"
        assert "Content-Type" not in response.headers
    dispatcher.dispatch.assert_not_called()


def test_response_converted_without_default_content_type():
    client, _ = _client(DavResponse(status=HTTPStatus.NO_CONTENT, headers={"ETag": '"1"'}))
    response = client.open("/dav/alice@example.org/", method="OPTIONS")
    assert response.status_code == HTTPStatus.NO_CONTENT
    assert response.headers["ETag"] == '"1"'
    assert "Content-Type" not in response.headers


# ========== Errors ==========


def test_known_method_routed_to_dispatcher():
    client, dispatcher = _client()
    for method in ("PUT", "DELETE", "REPORT"):
        client.open("/SOGo/dav/alice@example.org/Calendar/", method=method)
        assert dispatcher.dispatch.call_args.args[0].method == method


def test_unknown_method_not_implemented():
    client, dispatcher = _client()
    response = client.open("/dav/", method="BREW")
    assert response.status_code == HTTPStatus.NOT_IMPLEMENTED
    assert "Allow" not in response.headers
    assert response.data == b""
    dispatcher.dispatch.assert_not_called()


def test_unknown_path_empty_not_found():
    client, _ = _client()
    response = client.get("/")
    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.data == b""


def test_unexpected_exception_empty_server_error():
    client, _ = _client(error=RuntimeError("boom"))
    response = client.open("/dav/", method="OPTIONS")
    assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
    assert response.data == b""


def test_query_and_origin_converted():
    client, dispatcher = _client()
    client.open(
        "/dav/alice@example.org/Calendar/personal/a.ics?action=attachment-update&managed-id=k1&rid=M&rid=x",
        method="POST",
        base_url="https://dav.example.org:8443",
    )
    request = dispatcher.dispatch.call_args.args[0]
    assert request.query == {"action": ["attachment-update"], "managed-id": ["k1"], "rid": ["M", "x"]}
    assert request.origin == "https://dav.example.org:8443"
