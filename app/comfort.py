"""On-demand comfort: start the climate with settings chosen for the weather right now.

Uses the same temperature bands, seat levels and checks as the scheduled starts (schedule.py), but on request.
The driver is always counted as in the car. Other seats only get heat or cooling when marked occupied, and the
rear seats only ever heat. Adults can be named with a comfort preference (cooler, neutral or warmer): the driver's
sets the cabin temperature and the bands for their seat, the front passenger's the bands for theirs.
"""
import datetime as dt, re, threading, time

import car, schedule

SOURCE = 'Comfort button'
SEATS = ('fr', 'rl', 'rr')
NAMES = {'fr': 'front passenger', 'rl': 'rear left', 'rr': 'rear right'}
PREFS = ('cooler', 'neutral', 'warmer')
GUARD = threading.Lock()
LAST = {'at': 0.0}


def shift(pref, unit):
    """Degrees the weather is treated as warmer (cooler preference) or colder (warmer preference)."""
    return {'cooler': 1, 'neutral': 0, 'warmer': -1}[pref] * (5 if unit == 'F' else 3)


def adults():
    d = car.read_json('adults.json', {})
    return d if d.get('adults') else {'adults': [], 'driver': ''}


def set_adults(q):
    d = adults()
    raw = q.get('adults')
    if raw is not None:
        out = []
        for a in raw[:4]:
            name = re.sub(r'[^\w .-]', '', str(a.get('name', ''))).strip()[:20]
            if name and name.lower() not in [x['name'].lower() for x in out]:
                out.append({'name': name, 'pref': a.get('pref') if a.get('pref') in PREFS else 'neutral'})
        d['adults'] = out
    names = [a['name'] for a in d['adults']]
    cur, want = str(q.get('from') or d.get('driver') or ''), str(q.get('driver') or '')
    if want == 'next' and names:
        d['driver'] = names[(names.index(cur) + 1) % len(names)] if cur in names else names[0]
    elif want in names:
        d['driver'] = want
    elif d.get('driver') not in names:
        d['driver'] = names[0] if names else ''
    car.write_json('adults.json', d)
    return {'adults': d['adults'], 'driver': d['driver']}


def household():
    d = adults()
    return ', '.join('%s: %s' % (a['name'], a['pref']) for a in d['adults']) + (' (driver %s)' % d['driver'] if d['adults'] else '')


def adult_set(q):
    """Per-slot edit for forms: n1..n4 = name (blank keeps, '-' removes), p1..p4 = cooler/neutral/warmer/keep."""
    cur = [dict(a) for a in adults()['adults']]
    for i in range(4):
        n = re.sub(r'[^\w .-]', '', str(q.get('n%d' % (i + 1)) or '')).strip()[:20]
        pref = str(q.get('p%d' % (i + 1)) or 'keep')
        if i < len(cur):
            if n == '-':
                cur[i] = None
                continue
            if n:
                cur[i]['name'] = n
            if pref in PREFS:
                cur[i]['pref'] = pref
        elif n and n != '-':
            cur.append({'name': n, 'pref': pref if pref in PREFS else 'neutral'})
    return set_adults({'adults': [a for a in cur if a]})


def passenger_next(q):
    d = adults()
    ring = ['No'] + [a['name'] for a in d['adults'] if a['name'] != str(q.get('driver') or d['driver'])]
    cur = str(q.get('from') or 'No')
    return {'passenger': ring[(ring.index(cur) + 1) % len(ring)] if cur in ring else ring[0]}


def person(name):
    for a in adults()['adults']:
        if a['name'] == name:
            return a
    return None


def driver_of(q):
    return person(str(q.get('driver') or '')) or person(adults()['driver']) or {'name': 'Driver', 'pref': 'neutral'}


def passenger_of(q, drv):
    for v in (q.get('passenger'), q.get('occ_fr')):
        p = person(str(v or ''))
        if p and p['name'] != drv['name']:
            return p
    return None


def flag(v):
    return str(v).strip().lower() not in ('', '0', 'false', 'off', 'no', 'n', 'none', '-')


def seats_from(q):
    if q.get('occ') is not None:
        occ = q['occ'] if isinstance(q['occ'], list) else str(q['occ']).split(',')
        return [k for k in SEATS if k in [str(x).strip() for x in occ]]
    saved = car.read_json('comfort.json', {}).get('occ', [])
    if any('occ_' + k in q for k in SEATS):
        return [k for k in SEATS if flag(q.get('occ_' + k))]
    return [k for k in SEATS if k in saved]


def minutes_from(q):
    try:
        m = int(float(q.get('minutes') or car.read_json('comfort.json', {}).get('minutes') or 10))
    except (TypeError, ValueError):
        raise ValueError('Minutes must be a number')
    return max(1, min(m, car.max_minutes()))


