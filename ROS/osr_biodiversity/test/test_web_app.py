import io
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))   # lets tests share the fake iNaturalist
from datetime import datetime

import pytest

pytest.importorskip('flask')

from osr_biodiversity.observations import ObservationStore  # noqa: E402
from osr_biodiversity.plantnet import PlantNetError  # noqa: E402
from osr_biodiversity.settings import Settings  # noqa: E402
from osr_biodiversity.web_app import create_app  # noqa: E402

MATCH = [{'scientific_name': 'Acer rubrum', 'common_name': 'Red maple',
          'family': 'Sapindaceae', 'score': 0.82}]


class FakeCamera:
    def __init__(self, jpeg=b'\xff\xd8camera\xff\xd9'):
        self.jpeg = jpeg

    def __call__(self, max_width=None, quality=None):
        return self.jpeg


def make_client(tmp_path, camera=None, identifier=None):
    store = ObservationStore(tmp_path, clock=lambda: datetime(2026, 12, 5, 10, 0, 0))
    app = create_app(camera or FakeCamera(), store, identifier=identifier,
                     get_status=lambda: {'camera_ok': True}, settings=Settings(tmp_path),
                     normalize_upload=lambda data: data)
    return app.test_client(), store


def test_page_loads(tmp_path):
    client, _ = make_client(tmp_path)
    r = client.get('/')
    assert r.status_code == 200
    assert b'Marpy Field Station' in r.data


def test_identify_from_camera_records_match(tmp_path):
    seen = []
    client, store = make_client(tmp_path, identifier=lambda jpeg, organ: seen.append(organ) or MATCH)
    r = client.post('/api/identify', data={'organ': 'leaf'})
    body = r.get_json()
    assert r.status_code == 200
    assert body['results'][0]['scientific_name'] == 'Acer rubrum'
    assert body['observation']['status'] == 'identified'
    assert seen == ['leaf']
    assert store.read_photo(body['observation']['photo']) == b'\xff\xd8camera\xff\xd9'


def test_identify_without_camera_frame_is_503(tmp_path):
    client, _ = make_client(tmp_path, camera=FakeCamera(jpeg=None))
    assert client.post('/api/identify').status_code == 503


def test_without_api_key_photo_stays_pending(tmp_path):
    client, store = make_client(tmp_path, identifier=None)
    body = client.post('/api/identify').get_json()
    assert body['observation']['status'] == 'pending'
    assert len(store.pending()) == 1


def test_plantnet_error_keeps_photo_pending_with_note(tmp_path):
    def offline(jpeg, organ):
        raise PlantNetError('no internet')
    client, store = make_client(tmp_path, identifier=offline)
    body = client.post('/api/identify').get_json()
    assert body['observation']['status'] == 'pending'
    assert body['observation']['notes'] == 'no internet'


def test_upload_from_phone(tmp_path):
    client, _ = make_client(tmp_path, identifier=lambda jpeg, organ: MATCH)
    r = client.post('/api/upload', data={'organ': 'flower',
                                         'photo': (io.BytesIO(b'phonejpeg'), 'IMG_1.jpg')},
                    content_type='multipart/form-data')
    body = r.get_json()
    assert body['observation']['source'] == 'phone'
    assert body['observation']['organ'] == 'flower'


def test_upload_without_file_is_400(tmp_path):
    client, _ = make_client(tmp_path)
    assert client.post('/api/upload', data={}).status_code == 400


def test_retry_identifies_pending_photos(tmp_path):
    client, store = make_client(tmp_path, identifier=None)
    client.post('/api/identify')
    client.post('/api/identify')
    # now "the key works": build a new app on the same store
    app = create_app(FakeCamera(), store, identifier=lambda jpeg, organ: MATCH,
                     normalize_upload=lambda data: data)
    body = app.test_client().post('/api/retry').get_json()
    assert body['identified'] == 2
    assert body['still_pending'] == 0


