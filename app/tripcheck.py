"""Collects new trips on a schedule. Manufacturers only list the last few, so they must be saved as they come."""
import json, os, threading, time

import photos

DEFAULT_HOURS = 3


def load(folder):
    try:
        with open(os.path.join(folder, 'tripcheck.json')) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {'hours': DEFAULT_HOURS, 'last': 0}


def save(folder, state):
    with open(os.path.join(folder, 'tripcheck.json'), 'w') as f:
        json.dump(state, f)


def set_hours(folder, value):
    hours = int(value)
    if hours not in (0, 1, 2, 3, 4, 6, 12, 24):
        raise RuntimeError('Choose one of the listed intervals')
    save(folder, dict(load(folder), hours=hours))
    return {'ok': 'Trip checks turned off' if not hours else 'Checking for new trips every %d hour(s)' % hours}


def tick(folder, fetch, now=None):
    now = time.time() if now is None else now
    state = load(folder)
    if not state['hours'] or now - state.get('last', 0) < state['hours'] * 3600:
        return
    save(folder, dict(state, last=now))  # first, so a failure waits for the next interval instead of retrying
    try:
        fetch()
    except Exception as e:
        print('trip check failed:', str(e)[:200], flush=True)


def start(folder, fetch):
    def loop():
        while True:
            time.sleep(60)
            tick(folder, fetch)
            photos.prune(folder)  # expired photos go even if nobody opens the page
    threading.Thread(target=loop, daemon=True).start()
