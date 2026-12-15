"""Unit tests for ClientConfigDav."""

import pytest

from app.manager.clientconfig.model.ClientConfigDav import ClientConfigDav


@pytest.mark.parametrize(
    "origin, host, port, secure, url",
    [
        ("https://dav.example.org", "dav.example.org", 443, True, "https://dav.example.org/dav/u/"),
        ("https://dav.example.org/", "dav.example.org", 443, True, "https://dav.example.org/dav/u/"),
        ("https://dav.example.org:8443", "dav.example.org", 8443, True, "https://dav.example.org:8443/dav/u/"),
        ("http://h:8080", "h", 8080, False, "http://h:8080/dav/u/"),
        ("http://h", "h", 80, False, "http://h/dav/u/"),
    ],
)
def test_origin(origin, host, port, secure, url):
    dav = ClientConfigDav(origin=origin, principal_path="/dav/u/", username="u")
    assert (dav.host, dav.port, dav.is_secure, dav.url) == (host, port, secure, url)


def test_url_encodes_the_principal():
    dav = ClientConfigDav(origin="https://h", principal_path="/dav/a#b?c%d@example.org/", username="u")
    assert dav.url == "https://h/dav/a%23b%3Fc%25d@example.org/"
