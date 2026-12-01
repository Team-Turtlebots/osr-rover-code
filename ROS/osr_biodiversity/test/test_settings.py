import pytest

from osr_biodiversity.settings import Settings


def test_rotation_starts_at_zero(tmp_path):
    assert Settings(tmp_path).rotation == 0


def test_rotation_is_remembered_after_a_restart(tmp_path):
    Settings(tmp_path).set_rotation(270)
    assert Settings(tmp_path).rotation == 270


def test_rotation_wraps_around_and_rejects_odd_angles(tmp_path):
    settings = Settings(tmp_path)
    assert settings.set_rotation(360) == 0
    with pytest.raises(ValueError):
        settings.set_rotation(45)


def test_broken_settings_file_is_ignored(tmp_path):
    (tmp_path / 'settings.json').write_text('not json')
    assert Settings(tmp_path).rotation == 0