def test_observations_photo_and_csv_routes(tmp_path):
    client, _ = make_client(tmp_path, identifier=lambda jpeg, organ: MATCH)
    photo = client.post('/api/identify').get_json()['observation']['photo']
    listing = client.get('/api/observations').get_json()['observations']
    assert listing[0]['scientific_name'] == 'Acer rubrum'
    assert client.get('/photos/' + photo).status_code == 200
    assert client.get('/photos/../observations.csv').status_code == 404
    assert b'Acer rubrum' in client.get('/observations.csv').data


def test_status(tmp_path):
    client, _ = make_client(tmp_path, identifier=None)
    s = client.get('/api/status').get_json()
    assert s == {'plantnet_ready': False, 'animals_ready': False, 'pending': 0, 'rotation': 0, 'camera_ok': True,
                 'site': None, 'checked': 0, 'zip_ready': 0}


def test_delete_observation(tmp_path):
    client, store = make_client(tmp_path)
    obs_id = client.post('/api/identify').get_json()['observation']['id']
    r = client.post('/api/delete', data={'id': obs_id})
    assert r.status_code == 200
    assert store.recent() == []
    assert client.post('/api/delete', data={'id': obs_id}).status_code == 404


def test_rotate_button_turns_90_each_time_and_wraps(tmp_path):
    client, _ = make_client(tmp_path)
    assert client.get('/api/status').get_json()['rotation'] == 0
    angles = [client.post('/api/rotate').get_json()['rotation'] for _ in range(4)]
    assert angles == [90, 180, 270, 0]
    assert client.post('/api/rotate', data={'rotation': '180'}).get_json()['rotation'] == 180
    assert client.post('/api/rotate', data={'rotation': '45'}).status_code == 400


def test_field_site_is_added_to_new_photos(tmp_path):
    client, _ = make_client(tmp_path)
    r = client.post('/api/site', data={'text': '33.7490, -84.3880'})
    assert r.status_code == 200
    assert client.get('/api/status').get_json()['site'] == {'latitude': 33.749, 'longitude': -84.388}
    obs = client.post('/api/identify').get_json()['observation']
    assert (obs['latitude'], obs['longitude']) == ('33.749', '-84.388')


def test_bad_field_site_is_400(tmp_path):
    client, _ = make_client(tmp_path)
    assert client.post('/api/site', data={'text': 'Atlanta'}).status_code == 400


def test_review_then_inaturalist_zip(tmp_path):
    pytest.importorskip('piexif')
    cv2 = pytest.importorskip('cv2')
    np = pytest.importorskip('numpy')
    import zipfile
    jpeg = cv2.imencode('.jpg', np.zeros((20, 20, 3), np.uint8))[1].tobytes()
    client, _ = make_client(tmp_path, camera=FakeCamera(jpeg), identifier=lambda j, o: MATCH)
    obs_id = client.post('/api/identify').get_json()['observation']['id']

    assert client.get('/inaturalist.zip').status_code == 404       # nothing checked yet
    r = client.post('/api/review', data={'id': obs_id, 'reviewed': 'yes'})
    assert r.get_json()['observation']['reviewed'] == 'yes'
    assert client.get('/api/status').get_json()['checked'] == 1

    r = client.get('/inaturalist.zip')
    assert r.status_code == 200
    assert r.headers['X-Marpy-Photos'] == '1'
    names = zipfile.ZipFile(io.BytesIO(r.data)).namelist()
    assert 'marpy_00001_Acer_rubrum.jpg' in names


def test_review_unknown_observation_is_404(tmp_path):
    client, _ = make_client(tmp_path)
    assert client.post('/api/review', data={'id': '99'}).status_code == 404


