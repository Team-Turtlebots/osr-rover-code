import csv
import io
import zipfile
from datetime import datetime

import pytest

piexif = pytest.importorskip('piexif')
cv2 = pytest.importorskip('cv2')
np = pytest.importorskip('numpy')

from osr_biodiversity import inat_export  # noqa: E402


def real_jpeg():
    ok, buf = cv2.imencode('.jpg', np.full((40, 60, 3), 120, np.uint8))
    assert ok
    return buf.tobytes()


def row(obs_id, reviewed='yes', lat='33.749', lon='-84.388', name='Acer rubrum'):
    return {'id': str(obs_id), 'time': '2026-12-05T10:30:00', 'photo': f'p{obs_id}.jpg',
            'source': 'rover', 'organ': 'leaf', 'status': 'identified',
            'scientific_name': name, 'common_name': 'Red maple', 'score': '0.820',
            'latitude': lat, 'longitude': lon, 'reviewed': reviewed, 'notes': ''}


def dms_to_float(dms, ref):
    value = sum(n / d / 60 ** i for i, (n, d) in enumerate(dms))
    return -value if ref in (b'S', b'W') else value


def test_add_exif_writes_date_and_location():
    out = inat_export.add_exif(real_jpeg(), datetime(2026, 12, 5, 10, 30), 33.749, -84.388)
    exif = piexif.load(out)
    assert exif['Exif'][piexif.ExifIFD.DateTimeOriginal] == b'2026:12:05 10:30:00'
    gps = exif['GPS']
    lat = dms_to_float(gps[piexif.GPSIFD.GPSLatitude], gps[piexif.GPSIFD.GPSLatitudeRef])
    lon = dms_to_float(gps[piexif.GPSIFD.GPSLongitude], gps[piexif.GPSIFD.GPSLongitudeRef])
    assert lat == pytest.approx(33.749, abs=1e-5)
    assert lon == pytest.approx(-84.388, abs=1e-5)
    assert cv2.imdecode(np.frombuffer(out, np.uint8), cv2.IMREAD_COLOR) is not None


def test_add_exif_without_location_has_no_gps():
    out = inat_export.add_exif(real_jpeg(), datetime(2026, 12, 5, 10, 30))
    assert not piexif.load(out)['GPS']


def test_zip_has_only_checked_observations():
    rows = [row(1), row(2, reviewed='no'), row(3, lat='', lon='', name='')]
    data, summary = inat_export.build_zip(rows, lambda path: real_jpeg())
    assert summary == {'photos': 2, 'without_location': 1, 'missing_photos': 0,
                       'already_on_inaturalist': 0}
    zf = zipfile.ZipFile(io.BytesIO(data))
    assert sorted(zf.namelist()) == ['HOW_TO_UPLOAD.txt', 'marpy_00001_Acer_rubrum.jpg',
                                     'marpy_00003.jpg', 'marpy_for_inaturalist.csv']
    table = list(csv.DictReader(io.StringIO(zf.read('marpy_for_inaturalist.csv').decode())))
    assert [r['marpy_id'] for r in table] == ['1', '3']
    assert table[0]['scientific_name'] == 'Acer rubrum'
    assert '1 photo(s) have no location' in zf.read('HOW_TO_UPLOAD.txt').decode()


def test_missing_photo_is_skipped_not_fatal():
    def read(path):
        raise OSError('gone')
    data, summary = inat_export.build_zip([row(1)], read)
    assert summary['missing_photos'] == 1 and summary['photos'] == 0


def test_bad_coordinates_count_as_no_location():
    _, summary = inat_export.build_zip([row(1, lat='200', lon='5')], lambda p: real_jpeg())
    assert summary['without_location'] == 1


def test_seconds_never_round_up_to_60():
    for value in (33.99999999, 84.9999999, 0.0000001, 45.5):
        (d, _), (m, _), (s, hundred) = inat_export._to_dms(value)
        assert 0 <= m < 60 and 0 <= s / hundred < 60
        assert d + m / 60 + s / hundred / 3600 == pytest.approx(abs(value), abs=1e-5)


def test_zip_skips_observations_already_on_inaturalist():
    uploaded = dict(row(2), inat_id='5001')
    data, summary = inat_export.build_zip([row(1), uploaded], lambda p: real_jpeg())
    assert summary['photos'] == 1 and summary['already_on_inaturalist'] == 1
    assert 'marpy_00002_Acer_rubrum.jpg' not in zipfile.ZipFile(io.BytesIO(data)).namelist()
