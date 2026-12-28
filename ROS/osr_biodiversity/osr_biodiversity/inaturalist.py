"""Upload checked observations to iNaturalist automatically.

How it works:
1. Once per field day, an adult signs in to the team's iNaturalist account on a
   phone, opens https://www.inaturalist.org/users/api_token, copies the code,
   and pastes it into Marpy's page. The code (a "JWT") lasts 24 hours.
2. While the code is valid and the rover has internet, every observation a person
   has marked as checked (reviewed = 'yes') is uploaded: photo, date, location,
   species, and "planted" (captive/cultivated) if set.

Why a person must check each one: iNaturalist doesn't allow observations or IDs
posted by a machine with no person looking at each one. Breaking that rule can get
the account suspended. See https://www.inaturalist.org/pages/machine_generated_content

API (v1, https://api.inaturalist.org/v1/docs):
    GET  /v1/users/me                  check the code works, get the account name
    GET  /v1/taxa/autocomplete?q=...   scientific name -> iNaturalist taxon id
    POST /v1/observations              JSON {"observation": {...}}
    POST /v1/observation_photos        multipart: observation_photo[observation_id], file
All calls send the code in the Authorization header.

No ROS imports, so it can be unit-tested without ROS. `requests` is imported
inside the calls, and tests pass a fake `session`.
"""
import json
import os
import threading
import time
from datetime import datetime

API = 'https://api.inaturalist.org/v1'
TOKEN_PAGE = 'https://www.inaturalist.org/users/api_token'
TOKEN_LIFETIME_S = 23 * 3600          # iNaturalist says 24 h; stop an hour early to be safe
USER_AGENT = 'Marpy/0.1 (Team TurtleBots FIRST LEGO League rover)'
PAUSE_BETWEEN_CALLS_S = 1.0           # iNaturalist asks apps not to hammer the API
GEOPRIVACY = ('open', 'obscured', 'private')

NOTE_PHOTO_PENDING = 'iNaturalist: photo not uploaded yet'
NOTE_NEEDS_LOCATION = ('Needs a location before it can go to iNaturalist. '
                       'Use the zip and set it on the map.')
NOTE_PHOTO_MISSING = 'The photo file is missing on the rover, so it can\'t be uploaded.'
# Rows with a note starting like this wait for a person: uncheck and check to retry.
NEEDS_A_PERSON = ('iNaturalist refused', NOTE_NEEDS_LOCATION, NOTE_PHOTO_MISSING)


class INatError(Exception):
    """Something the user should hear about. `retry` says whether trying again
    later could work (no internet) or not (iNaturalist refused the observation)."""

    def __init__(self, message, retry=True):
        super().__init__(message)
        self.retry = retry


class SignInExpired(INatError):
    def __init__(self):
        super().__init__('The iNaturalist sign-in code has expired or is wrong. '
                         f'Get a new one from {TOKEN_PAGE} and paste it in.', retry=True)


def observation_url(inat_id):
    return f'https://www.inaturalist.org/observations/{inat_id}'


# ---- sign-in code -----------------------------------------------------------

class SignIn:
    """Keeps the pasted sign-in code in a private file so a restart doesn't lose it."""

    def __init__(self, path, clock=time.time):
        self.path = os.path.expanduser(path)
        self._clock = clock
        self._lock = threading.Lock()
        self._data = None
        try:
            with open(self.path, encoding='utf-8') as f:
                data = json.load(f)
            if data.get('token') and data.get('saved_at'):
                self._data = data
        except (OSError, ValueError, AttributeError):
            pass

    def _valid_data(self):
        with self._lock:
            data = self._data
        try:
            if data and self._clock() - float(data['saved_at']) <= TOKEN_LIFETIME_S:
                return data
        except (TypeError, ValueError):
            pass
        return None

    @property
    def token(self):
        """The code, or None if there is none or it's too old."""
        data = self._valid_data()
        return data['token'] if data else None

    def status(self):
        data = self._valid_data()
        if not data:
            return {'signed_in': False}
        expires = datetime.fromtimestamp(float(data['saved_at']) + TOKEN_LIFETIME_S)
        return {'signed_in': True, 'login': data.get('login', ''),
                'expires': expires.isoformat(timespec='minutes')}

    def save(self, token, login):
        data = {'token': token, 'login': login, 'saved_at': self._clock()}
        with self._lock:
            self._data = data
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + '.tmp'
            # 0o600: only the rover's user can read it, like the Pl@ntNet key
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(data, f)
            os.replace(tmp, self.path)

    def forget(self):
        with self._lock:
            self._data = None
            try:
                os.remove(self.path)
            except FileNotFoundError:
                pass