def plan(q):
    c = schedule.config()
    if c['lat'] is None or c['lon'] is None:
        raise ValueError('Set your location in the schedule settings first')
    occ, mins = seats_from(q), minutes_from(q)
    drv = driver_of(q)
    sh = shift(drv['pref'], c['unit'])
    for k in ('cold_temp', 'cool_temp', 'warm_temp', 'hot_temp', 'mild_temp'):
        c[k] -= ((sh > 0) - (sh < 0)) * (2 if c['unit'] == 'F' else 1)
    left, right = 'rl' in occ, 'rr' in occ
    c.update(passenger='fr' in occ, rear='both' if left and right else 'left' if left else 'right' if right else 'none',
             mild='run', minutes=mins)
    real = schedule.weather_at(dt.datetime.now(), c)
    if not real:
        raise ValueError('No forecast for right now')
    moved = lambda s: dict(real, **{k: real[k] + s for k in ('temp', 'feels', 'dew') if real.get(k) is not None})
    req, summary = schedule.decide(c, moved(sh))
    pas = passenger_of(q, drv) if 'fr' in occ else None
    if pas:
        lvl = (schedule.decide(c, moved(shift(pas['pref'], c['unit'])))[0] or {}).get('fl')
        if lvl:
            req['fr'] = lvl
        else:
            req.pop('fr', None)
        n = req.get('fr')
        lab = ('heat ' if n >= 6 else 'cool ') + ('low', 'medium', 'high')[(n - 6) if n >= 6 else (n - 3)] if n else ''
        summary = re.sub(r', passenger seat (heat|cool) \w+', '', summary)
        if lab:
            summary = re.sub(r'( for \d+ min)', ', passenger seat %s\\1' % lab, summary, 1)
    feels = real['feels'] if real.get('feels') is not None else real['temp']
    summary = re.sub(r'\([^)]*\)', '(%d°%s, feels %d°%s)' % (round(real['temp']), c['unit'], round(feels), c['unit']), summary, 1)
    who = ', '.join(['driver'] + [NAMES[k] + (' (%s)' % pas['name'] if k == 'fr' and pas else '') for k in occ])
    note = ' Driver: %s (%s).' % (drv['name'], drv['pref']) if adults()['adults'] else ''
    req['minutes'] = mins
    return occ, mins, req, '%s.%s Occupied: %s.' % (summary, note, who)


def preview(q):
    occ, mins, req, text = plan(q)
    return {'summary': text, 'occupied': ','.join(occ), 'minutes': mins, 'household': household()}


def start(q):
    if not GUARD.acquire(blocking=False):
        raise ValueError('A comfort start is already in progress')
    try:
        if time.time() - LAST['at'] < 90:
            raise ValueError('Comfort was just started. Wait a minute and check the car before sending again.')
        c = schedule.config()
        if not schedule.engine_ok(c):
            raise ValueError('Not started: acknowledge the enclosed-space warning in the schedule settings first')
        reason = schedule.busy()
        if reason:
            raise ValueError('Not started: ' + reason)
        occ, mins, req, text = plan(q)
        s = car.do('status', {'_source': SOURCE})
        if str(s.get('engine_is_running')) == 'True':
            raise ValueError('Not started: the car is on or being driven')
        if str(s.get('air_control_is_on')) == 'True':
            raise ValueError('Not started: climate is already on')
        batt, plugged = str(s.get('ev_battery_percentage', '')), str(s.get('ev_battery_is_plugged_in', ''))
        if batt.isdigit() and int(batt) < c['min_battery'] and plugged not in ('True', '1', '2'):
            raise ValueError('Not started: battery at %s%% and unplugged' % batt)
        if mins > car.run_max():
            import dogmode
            dogmode.start_long(dict(req, _source=SOURCE))
        else:
            car.do('climate', dict(req, _source=SOURCE))
        LAST['at'] = time.time()
        car.write_json('comfort.json', {'occ': occ, 'minutes': mins})
        label = 'on-demand ' + dt.datetime.now().strftime('%Y-%m-%d %H:%M')
        schedule.finish(label, 'Sent. ' + text)
        threading.Thread(target=verify, args=(label, text), daemon=True).start()
        return {'started': True, 'summary': text, 'minutes': mins}
    finally:
        GUARD.release()


def verify(label, text):
    try:
        for _ in range(2):
            time.sleep(40)
            if str(car.do('status', {'_source': SOURCE}).get('air_control_is_on')) == 'True':
                return schedule.finish(label, 'Started. ' + text)
        schedule.finish(label, 'Sent, but climate did not show as on. ' + text,
                        'comfort start was sent but the car did not show it on. Check the car.', True)
    except Exception as e:
        schedule.finish(label, 'Check failed: %s' % str(e)[:160])


def handle(action, q):
    if action == 'comfort_state':
        return dict(set_adults({}), occ=','.join(seats_from({})), minutes=minutes_from({}))
    if action == 'comfort_preview':
        return preview(q)
    if action == 'comfort_start':
        return start(q)
    if action == 'comfort_adult_set':
        return adult_set(q)
    if action == 'comfort_passenger_next':
        return passenger_next(q)
    if action in ('comfort_adults', 'comfort_driver'):
        return set_adults(q)
    raise ValueError('Unknown comfort action')
