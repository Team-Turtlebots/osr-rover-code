import pytest

from osr_biodiversity.animaldetect import AnimalDetectError, identify, parse_response

# Made from the field list at https://www.animaldetect.com/doc/api/detect
FOX = {'class': 'mammalia', 'order': 'carnivora', 'family': 'canidae',
       'genus': 'vulpes', 'species': 'vulpes'}
FAMILY = {'class': 'mammalia', 'order': 'carnivora', 'family': 'canidae', 'genus': '', 'species': ''}
SAMPLE = {'annotations': [
    {'id': 0, 'bbox': [0.1, 0.1, 0.5, 0.5], 'score': 0.7, 'label': 'canine family',
     'taxonomy': FAMILY,
     'top_candidates': [{'label': 'canine family', 'score': 0.7, 'taxonomy': FAMILY},
                        {'label': 'red fox', 'score': 0.18, 'taxonomy': FOX}]}]}


def test_group_then_species_candidate():
    matches = parse_response(SAMPLE)
    assert [m['scientific_name'] for m in matches] == ['Canidae', 'Vulpes vulpes']
    assert matches[1] == {'scientific_name': 'Vulpes vulpes', 'common_name': 'red fox',
                          'family': 'Canidae', 'score': 0.18}


def test_full_species_name_is_not_doubled():
    taxonomy = dict(FOX, species='Vulpes vulpes')
    data = {'annotations': [{'label': 'red fox', 'score': 0.9, 'taxonomy': taxonomy}]}
    assert parse_response(data)[0]['scientific_name'] == 'Vulpes vulpes'


def test_best_animal_wins_and_people_are_ignored():
    human = {'label': 'human', 'score': 0.99, 'taxonomy': {'genus': 'homo', 'species': 'sapiens'}}
    unsure = {'label': 'canine family', 'score': 0.3, 'taxonomy': FAMILY}
    fox = {'label': 'red fox', 'score': 0.9, 'taxonomy': FOX}
    assert [m['common_name'] for m in parse_response({'annotations': [human, unsure, fox]})] == ['red fox']
    assert parse_response({'annotations': [human]}) == []


def test_nothing_or_unnamed_animal_is_no_match():
    assert parse_response({'annotations': []}) == []
    assert parse_response({'annotations': [{'label': 'animal', 'score': 0.9, 'taxonomy': {}}]}) == []


class FakeResponse:
    def __init__(self, status_code, payload=None):
        self.status_code, self._payload = status_code, payload

    def json(self):
        if self._payload is None:
            raise ValueError('no json')
        return self._payload


class FakeSession:
    def __init__(self, response=None, error=None):
        self.response, self.error, self.calls = response, error, []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.error:
            raise self.error
        return self.response


requests = pytest.importorskip('requests')


def test_identify_sends_key_user_agent_and_country():
    session = FakeSession(FakeResponse(200, SAMPLE))
    assert identify(b'jpg', 'sk_KEY', country='USA', session=session)[0]['family'] == 'Canidae'
    url, kwargs = session.calls[0]
    assert url == 'https://api.animaldetect.com/v1/detect'
    assert kwargs['headers']['Authorization'] == 'Bearer sk_KEY'
    assert kwargs['headers']['User-Agent']
    assert kwargs['files']['image'][1] == b'jpg'
    assert kwargs['data']['country'] == 'USA'


@pytest.mark.parametrize('status', [400, 401, 402, 413, 422, 429, 500, 503])
def test_http_errors_raise(status):
    with pytest.raises(AnimalDetectError):
        identify(b'jpg', 'K', session=FakeSession(FakeResponse(status)))


def test_unreadable_reply_and_no_internet_raise():
    with pytest.raises(AnimalDetectError, match="couldn't read"):
        identify(b'jpg', 'K', session=FakeSession(FakeResponse(200)))
    with pytest.raises(AnimalDetectError, match='internet'):
        identify(b'jpg', 'K', session=FakeSession(error=requests.exceptions.ConnectionError()))
