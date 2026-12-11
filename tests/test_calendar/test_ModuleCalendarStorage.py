"""Unit tests for the file storage of ModuleCalendar: the files of the events in their own source."""

from unittest.mock import MagicMock, patch

from app.module.calendar.ModuleCalendar import ModuleCalendar


def test_storage_in_its_own_source(tmp_path):
    process_settings = MagicMock(SOGO_P_STORAGE_TYPE="filesystem", SOGO_P_STORAGE_PATH=str(tmp_path))
    with patch("app.module.calendar.ModuleCalendar.get_sogo6_database", return_value=MagicMock()):
        module = ModuleCalendar(process_settings)
    stored = module._files.store(b"pdf", filename="a.pdf", mime_type="application/pdf")
    assert module._files.read(stored) == b"pdf"
    assert (tmp_path / "calendar").is_dir()