def clean_token(text):
    """People paste all sorts: the bare code, or the page's {"api_token":"..."}."""
    text = (text or '').strip()
    if text.startswith('{'):
        try:
            text = json.loads(text).get('api_token', '')
        except (ValueError, AttributeError):
            return ''
    return text.strip().strip('"')


# ---- talking to iNaturalist -------------------------------------------------

class Client:
    """Thin wrapper around the iNaturalist API calls Marpy needs."""

    def __init__(self, token, session=None, timeout=30.0, pause=PAUSE_BETWEEN_CALLS_S):
        self.token = token
        self.timeout = timeout
        self.pause = pause
        self._session = session

    def _http(self):
        if self._session is None:
            import requests
            self._session = requests.Session()
        return self._session

    def _call(self, method, path, **kwargs):
        try:
            import requests
            network_errors = (requests.exceptions.RequestException,)
        except ImportError:                          # tests without requests installed
            network_errors = (OSError,)
        headers = {'User-Agent': USER_AGENT}
        if self.token:
            headers['Authorization'] = self.token
        try:
            response = self._http().request(method, API + path, headers=headers,
                                            timeout=self.timeout, **kwargs)
        except network_errors as e:
            raise INatError("Couldn't reach iNaturalist. Check the rover has internet. "
                            f'({e.__class__.__name__})') from e
        finally:
            if self.pause:
                time.sleep(self.pause)
        status = response.status_code
        if status == 401:
            raise SignInExpired()
        if status == 429 or status >= 500:
            raise INatError(f'iNaturalist is busy (HTTP {status}). Marpy will try again later.')
        if status >= 400:
            raise INatError(f'iNaturalist refused it (HTTP {status}): {response.text[:200]}',
                            retry=False)
        try:
            return response.json()
        except ValueError as e:
            raise INatError("iNaturalist sent a reply Marpy couldn't read.") from e

    def whoami(self):
        """Account name for this code. Raises SignInExpired if the code is wrong."""
        data = self._call('GET', '/users/me')
        results = data.get('results') or [{}]
        return results[0].get('login', '')

    def taxon_id(self, scientific_name):
        """iNaturalist's number for a species name, or None if there's no exact match."""
        if not scientific_name:
            return None
        data = self._call('GET', '/taxa/autocomplete',
                          params={'q': scientific_name, 'per_page': 10})
        wanted = scientific_name.strip().lower()
        for taxon in data.get('results', []):
            if taxon.get('name', '').lower() == wanted:
                return taxon.get('id')
        return None

    def create_observation(self, fields):
        data = self._call('POST', '/observations', json={'observation': fields})
        if isinstance(data, list):                   # older replies came as a list
            data = data[0] if data else {}
        obs_id = data.get('id')
        if not obs_id:
            raise INatError("iNaturalist didn't return an observation number.")
        return obs_id

    def add_photo(self, inat_id, jpeg_bytes, filename):
        self._call('POST', '/observation_photos',
                   data={'observation_photo[observation_id]': str(inat_id)},
                   files={'file': (filename, jpeg_bytes, 'image/jpeg')})


def observation_fields(row, taxon_id, geoprivacy='obscured'):
    """What we send to iNaturalist for one row of observations.csv."""
    when = row.get('time', '').replace('T', ' ')
    try:
        percent = f" ({round(float(row.get('score', '')) * 100)}%)"
    except ValueError:
        percent = ''
    service = 'Animal Detect' if row.get('kind') == 'animal' else 'Pl@ntNet'
    how = (f"{service} suggested {row['scientific_name']}" + percent
           + ', and a team member checked it.') if row.get('scientific_name') else \
        'A team member checked this photo.'
    fields = {
        'observed_on_string': when,
        'latitude': float(row['latitude']),
        'longitude': float(row['longitude']),
        'geoprivacy': geoprivacy if geoprivacy in GEOPRIVACY else 'obscured',
        'captive_flag': row.get('cultivated', '') == 'yes',
        'owners_identification_from_vision': False,
        'description': ("Photographed by Marpy, Team TurtleBots' FIRST LEGO League rover. "
                        + how + f" (Marpy observation #{row['id']})"),
    }
    if row.get('scientific_name'):
        fields['species_guess'] = row['scientific_name']
    if taxon_id:
        fields['taxon_id'] = taxon_id
    return fields


