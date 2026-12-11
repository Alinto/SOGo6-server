"""Unit tests for the file storage of ModuleContact: the photos of a contact are images only."""

from unittest.mock import MagicMock, patch

import pytest

from app.module.contact.ModuleContact import ModuleContact
from app.utils import errors as err
from app.utils.exceptions import RequestException


def test_storage_accepts_images_only(tmp_path):
    process_settings = MagicMock(SOGO_P_STORAGE_TYPE="filesystem", SOGO_P_STORAGE_PATH=str(tmp_path))
    with patch("app.module.contact.ModuleContact.get_sogo6_database", return_value=MagicMock()):
        module = ModuleContact(process_settings)
    module._file.save(b"\x89PNG\r\n\x1a\n", "image/png")
    with pytest.raises(RequestException) as exc:
        module._file.save(b"<svg/>", "image/svg+xml")
    assert exc.value.error == err.ERROR_FILE_TYPE_NOT_ALLOWED
