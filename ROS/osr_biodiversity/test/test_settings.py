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


def test_site_starts_unset_and_is_remembered(tmp_path):
    assert Settings(tmp_path).site is None
    Settings(tmp_path).set_site('33.7490123', '-84.388')
    assert Settings(tmp_path).site == {'latitude': 33.74901, 'longitude': -84.388}


def test_site_rejects_impossible_numbers(tmp_path):
    s = Settings(tmp_path)
    for lat, lon in [('91', '0'), ('0', '-181'), ('abc', '1'), ('0', '0')]:
        with pytest.raises(ValueError):
            s.set_site(lat, lon)


def test_site_can_be_cleared(tmp_path):
    s = Settings(tmp_path)
    s.set_site(33.7, -84.3)
    s.clear_site()
    assert Settings(tmp_path).site is None


def test_parse_site_text_accepts_map_formats():
    from osr_biodiversity.settings import parse_site_text
    assert parse_site_text('33.7490, -84.3880') == ('33.7490', '-84.3880')
    assert parse_site_text(' 33.7490 -84.3880 ') == ('33.7490', '-84.3880')
    with pytest.raises(ValueError):
        parse_site_text('Atlanta')


def test_auto_photo_is_off_at_first_and_remembered(tmp_path):
    assert Settings(tmp_path).auto_photo_s == 0
    Settings(tmp_path).set_auto_photo('30')
    assert Settings(tmp_path).auto_photo_s == 30
    for bad in ['1', '-5', '99999', 'abc', None]:
        with pytest.raises(ValueError):
            Settings(tmp_path).set_auto_photo(bad)
