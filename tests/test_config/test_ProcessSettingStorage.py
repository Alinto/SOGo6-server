"""Unit tests for the storage settings of ProcessSetting: the backend of the files and its folder."""

from app.config.settings.ProcessSetting import ProcessSetting


def test_storage_in_a_folder():
    settings = ProcessSetting(SOGO_P_STORAGE_TYPE="filesystem", SOGO_P_STORAGE_PATH="/srv/sogo/files")
    assert (settings.SOGO_P_STORAGE_TYPE, settings.SOGO_P_STORAGE_PATH) == ("filesystem", "/srv/sogo/files")
