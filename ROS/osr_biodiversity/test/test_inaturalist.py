import json
import os
from datetime import datetime


from osr_biodiversity import inaturalist as inat
from osr_biodiversity.observations import ObservationStore


class FakeResponse:
    def __init__(self, status, data):
        self.status_code = status
        self._data = data
        self.text = json.dumps(data)

    def json(self):
        return self._data


class FakeINat:
    """Pretends to be api.inaturalist.org and records every call."""

    def __init__(self, token='good-token-0123456789abcdef'):
        self.token = token
        self.calls = []
        self.next_obs_id = 5000
        self.fail_photo = False
        self.refuse_observation = False

    def request(self, method, url, headers=None, timeout=None, **kw):
        path = url.replace(inat.API, '')
        self.calls.append((method, path, kw))
        if headers.get('Authorization') != self.token:
            return FakeResponse(401, {'error': 'unauthorized'})
        if path == '/users/me':
            return FakeResponse(200, {'results': [{'login': 'turtlebots_team'}]})
        if path == '/taxa/autocomplete':
            return FakeResponse(200, {'results': [{'id': 1, 'name': 'Acer'},
                                                  {'id': 47727, 'name': 'Acer rubrum'}]})
        if path == '/observations':
            if self.refuse_observation:
                return FakeResponse(422, {'error': 'bad'})
            self.next_obs_id += 1
            return FakeResponse(200, {'id': self.next_obs_id})
        if path == '/observation_photos':
            if self.fail_photo:
                return FakeResponse(503, {'error': 'busy'})
            return FakeResponse(200, {'id': 1})
        return FakeResponse(404, {})


def setup(tmp_path, signed_in=True):
    store = ObservationStore(tmp_path / 'data', clock=lambda: datetime(2026, 12, 5, 10, 30))
    sign_in = inat.SignIn(tmp_path / 'token')
    fake = FakeINat()
    if signed_in:
        sign_in.save(fake.token, 'turtlebots_team')
    uploader = inat.Uploader(store, sign_in,
                             make_client=lambda t: inat.Client(t, session=fake, pause=0))
    return store, sign_in, fake, uploader


def add_checked(store, name='Acer rubrum', lat='33.749', lon='-84.388', **extra):
    row = store.add_photo(b'jpeg', 'rover', 'leaf', latitude=lat, longitude=lon)
    store.apply_results(row['id'], [{'scientific_name': name, 'common_name': '', 'score': 0.82}]
                        if name else [])
    return store.update(row['id'], reviewed='yes', **extra)


def test_checked_observation_uploads_with_species_and_photo(tmp_path):
    store, _, fake, uploader = setup(tmp_path)
    row = add_checked(store, cultivated='yes')
    result = uploader.upload_waiting()
    assert result['uploaded'] == 1 and result['waiting'] == 0
    sent = [kw['json']['observation'] for m, p, kw in fake.calls if p == '/observations'][0]
    assert sent['taxon_id'] == 47727                       # exact name match, not 'Acer'
    assert sent['latitude'] == 33.749 and sent['longitude'] == -84.388
    assert sent['observed_on_string'] == '2026-12-05 10:30:00'
    assert sent['geoprivacy'] == 'obscured'
    assert sent['captive_flag'] is True
    assert 'Pl@ntNet suggested Acer rubrum (82%)' in sent['description']
    photo_call = [kw for m, p, kw in fake.calls if p == '/observation_photos'][0]
    assert photo_call['data'] == {'observation_photo[observation_id]': '5001'}
    saved = store.get(row['id'])
    assert saved['inat_id'] == '5001' and saved['inat_note'] == ''


def test_unchecked_observations_never_upload(tmp_path):
    store, _, fake, uploader = setup(tmp_path)
    store.add_photo(b'jpeg', 'rover', latitude='33.7', longitude='-84.3')
    assert uploader.upload_waiting()['message'] == 'Nothing is waiting to upload.'
    assert fake.calls == []


def test_nothing_uploads_twice(tmp_path):
    store, _, fake, uploader = setup(tmp_path)
    add_checked(store)
    uploader.upload_waiting()
    uploader.upload_waiting()
    assert sum(p == '/observations' for m, p, kw in fake.calls) == 1


