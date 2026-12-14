"""Saved surround view photos: each capture is kept as the car's JPEG plus its details."""
import base64, datetime, json, os, re, time

KEEP_CHOICES = (0, 7, 30, 90, 180, 365)  # days; 0 keeps everything


def save(folder, shot):
    store = os.path.join(folder, 'photos')
    os.makedirs(store, mode=0o700, exist_ok=True)
    taken = str(shot.captured_at or shot.captured_at_raw or time.strftime('%Y-%m-%d %H:%M:%S'))
    meta = {'id': re.sub(r'\D', '', taken)[:14], 'captured': taken, 'latitude': shot.latitude,
            'longitude': shot.longitude, 'sizes': list(shot.image_sizes or [])}
    for suffix, data in (('.jpg', shot.image_bytes), ('.json', json.dumps(meta).encode())):
        fd = os.open(os.path.join(store, meta['id'] + suffix), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
    prune(folder)
    return meta


def keep_days(folder):
    try:
        with open(os.path.join(folder, 'photo_keep.json')) as f:
            return int(json.load(f)['days'])
    except (OSError, ValueError, KeyError):
        return 0


def set_keep(folder, value):
    days = int(value)
    if days not in KEEP_CHOICES:
        raise RuntimeError('Choose one of the listed lengths')
    with open(os.path.join(folder, 'photo_keep.json'), 'w') as f:
        json.dump({'days': days}, f)
    removed = prune(folder)
    text = 'Keeping photos for %d days' % days if days else 'Keeping photos until you delete them'
    return {'ok': text + (' (%d older removed)' % removed if removed else '')}


def delete(folder, ident):
    if not re.fullmatch(r'\d+', ident):
        raise RuntimeError('No such photo')
    base = os.path.join(folder, 'photos', ident)
    if not os.path.exists(base + '.json'):
        raise RuntimeError('No such photo')
    for suffix in ('.jpg', '.json'):
        if os.path.exists(base + suffix):
            os.remove(base + suffix)
    return {'ok': 'Photo deleted'}


def prune(folder, now=None):
    """Delete photos older than the chosen length; returns how many."""
    days = keep_days(folder)
    if not days:
        return 0
    cutoff = ((now or datetime.datetime.now()) - datetime.timedelta(days=days)).strftime('%Y%m%d%H%M%S')
    old = [p['id'] for p in listing(folder) if p['id'] < cutoff]
    for ident in old:
        delete(folder, ident)
    return len(old)


def listing(folder):
    """Details of every saved photo, newest first."""
    store = os.path.join(folder, 'photos')
    out = []
    for name in sorted(os.listdir(store) if os.path.isdir(store) else [], reverse=True):
        if name.endswith('.json'):
            with open(os.path.join(store, name)) as f:
                out.append(json.load(f))
    return out


def get(folder, ident):
    if not re.fullmatch(r'\d+', ident):
        raise RuntimeError('No such photo')
    base = os.path.join(folder, 'photos', ident)
    if not os.path.exists(base + '.json'):
        raise RuntimeError('No such photo')
    with open(base + '.json') as f:
        meta = json.load(f)
    with open(base + '.jpg', 'rb') as f:
        meta['image'] = base64.b64encode(f.read()).decode()
    return meta