def make_inat_client(tmp_path):
    from osr_biodiversity import inaturalist as inat
    from test_inaturalist import FakeINat
    store = ObservationStore(tmp_path / 'data', clock=lambda: datetime(2026, 12, 5, 10, 0, 0))
    fake = FakeINat()
    make = lambda t: inat.Client(t, session=fake, pause=0)   # noqa: E731
    uploader = inat.Uploader(store, inat.SignIn(tmp_path / 'token'), make_client=make)
    app = create_app(FakeCamera(), store, identifier=lambda j, o: MATCH,
                     get_status=lambda: {'camera_ok': True}, settings=Settings(tmp_path / 'data'),
                     normalize_upload=lambda d: d, uploader=uploader, make_client=make)
    return app.test_client(), store, fake


def test_inat_sign_in_then_checked_observation_uploads(tmp_path):
    client, store, fake = make_inat_client(tmp_path)
    client.post('/api/site', data={'text': '33.749, -84.388'})
    obs_id = client.post('/api/identify').get_json()['observation']['id']
    client.post('/api/planted', data={'id': obs_id, 'cultivated': 'yes'})
    client.post('/api/review', data={'id': obs_id, 'reviewed': 'yes'})
    assert client.get('/api/status').get_json()['inat']['waiting'] == 1

    assert client.post('/api/inat/signin', data={'token': 'wrong-token-but-long-enough'}).status_code == 400
    r = client.post('/api/inat/signin', data={'token': fake.token})
    assert 'turtlebots_team' in r.get_json()['message']
    assert client.post('/api/inat/upload').get_json()['uploaded'] == 1

    row = client.get('/api/observations').get_json()['observations'][0]
    assert row['inat_url'] == 'https://www.inaturalist.org/observations/5001'
    assert row['cultivated'] == 'yes'
    assert client.get('/api/status').get_json()['inat']['waiting'] == 0
    assert client.get('/api/status').get_json()['zip_ready'] == 0      # no duplicate via zip
    assert client.get('/inaturalist.zip').status_code == 404


FOX = [{'scientific_name': 'Vulpes vulpes', 'common_name': 'red fox', 'family': 'Canidae', 'score': 0.9}]


def make_animal_client(tmp_path, animal_identifier):
    store = ObservationStore(tmp_path)
    app = create_app(FakeCamera(), store, identifier=lambda j, o: MATCH,
                     animal_identifier=animal_identifier, normalize_upload=lambda d: d)
    return app.test_client(), store


def test_animal_and_plant_go_to_the_right_service(tmp_path):
    client, _ = make_animal_client(tmp_path, lambda jpeg: FOX)
    animal = client.post('/api/identify', data={'kind': 'animal', 'organ': 'leaf'}).get_json()
    assert animal['observation']['scientific_name'] == 'Vulpes vulpes'
    assert (animal['observation']['kind'], animal['observation']['organ']) == ('animal', '')
    plant = client.post('/api/identify').get_json()['observation']
    assert (plant['scientific_name'], plant['kind']) == ('Acer rubrum', 'plant')
    r = client.post('/api/planted', data={'id': animal['observation']['id'], 'cultivated': 'yes'})
    assert 'captive' in r.get_json()['message']


def test_animal_error_waits_and_retry_still_uses_animal_service(tmp_path):
    from osr_biodiversity.animaldetect import AnimalDetectError
    offline = [True]

    def identify_animal(jpeg):
        if offline[0]:
            raise AnimalDetectError('no internet')
        return FOX
    client, store = make_animal_client(tmp_path, identify_animal)
    client.post('/api/upload', data={'kind': 'animal', 'photo': (io.BytesIO(b'x'), 'a.jpg')})
    assert store.pending()[0]['notes'] == 'no internet'
    offline[0] = False
    assert client.post('/api/retry').get_json()['still_pending'] == 0
    assert store.get(1)['scientific_name'] == 'Vulpes vulpes'


def test_animal_without_key_stays_pending(tmp_path):
    client, store = make_animal_client(tmp_path, None)
    assert 'Animal Detect' in client.post('/api/identify', data={'kind': 'animal'}).get_json()['message']
    assert len(store.pending()) == 1
