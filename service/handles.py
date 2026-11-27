import re

import requests

HANDLE_PATTERN = re.compile(r'^[a-z0-9._-]{3,30}$')


def normalize(handle):
    """Return the lowercased handle without a leading '@', or None if it is not a valid handle."""
    if not isinstance(handle, str):
        return None
    value = handle
    if value.startswith('@'):
        value = value[1:]
    value = value.lower()
    if not HANDLE_PATTERN.fullmatch(value) or value.startswith('.') or value.endswith('.'):
        return None
    return value


def check(handle):
    """Hint whether a YouTube handle looks free. A 404 means appears_free, a 200 means taken."""
    normalized = normalize(handle)
    if normalized is None:
        return {'handle': handle if isinstance(handle, str) else '', 'status': 'unknown'}
    try:
        response = requests.get(f'https://www.youtube.com/@{normalized}', timeout=6, allow_redirects=False)
        code = response.status_code
    except Exception:
        return {'handle': normalized, 'status': 'unknown'}
    if code == 404:
        status = 'appears_free'
    elif code == 200:
        status = 'taken'
    else:
        status = 'unknown'
    return {'handle': normalized, 'status': status}