# ---- deciding what to upload ------------------------------------------------

def has_location(row):
    try:
        lat, lon = float(row.get('latitude', '')), float(row.get('longitude', ''))
    except ValueError:
        return False
    return -90 <= lat <= 90 and -180 <= lon <= 180


def waiting_rows(rows):
    """Checked rows not on iNaturalist yet (or whose photo didn't make it)."""
    out = []
    for r in rows:
        if r.get('reviewed') != 'yes':
            continue
        if r.get('inat_id') and r.get('inat_note') != NOTE_PHOTO_PENDING:
            continue                                    # already done
        if r.get('inat_note', '').startswith(NEEDS_A_PERSON):
            continue                                    # needs a person: uncheck + check
        out.append(r)
    return out


class Uploader:
    """Uploads waiting observations. One upload run at a time.

    store: ObservationStore; sign_in: SignIn; make_client(token) -> Client
    """

    def __init__(self, store, sign_in, geoprivacy='obscured', make_client=Client):
        self.store = store
        self.sign_in = sign_in
        self.geoprivacy = geoprivacy
        self.make_client = make_client
        self._run_lock = threading.Lock()
        self.last_message = ''

    def waiting(self):
        return waiting_rows(self.store.all())

    def upload_waiting(self):
        """Upload everything waiting. Returns a summary dict with a message."""
        if not self._run_lock.acquire(blocking=False):
            return {'uploaded': 0, 'message': 'An upload is already running.'}
        try:
            return self._upload_waiting()
        finally:
            self._run_lock.release()

    def _upload_waiting(self):
        token = self.sign_in.token
        waiting = self.waiting()
        if not waiting:
            return self._done(0, 0, 'Nothing is waiting to upload.')
        if not token:
            return self._done(0, len(waiting), f'{len(waiting)} checked observation(s) are '
                              'waiting. Paste an iNaturalist sign-in code to upload them.')
        client = self.make_client(token)
        uploaded = skipped = 0
        for row in waiting:
            if not has_location(row):
                self.store.update(row['id'], inat_note=NOTE_NEEDS_LOCATION)
                skipped += 1
                continue
            try:
                photo = self.store.read_photo(row['photo'])
            except (OSError, ValueError):
                self.store.update(row['id'], inat_note=NOTE_PHOTO_MISSING)
                skipped += 1
                continue
            try:
                self._upload_one(client, row, photo)
                uploaded += 1
            except SignInExpired as e:
                self.sign_in.forget()
                return self._done(uploaded, len(self.waiting()), str(e))
            except INatError as e:
                if not e.retry:
                    self.store.update(row['id'], inat_note=str(e))
                    skipped += 1
                    continue
                # no internet or iNaturalist busy: stop and try again next time
                return self._done(uploaded, len(self.waiting()), str(e))
        left = len(self.waiting())
        msg = f'Uploaded {uploaded} observation(s) to iNaturalist.'
        if skipped:
            msg += f' {skipped} need attention: see the note on each.'
        return self._done(uploaded, left, msg)

    def _upload_one(self, client, row, photo):
        inat_id = row.get('inat_id')
        if not inat_id:
            taxon = client.taxon_id(row.get('scientific_name', ''))
            inat_id = client.create_observation(
                observation_fields(row, taxon, self.geoprivacy))
            # remember it right away, so a failed photo upload never makes a duplicate
            self.store.update(row['id'], inat_id=inat_id, inat_note=NOTE_PHOTO_PENDING)
        client.add_photo(inat_id, photo, f"marpy_{int(row['id']):05d}.jpg")
        self.store.update(row['id'], inat_note='')

    def _done(self, uploaded, waiting, message):
        self.last_message = message
        return {'uploaded': uploaded, 'waiting': waiting, 'message': message}


class AutoUpload:
    """Background thread: every `period_s`, upload waiting observations if signed in."""

    def __init__(self, uploader, period_s=60.0, log=print):
        self.uploader = uploader
        self.period_s = period_s
        self.log = log
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.wait(self.period_s):
            if not self.uploader.sign_in.token or not self.uploader.waiting():
                continue
            try:
                result = self.uploader.upload_waiting()
                if result['uploaded']:
                    self.log(result['message'])
            except Exception as e:                    # never let the thread die
                self.log(f'iNaturalist upload failed: {e}')
