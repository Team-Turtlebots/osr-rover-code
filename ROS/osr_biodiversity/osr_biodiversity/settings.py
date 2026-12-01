"""Page settings that should survive a restart, saved as <data_dir>/settings.json.

Right now there is one setting: how many degrees to turn the camera picture
clockwise (0, 90, 180 or 270), for when the camera is mounted sideways or
upside down. No ROS imports, so it can be unit-tested without ROS.
"""
import json
import os
import threading

ROTATIONS = (0, 90, 180, 270)


class Settings:

    def __init__(self, data_dir):
        self.path = os.path.join(os.path.expanduser(data_dir), 'settings.json')
        self._lock = threading.Lock()
        self._values = {'rotation': 0}
        try:
            with open(self.path, encoding='utf-8') as f:
                saved = json.load(f)
            if saved.get('rotation') in ROTATIONS:
                self._values['rotation'] = saved['rotation']
        except (OSError, ValueError, AttributeError):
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
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp_path = self.path + '.tmp'
            with open(tmp_path, 'w', encoding='utf-8') as f:
                json.dump(self._values, f)
            os.replace(tmp_path, self.path)
        return degrees
