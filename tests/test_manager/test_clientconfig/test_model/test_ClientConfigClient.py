"""Unit tests for ClientConfigClient."""

import pytest

from app.manager.clientconfig.model.enums.ClientConfigClient import ClientConfigClient


@pytest.mark.parametrize(
    "client, is_file",
    [(ClientConfigClient.IOS, True), (ClientConfigClient.MACOS, True), (ClientConfigClient.DAVX5, False)],
)
def test_is_file(client, is_file):
    assert client.is_file is is_file
