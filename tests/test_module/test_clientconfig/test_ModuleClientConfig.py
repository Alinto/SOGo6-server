"""Unit tests for ModuleClientConfig, the downloads of the configuration profiles."""

import pytest

from app.auth.User import User
from app.module.clientconfig.ClientConfigConst import CLIENT_CONFIG_DOWNLOAD_SECONDS
from app.module.clientconfig.ModuleClientConfig import ModuleClientConfig
from app.module.clientconfig.model.ClientConfigDownload import ClientConfigDownload
from app.utils import errors as err
from app.utils.exceptions import RequestException

DOWNLOAD = ClientConfigDownload(
    content="<plist/>", media_type="application/x-apple-aspen-config", filename="example.org.mobileconfig", user_uid="u"
)


class FakeCache:
    """Fake ClientRedis keeping the values and their time to live."""

    def __init__(self):
        self.values = {}
        self.ttls = {}

    def set(self, key, value, ttl, nx=False):
        self.values[key] = value
        self.ttls[key] = ttl
        return True

    def pop(self, key, expected_type):
        return self.values.pop(key, None)


def test_download_taken_once():
    cache = FakeCache()
    module = ModuleClientConfig(cache=cache)
    token = module.create_download(User("u"), DOWNLOAD)
    assert list(cache.ttls.values()) == [CLIENT_CONFIG_DOWNLOAD_SECONDS]
    assert all(token not in key for key in cache.values)
    assert module.take_download(token) == DOWNLOAD
    with pytest.raises(RequestException) as exc_info:
        module.take_download(token)
    assert exc_info.value.error == err.ERROR_CLIENT_CONFIG_DOWNLOAD_NOT_FOUND


def test_tokens_differ():
    module = ModuleClientConfig(cache=FakeCache())
    assert module.create_download(User("u"), DOWNLOAD) != module.create_download(User("u"), DOWNLOAD)


@pytest.mark.parametrize("token", ["unknown", "x" * 10000, ""])
def test_unknown_token(token):
    with pytest.raises(RequestException) as exc_info:
        ModuleClientConfig(cache=FakeCache()).take_download(token)
    assert exc_info.value.error == err.ERROR_CLIENT_CONFIG_DOWNLOAD_NOT_FOUND