def test_without_location_it_waits_with_a_note(tmp_path):
    store, _, fake, uploader = setup(tmp_path)
    row = add_checked(store, lat='', lon='')
    uploader.upload_waiting()
    assert 'Needs a location' in store.get(row['id'])['inat_note']
    assert not any(p == '/observations' for m, p, kw in fake.calls)


def test_not_signed_in_says_what_to_do(tmp_path):
    store, _, fake, uploader = setup(tmp_path, signed_in=False)
    add_checked(store)
    result = uploader.upload_waiting()
    assert result['waiting'] == 1 and 'sign-in code' in result['message']
    assert fake.calls == []


def test_expired_code_signs_out(tmp_path):
    store, sign_in, fake, uploader = setup(tmp_path)
    fake.token = 'a-different-token'                       # iNaturalist no longer accepts ours
    add_checked(store)
    result = uploader.upload_waiting()
    assert 'expired' in result['message']
    assert sign_in.token is None


def test_photo_failure_retries_photo_without_duplicate_observation(tmp_path):
    store, _, fake, uploader = setup(tmp_path)
    row = add_checked(store)
    fake.fail_photo = True
    uploader.upload_waiting()
    assert store.get(row['id'])['inat_note'] == inat.NOTE_PHOTO_PENDING
    fake.fail_photo = False
    assert uploader.upload_waiting()['uploaded'] == 1
    assert sum(p == '/observations' for m, p, kw in fake.calls) == 1
    assert store.get(row['id'])['inat_note'] == ''


def test_refused_observation_is_noted_and_skipped(tmp_path):
    store, _, fake, uploader = setup(tmp_path)
    row = add_checked(store)
    fake.refuse_observation = True
    uploader.upload_waiting()
    assert store.get(row['id'])['inat_note'].startswith('iNaturalist refused')
    assert uploader.waiting() == []                         # doesn't retry forever


def test_sign_in_code_expires_after_23_hours(tmp_path):
    now = [1000.0]
    s = inat.SignIn(tmp_path / 'token', clock=lambda: now[0])
    s.save('code', 'team')
    assert inat.SignIn(tmp_path / 'token', clock=lambda: now[0]).token == 'code'
    assert oct(os.stat(tmp_path / 'token').st_mode & 0o777) == '0o600'
    now[0] += 23 * 3600 + 1
    assert s.token is None


def test_clean_token_accepts_the_page_json():
    assert inat.clean_token('{"api_token":"abc.def.ghi"}') == 'abc.def.ghi'
    assert inat.clean_token('  abc.def.ghi \n') == 'abc.def.ghi'


def test_missing_photo_is_noted_and_later_rows_still_upload(tmp_path):
    store, _, fake, uploader = setup(tmp_path)
    broken = add_checked(store)
    os.remove(store.photo_path(broken['photo']))
    good = add_checked(store)
    result = uploader.upload_waiting()
    assert result['uploaded'] == 1
    assert store.get(broken['id'])['inat_note'] == inat.NOTE_PHOTO_MISSING
    assert store.get(good['id'])['inat_id']


def test_rows_needing_a_person_are_not_retried_every_minute(tmp_path):
    store, _, fake, uploader = setup(tmp_path)
    add_checked(store, lat='', lon='')
    uploader.upload_waiting()
    assert uploader.waiting() == []
    assert uploader.upload_waiting()['message'] == 'Nothing is waiting to upload.'


def test_bad_score_does_not_crash():
    row = {'id': '1', 'time': '2026-12-05T10:30:00', 'latitude': '1', 'longitude': '2',
           'scientific_name': 'Acer rubrum', 'score': 'oops'}
    assert 'Pl@ntNet suggested Acer rubrum,' in inat.observation_fields(row, None)['description']


def test_broken_token_file_counts_as_signed_out(tmp_path):
    (tmp_path / 'token').write_text('{"token": "x", "saved_at": "not a time"}')
    s = inat.SignIn(tmp_path / 'token')
    assert s.token is None and s.status() == {'signed_in': False}
