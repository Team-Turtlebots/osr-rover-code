"""Lets Marpy work by itself, with no Wi-Fi and nobody tapping buttons.

- AutoCapture takes a photo every so many seconds and saves it on the rover.
  It never needs a network. The phone page turns it on and off, and the choice
  is remembered after a restart (settings.auto_photo_s).
- WaitingPhotos identifies the photos that are still waiting ('pending'). In the
  field it finds no internet and tries again later, so the photos get identified
  by themselves once the rover is back on a network with internet.

Neither one moves the rover. No ROS imports, so it can be unit-tested without ROS.
"""
import shutil
import threading
import time
from datetime import datetime

from .plantnet import PlantNetError

MIN_FREE_BYTES = 1_000_000_000     # stop at 1 GB left: a full card can stop the whole Pi
JUST_TAKEN_S = 60                  # someone tapped Identify a moment ago: leave that photo alone


class AutoCapture:
    """Takes a photo every settings.auto_photo_s seconds (0 means off)."""

    def __init__(self, get_jpeg, store, settings, log=print, clock=time.monotonic,
                 free_bytes=None):
        self.get_jpeg = get_jpeg
        self.store = store
        self.settings = settings
        self.log = log
        self.clock = clock
        self.free_bytes = free_bytes or (lambda: shutil.disk_usage(store.data_dir).free)
        self.message = ''          # why no photo is being taken, for the phone page
        self._every = 0
        self._next_time = 0.0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()

    def status(self):
        return {'every_s': self.settings.auto_photo_s, 'message': self.message}

    def step(self):
        """Take a photo if it's time. Returns the new observation, or None."""
        every = self.settings.auto_photo_s
        now = self.clock()
        if every != self._every:        # just turned on, or a new choice: start right away
            self._every = every
            self._next_time = now
        if not every:
            self.message = ''
            return None
        if now < self._next_time:
            return None

        jpeg = self.get_jpeg()          # full resolution
        if not jpeg:
            self.message = 'Waiting for the camera.'
            return None                 # still due, so the next step tries again
        self._next_time = now + every
        if self.free_bytes() < MIN_FREE_BYTES:
            self.message = "Paused: the rover's memory card is almost full."
            return None
        site = self.settings.site or {'latitude': '', 'longitude': ''}
        row = self.store.add_photo(jpeg, source='auto', **site)
        self.message = ''
        return row

    def _loop(self):
        while not self._stop.wait(1.0):
            try:
                self.step()
            except Exception as e:                    # never let the thread die
                self.message = f"Couldn't save a photo: {e}"
                self.log(f'Automatic photo failed: {e}')


class WaitingPhotos:
    """Identifies pending photos, on a timer and for the Retry waiting button."""

    def __init__(self, store, identifier, period_s=60.0, log=print, now=datetime.now):
        self.store = store
        self.identifier = identifier       # None if there is no API key
        self.period_s = period_s
        self.log = log
        self.now = now
        self._busy = threading.Lock()      # so a photo is never sent twice at once
        self._bad_ids = set()              # photos Pl@ntNet can't use; only the button retries them
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()

    def identify_all(self, by_itself=False, max_seconds=None):
        """Identify waiting photos, oldest first.

        Stops at the first problem that would hit every photo, such as no internet.
        max_seconds keeps a button tap short when hundreds are waiting.
        Returns retried, identified, still_pending, message and wait_s (how long
        to wait before trying again)."""
        if not self._busy.acquire(blocking=False):
            return self._result(0, 0, 'Already identifying the waiting photos.')
        try:
            return self._identify_all(by_itself, max_seconds)
        finally:
            self._busy.release()

    def _identify_all(self, by_itself, max_seconds):
        rows = self.store.pending()
        if by_itself:
            rows = [r for r in rows if r['id'] not in self._bad_ids and not self._just_taken(r)]
        if not rows:
            return self._result(0, 0, 'Nothing is waiting to be identified.')
        if self.identifier is None:
            return self._result(len(rows), 0, 'No Pl@ntNet API key is set up on the rover, '
                                              'so photos are waiting.')
        started = time.monotonic()
        identified = 0
        problem = ''
        wait_s = 0
        for row in rows:
            if self._stop.is_set():
                break
            if max_seconds is not None and time.monotonic() - started > max_seconds:
                problem = 'Tap again to do more now.'
                break
            try:
                jpeg = self.store.read_photo(row['photo'])
            except (OSError, ValueError) as e:
                problem = f'Photo #{row["id"]} is missing.'
                self._bad_ids.add(row['id'])
                self._note(row, f'photo missing: {e}')
                continue
            try:
                results = self.identifier(jpeg, row['organ'])
            except PlantNetError as e:
                problem = str(e)
                self._note(row, problem)
                if e.wait_s is None:           # only this photo is the problem
                    self._bad_ids.add(row['id'])
                    continue
                wait_s = e.wait_s
                break
            try:
                self.store.apply_results(row['id'], results)
            except KeyError:
                continue                       # someone deleted it meanwhile
            identified += 1

        if identified == len(rows):
            message = f'Identified all {identified} waiting photos.'
        else:
            message = f'Identified {identified} of {len(rows)}. {problem}'
        return self._result(len(rows), identified, message, wait_s)

    def _result(self, retried, identified, message, wait_s=0):
        return {'retried': retried, 'identified': identified,
                'still_pending': len(self.store.pending()), 'message': message,
                'wait_s': wait_s}

    def _note(self, row, text):
        if row['notes'] == text:
            return                             # already says so; don't rewrite the file
        try:
            self.store.update(row['id'], notes=text)
        except KeyError:
            pass                               # deleted meanwhile

    def _just_taken(self, row):
        """True for a photo a person just took: the page is identifying it already."""
        if row['source'] == 'auto':
            return False
        try:
            age = (self.now() - datetime.fromisoformat(row['time'])).total_seconds()
        except ValueError:
            return False
        return 0 <= age < JUST_TAKEN_S

    def _loop(self):
        wait_s = self.period_s
        while not self._stop.wait(wait_s):
            wait_s = self.period_s
            try:
                result = self.identify_all(by_itself=True)
                wait_s = max(wait_s, result['wait_s'])
                if result['identified']:
                    self.log(result['message'])
            except Exception as e:                    # never let the thread die
                self.log(f'Identifying waiting photos failed: {e}')
