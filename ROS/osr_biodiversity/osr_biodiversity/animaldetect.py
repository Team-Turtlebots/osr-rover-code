"""Client for the Animal Detect API (https://www.animaldetect.com/doc/api/detect).

    results = identify(jpeg_bytes, api_key)
    # [{'scientific_name': 'Vulpes vulpes', 'common_name': 'red fox',
    #   'family': 'Canidae', 'score': 0.91}, ...]

The results look the same as plantnet.identify()'s, so the page and the
observation log treat plants and animals alike.

Animal Detect is made for wildlife camera photos. The first 100 photos each month
are free. It sometimes answers with a group ("canine family") instead of a species.

No ROS imports, so it can be unit-tested without ROS. `requests` is imported
inside identify() so the parsing code can be tested without it.
"""
API_URL = 'https://api.animaldetect.com/v1/detect'
USER_AGENT = 'osr-biodiversity/0.1'       # the API refuses requests without one
NOT_ANIMALS = ('human', 'person', 'vehicle')


class AnimalDetectError(Exception):
    """Identification failed in a way the user should hear about (no internet,
    bad API key, free photos used up). The photo stays 'pending' so it can be retried."""


def scientific_name(taxonomy):
    """The most exact name we have: species, else genus, family, order or class."""
    genus = (taxonomy.get('genus') or '').strip()
    species = (taxonomy.get('species') or '').strip()
    if species:
        # works for both 'vulpes' and 'Vulpes vulpes'
        full = species if ' ' in species else f'{genus} {species}'.strip()
        return full.capitalize()
    for level in ('genus', 'family', 'order', 'class'):
        name = (taxonomy.get(level) or '').strip()
        if name:
            return name.capitalize()
    return ''


def to_match(item):
    """One annotation or candidate -> a match, or None if it isn't a named animal."""
    taxonomy = item.get('taxonomy') or {}
    label = (item.get('label') or '').strip()
    name = scientific_name(taxonomy)
    if not name or label.lower() in NOT_ANIMALS or name.lower().startswith('homo'):
        return None
    return {
        'scientific_name': name,
        'common_name': label,
        'family': (taxonomy.get('family') or '').strip().capitalize(),
        'score': float(item.get('score') or 0.0),
    }


def parse_response(data, limit=3):
    """Turn the JSON reply into a short list of matches, best first.

    A photo can show several animals. One observation is one species, so we use the
    animal the API is most sure about, followed by its other guesses for that animal."""
    found = []
    for annotation in data.get('annotations') or []:
        match = to_match(annotation)
        if match:
            found.append((match, annotation))
    if not found:
        return []
    best, annotation = max(found, key=lambda pair: pair[0]['score'])
    matches = [best]
    for candidate in annotation.get('top_candidates') or []:
        match = to_match(candidate)
        if match and match['scientific_name'] not in [m['scientific_name'] for m in matches]:
            matches.append(match)
    return matches[:limit]


def identify(jpeg_bytes, api_key, country='', timeout=30.0, session=None):
    """Send one photo to Animal Detect. Returns matches (an empty list means 'no match').

    country: e.g. 'USA', so it only suggests animals that live there. Empty = anywhere.
    Raises AnimalDetectError for problems the user can fix or retry later.
    `session` lets tests pass a fake; normally it's the requests module.
    """
    import requests

    fields = {'top_candidate': '3'}
    if country:
        fields['country'] = country
    http = session or requests
    try:
        response = http.post(
            API_URL,
            headers={'Authorization': f'Bearer {api_key}', 'User-Agent': USER_AGENT},
            files={'image': ('photo.jpg', jpeg_bytes, 'image/jpeg')},
            data=fields,
            timeout=timeout,
        )
    except requests.exceptions.RequestException as e:
        raise AnimalDetectError("Couldn't reach Animal Detect. Check the rover has internet. "
                                f'({e.__class__.__name__})') from e

    status = response.status_code
    if status in (401, 403):
        raise AnimalDetectError('Animal Detect rejected the API key. Check the key file on the rover.')
    if status == 402:
        raise AnimalDetectError("Animal Detect's free photos for this month are used up, "
                                'or the key is paused. Check the Animal Detect account.')
    if status == 429:
        raise AnimalDetectError('Too many photos at once for Animal Detect. Wait a minute and try again.')
    if status >= 400:
        raise AnimalDetectError(f'Animal Detect returned an error (HTTP {status}).')
    try:
        return parse_response(response.json())
    except (ValueError, TypeError, AttributeError) as e:
        raise AnimalDetectError("Animal Detect sent a reply the rover couldn't read.") from e
