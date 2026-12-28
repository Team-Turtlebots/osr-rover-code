from datetime import datetime

import pytest

from osr_biodiversity.auto_photos import AutoCapture, WaitingPhotos
from osr_biodiversity.observations import ObservationStore
from osr_biodiversity.plantnet import PlantNetError
from osr_biodiversity.settings import Settings

MATCH = [{'scientific_name': 'Acer rubrum', 'common_name': 'Red maple',
          'family': 'Sapindaceae', 'score': 0.82}]
NOON = datetime(2026, 12, 5, 12, 0, 0)


class Rover:
    """A fake camera, clock and memory card around a real AutoCapture."""

    def __init__(self, tmp_path):
        self.jpeg = b'jpeg'
        self.time = 0.0
        self.free = 50_000_000_000
        self.store = ObservationStore(tmp_path, clock=lambda: NOON)
        self.settings = Settings(tmp_path)
        self.capture = AutoCapture(lambda: self.jpeg, self.store, self.settings,
                                   clock=lambda: self.time, free_bytes=lambda: self.free)

    def run(self, seconds):
        for _ in range(seconds):
            self.capture.step()
            self.time += 1
        return len(self.store.all())


@pytest.fixture
def rover(tmp_path):
    return Rover(tmp_path)


def test_off_until_turned_on(rover):
    assert rover.run(100) == 0


def test_takes_a_photo_right_away_then_every_30_seconds(rover):
    rover.settings.set_auto_photo(30)
    rover.settings.set_site(33.749, -84.388)
    assert rover.run(1) == 1
    assert rover.run(60) == 3
    row = rover.store.all()[0]
    assert (row['source'], row['status'], row['latitude']) == ('auto', 'pending', '33.749')
    rover.settings.set_auto_photo(0)
    assert rover.run(100) == 3


def test_waits_for_the_camera_then_starts(rover):
    rover.settings.set_auto_photo(30)
    rover.jpeg = None
    assert rover.run(5) == 0
    assert 'camera' in rover.capture.status()['message']
    rover.jpeg = b'jpeg'
    assert rover.run(1) == 1
    assert rover.capture.status()['message'] == ''


def test_stops_before_the_card_is_full(rover):
    rover.settings.set_auto_photo(10)
    rover.free = 1000
    assert rover.run(30) == 0
    assert 'full' in rover.capture.status()['message']


def add(store, n, source='auto'):
    for _ in range(n):
        store.add_photo(b'jpeg', source=source)


def test_offline_tries_one_photo_then_waits_and_later_identifies_all(tmp_path):
    store = ObservationStore(tmp_path)
    add(store, 3)
    online = False
    calls = []

    def identifier(jpeg, organ):
        calls.append(1)
        if not online:
            raise PlantNetError('no internet')
        return MATCH

    waiting = WaitingPhotos(store, identifier)
    result = waiting.identify_all(by_itself=True)
    assert (len(calls), result['still_pending'], result['wait_s']) == (1, 3, 60)
    online = True
    assert waiting.identify_all(by_itself=True)['identified'] == 3
    assert store.pending() == []


def test_one_bad_photo_does_not_block_the_others(tmp_path):
    store = ObservationStore(tmp_path)
    add(store, 3)
    calls = []

    def identifier(jpeg, organ):
        calls.append(1)
        if len(calls) == 1:
            raise PlantNetError('bad photo', wait_s=None)
        return MATCH

    waiting = WaitingPhotos(store, identifier)
    assert waiting.identify_all(by_itself=True)['identified'] == 2
    waiting.identify_all(by_itself=True)
    assert len(calls) == 3                               # not sent again by itself
    assert waiting.identify_all()['identified'] == 1     # but the button does retry it


def test_leaves_a_photo_someone_is_identifying_right_now(tmp_path):
    store = ObservationStore(tmp_path, clock=lambda: NOON)
    add(store, 1, source='rover')
    now = NOON
    waiting = WaitingPhotos(store, lambda j, o: MATCH, now=lambda: now)
    assert waiting.identify_all(by_itself=True)['identified'] == 0
    now = datetime(2026, 12, 5, 12, 5, 0)
    assert waiting.identify_all(by_itself=True)['identified'] == 1


def test_photo_deleted_while_being_identified(tmp_path):
    store = ObservationStore(tmp_path)
    add(store, 2)

    def identifier(jpeg, organ):
        if len(store.all()) == 2:
            store.delete(1)
        return MATCH

    assert WaitingPhotos(store, identifier).identify_all(by_itself=True)['identified'] == 1


def test_background_threads_do_the_work(tmp_path):
    import time
    store = ObservationStore(tmp_path)
    settings = Settings(tmp_path)
    settings.set_auto_photo(3600)
    capture = AutoCapture(lambda: b'jpeg', store, settings)
    waiting = WaitingPhotos(store, lambda j, o: MATCH, period_s=0.2)
    capture.start()
    waiting.start()
    deadline = time.time() + 10
    while time.time() < deadline and not any(r['status'] == 'identified' for r in store.all()):
        time.sleep(0.05)
    capture.stop()
    waiting.stop()
    assert [r['status'] for r in store.all()] == ['identified']
