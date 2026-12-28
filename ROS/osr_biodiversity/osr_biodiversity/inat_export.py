"""Package checked observations so a person can upload them to iNaturalist.

Marpy can't post to iNaturalist by itself (that needs an iNaturalist login on the
rover). Instead, this makes a zip file with:

    marpy_00001_Acer_rubrum.jpg   one photo per checked observation, with the date and
    marpy_00002_...jpg            location written inside the photo (EXIF), the way a
                                  phone camera does it
    marpy_for_inaturalist.csv     what Marpy found for each photo
    HOW_TO_UPLOAD.txt             steps for the person who uploads

iNaturalist's web uploader (https://www.inaturalist.org/observations/upload) reads the
date and location from the photos, so they don't have to be typed in again.

Only observations a person has marked as checked (reviewed = 'yes') go in the zip:
iNaturalist expects a real person to stand behind every observation.

No ROS imports, so it can be unit-tested without ROS. `piexif` is imported inside
add_exif() so the rest of the package works without it.
"""
import csv
import io
import re
import zipfile
from datetime import datetime

CSV_NAME = 'marpy_for_inaturalist.csv'
CSV_FIELDS = ['file', 'marpy_id', 'time', 'latitude', 'longitude', 'scientific_name',
              'common_name', 'score', 'plant_part', 'source', 'notes', 'kind']

HOW_TO_UPLOAD = """\
Uploading Marpy's observations to iNaturalist
=============================================

1. Sign in to the team's iNaturalist account (run by an adult on the team).
2. Open https://www.inaturalist.org/observations/upload
3. Drag all the .jpg files from this zip onto the page. Each photo becomes one
   observation card. If two photos show the same plant or animal, drag one card onto the
   other to combine them.
4. iNaturalist fills in the date and place from the photo. {location_note}
5. For the species, type the scientific name from the file name (or from
   marpy_for_inaturalist.csv). iNaturalist will also suggest names; if its
   suggestion disagrees with Marpy's, look closer before choosing.
6. If the plant was planted by people (a garden, a park flower bed, a pot),
   or the animal is a pet or lives in a zoo or on a farm, tick
   "Captive / cultivated".
7. Click Submit.

Tip: if the location is near a home or school, set Geoprivacy to "Obscured" so
the exact spot isn't public.
"""


def is_checked(row):
    return row.get('reviewed', '').strip().lower() == 'yes'


def has_location(row):
    return parse_coordinate(row.get('latitude'), 90) is not None and \
        parse_coordinate(row.get('longitude'), 180) is not None


def parse_coordinate(value, limit):
    """'33.7490' -> 33.749. Returns None if empty or outside -limit..limit."""
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    if not -limit <= number <= limit:
        return None
    return number


def photo_name(row):
    """marpy_00012_Acer_rubrum.jpg: number first so files stay in order."""
    name = re.sub(r'[^A-Za-z0-9]+', '_', row.get('scientific_name', '')).strip('_')
    return f"marpy_{int(row['id']):05d}{'_' + name if name else ''}.jpg"


def _to_dms(degrees):
    """Decimal degrees -> EXIF's ((deg,1),(min,1),(sec*100,100)) format."""
    # Work in hundredths of a second, so rounding can never give 60 seconds
    hundredths = round(abs(degrees) * 360000)
    d, rest = divmod(hundredths, 360000)
    m, s = divmod(rest, 6000)
    return ((d, 1), (m, 1), (s, 100))


def add_exif(jpeg_bytes, when=None, latitude=None, longitude=None):
    """Return a copy of the JPEG with the date taken and GPS position written in.

    The picture itself isn't re-compressed, only the information block changes.
    `when` is a datetime (local time, like a camera's clock).
    """
    import piexif

    try:
        exif = piexif.load(jpeg_bytes)
    except Exception:          # no EXIF yet, or a broken block: start fresh
        exif = {'0th': {}, 'Exif': {}, 'GPS': {}, '1st': {}, 'thumbnail': None}
    exif['thumbnail'] = None   # an old thumbnail could show the picture unrotated
    exif['1st'] = {}

    if when is not None:
        stamp = when.strftime('%Y:%m:%d %H:%M:%S').encode()
        exif['0th'][piexif.ImageIFD.DateTime] = stamp
        exif['Exif'][piexif.ExifIFD.DateTimeOriginal] = stamp
        exif['Exif'][piexif.ExifIFD.DateTimeDigitized] = stamp

    if latitude is not None and longitude is not None:
        exif['GPS'] = {
            piexif.GPSIFD.GPSVersionID: (2, 3, 0, 0),
            piexif.GPSIFD.GPSLatitudeRef: b'N' if latitude >= 0 else b'S',
            piexif.GPSIFD.GPSLatitude: _to_dms(latitude),
            piexif.GPSIFD.GPSLongitudeRef: b'E' if longitude >= 0 else b'W',
            piexif.GPSIFD.GPSLongitude: _to_dms(longitude),
        }

    out = io.BytesIO()
    piexif.insert(piexif.dump(exif), jpeg_bytes, out)
    return out.getvalue()


def build_zip(rows, read_photo):
    """Make the zip described at the top of this file.

    rows: observation rows (dicts from ObservationStore). Only checked ones are used,
          and not ones already uploaded automatically (that would make duplicates).
    read_photo(rel_path) -> JPEG bytes
    Returns (zip_bytes, summary) where summary is
        {'photos': 3, 'without_location': 1, 'missing_photos': 0}
    """
    checked = sorted((r for r in rows if is_checked(r) and not r.get('inat_id')),
                     key=lambda r: int(r['id']))
    summary = {'photos': 0, 'without_location': 0, 'missing_photos': 0,
               'already_on_inaturalist': sum(1 for r in rows
                                             if is_checked(r) and r.get('inat_id'))}
    table = io.StringIO()
    writer = csv.DictWriter(table, fieldnames=CSV_FIELDS)
    writer.writeheader()

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_STORED) as zf:   # JPEGs don't shrink
        for row in checked:
            try:
                jpeg = read_photo(row['photo'])
            except (OSError, ValueError):
                summary['missing_photos'] += 1
                continue
            try:
                when = datetime.fromisoformat(row['time'])
            except (TypeError, ValueError):
                when = None
            lat = parse_coordinate(row.get('latitude'), 90)
            lon = parse_coordinate(row.get('longitude'), 180)
            if lat is None or lon is None:
                lat = lon = None
                summary['without_location'] += 1

            name = photo_name(row)
            zf.writestr(name, add_exif(jpeg, when, lat, lon))
            summary['photos'] += 1
            writer.writerow({
                'file': name,
                'marpy_id': row['id'],
                'time': row.get('time', ''),
                'latitude': '' if lat is None else lat,
                'longitude': '' if lon is None else lon,
                'scientific_name': row.get('scientific_name', ''),
                'common_name': row.get('common_name', ''),
                'score': row.get('score', ''),
                'plant_part': row.get('organ', ''),
                'source': row.get('source', ''),
                'notes': row.get('notes', ''),
                'kind': row.get('kind') or 'plant',
            })

        zf.writestr(CSV_NAME, table.getvalue())
        if summary['without_location']:
            note = (f"{summary['without_location']} photo(s) have no location: set it on "
                    "the map for those cards before submitting.")
        else:
            note = 'Check the pin on the map looks right.'
        zf.writestr('HOW_TO_UPLOAD.txt', HOW_TO_UPLOAD.format(location_note=note))
    return buffer.getvalue(), summary
