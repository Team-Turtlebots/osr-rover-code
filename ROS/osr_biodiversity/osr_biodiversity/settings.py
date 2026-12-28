"""Page settings that should survive a restart, saved as <data_dir>/settings.json.

Settings:
- rotation: how many degrees to turn the camera picture clockwise (0, 90, 180
  or 270), for when the camera is mounted sideways or upside down.
- site: where the rover is working today (latitude, longitude), typed in on the
  phone page. Marpy has no GPS yet, so new observations get this location.
  None means "not set".
- auto_photo_s: take a photo by itself every this many seconds; 0 means off.
No ROS imports, so it can be unit-tested without ROS.
"""
import json
import os
import threading

ROTATIONS = (0, 90, 180, 270)
AUTO_PHOTO_MIN_S, AUTO_PHOTO_MAX_S = 5, 3600


class Settings:

    def __init__(self, data_dir):
        self.path = os.path.join(os.path.expanduser(data_dir), 'settings.json')
        self._lock = threading.Lock()
        self._values = {'rotation': 0, 'site': None, 'auto_photo_s': 0}
        try:
            with open(self.path, encoding='utf-8') as f:
                saved = json.load(f)
            if saved.get('rotation') in ROTATIONS:
                self._values['rotation'] = saved['rotation']
            self._values['auto_photo_s'] = check_auto_photo(saved.get('auto_photo_s', 0))
            site = saved.get('site')
            if site:
                self._values['site'] = check_site(site['latitude'], site['longitude'])
        except (OSError, ValueError, AttributeError, KeyError, TypeError):
            pass                      # no file yet, or a broken one: use the defaults

    @property
    def rotation(self):
        return self._values['rotation']

    def set_rotation(self, degrees):
        degrees = int(degrees) % 360
        if degrees not in ROTATIONS:
            raise ValueError('Rotation must be 0, 90, 180 or 270 degrees.')
        with self._lock:
            self._values['rotation'] = degrees
            self._save()
        return degrees

    @property
    def site(self):
        """{'latitude': 33.749, 'longitude': -84.388}, or None if not set."""
        site = self._values['site']
        return dict(site) if site else None

    def set_site(self, latitude, longitude):
        """Remember today's location. Raises ValueError for impossible numbers."""
        site = check_site(latitude, longitude)
        with self._lock:
            self._values['site'] = site
            self._save()
        return dict(site)

    def clear_site(self):
        with self._lock:
            self._values['site'] = None
            self._save()

    @property
    def auto_photo_s(self):
        return self._values['auto_photo_s']

    def set_auto_photo(self, seconds):
        """Take a photo every this many seconds; 0 turns it off."""
        seconds = check_auto_photo(seconds)
        with self._lock:
            self._values['auto_photo_s'] = seconds
            self._save()
        return seconds

    def _save(self):
        # call with the lock held; write a temp file then rename, so a crash never
        # leaves half a file
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp_path = self.path + '.tmp'
        with open(tmp_path, 'w', encoding='utf-8') as f:
            json.dump(self._values, f)
        os.replace(tmp_path, self.path)


def check_auto_photo(seconds):
    """Seconds between automatic photos as a whole number, or raise ValueError."""
    try:
        seconds = int(seconds)
    except (TypeError, ValueError):
        raise ValueError('Choose how many seconds between photos.')
    if seconds != 0 and not AUTO_PHOTO_MIN_S <= seconds <= AUTO_PHOTO_MAX_S:
        raise ValueError(f'Choose {AUTO_PHOTO_MIN_S} to {AUTO_PHOTO_MAX_S} seconds, or 0 for off.')
    return seconds


def check_site(latitude, longitude):
    """Turn typed-in numbers into a location dict, or raise ValueError.

    Rounded to 5 decimal places, about 1 meter: more digits only look precise."""
    try:
        lat, lon = float(latitude), float(longitude)
    except (TypeError, ValueError):
        raise ValueError('Latitude and longitude must be numbers, like 33.7490 and -84.3880.')
    if not -90 <= lat <= 90:
        raise ValueError('Latitude must be between -90 and 90.')
    if not -180 <= lon <= 180:
        raise ValueError('Longitude must be between -180 and 180.')
    if lat == 0 and lon == 0:
        raise ValueError('0, 0 is in the ocean. Check the numbers.')
    return {'latitude': round(lat, 5), 'longitude': round(lon, 5)}


def parse_site_text(text):
    """'33.7490, -84.3880' (as copied from Google or Apple Maps) -> (33.749, -84.388)."""
    parts = [p for p in text.replace(',', ' ').replace(';', ' ').split() if p]
    if len(parts) != 2:
        raise ValueError('Paste two numbers, latitude then longitude, like: 33.7490, -84.3880')
    return parts[0], parts[1]
