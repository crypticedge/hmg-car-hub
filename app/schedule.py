"""Scheduled climate starts, driven by a weekly routine and by the calendars you choose.

A routine is a set of weekly runs ("leave at 08:00 on weekdays"). Calendar events can cancel a day, move the
start or the end of the day (and the runs tied to it), or add a run before the event itself. The forecast at
leave time decides the cabin temperature, defrost, heated or cooled seats and the heated steering wheel.

Off until switched on. Gas and hybrid cars also need the enclosed-space warning acknowledged.
"""
import datetime as dt, json, os, re, threading, time, urllib.parse, urllib.request

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

import car, markets, notify

CFG, STATE, LOG, EVENTS = 'schedule.json', 'schedule_state.json', 'schedule_log.jsonl', 'schedule_events.json'
SOURCE = 'Schedule'
DAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']
KINDS = ('ignore', 'off', 'late_start', 'early_end', 'trip')
REAR = ('none', 'left', 'right', 'both')
LOCK = threading.Lock()
WX = {'at': 0, 'key': None, 'data': None}

# suggestions for the event-type picker; the user decides
SUGGEST = [('off', re.compile(r"no school|closed|closure|holiday|vacation|winter break|spring break|"
                              r"thanksgiving|planning day|day off|teacher work", re.I)),
           ('early_end', re.compile(r'early (release|dismissal)|\bERD\b|half day|ends early', re.I)),
           ('late_start', re.compile(r'late start|delayed (start|opening)', re.I))]

BANDS = {
    'F': {'cold_max': 50, 'cool_max': 62, 'warm_min': 78, 'hot_min': 88, 'wheel_max': 55, 'defrost_max': 50,
          'fog_spread': 3, 'cold_temp': 80, 'cool_temp': 76, 'warm_temp': 70, 'hot_temp': 64, 'mild_temp': 72},
    'C': {'cold_max': 10, 'cool_max': 17, 'warm_min': 26, 'hot_min': 31, 'wheel_max': 13, 'defrost_max': 10,
          'fog_spread': 2, 'cold_temp': 26, 'cool_temp': 24, 'warm_temp': 21, 'hot_temp': 18, 'mild_temp': 22},
}

DEFAULTS = {
    'enabled': False, 'gas_ack': False,
    'lat': None, 'lon': None,
    'lead': 20, 'minutes': 10,
    'calendars': [],                      # [{"name": "School", "url": "https://.../calendar.ics"}]
    'rules': [],                          # [{"match": "Early Release", "exact": true, "kind": "early_end", "before": 20}]
    'active_from': '', 'active_to': '',   # optional, e.g. the school year
    'day_start': '', 'day_end': '',       # optional normal hours that late-start and early-end events move
    'runs': [],                           # [{"name": "Drop-off", "leave": "08:00", "days": [1,1,1,1,1,0,0],
                                          #   "anchor": "start", "rear": true}]
    'trip_rear': False,                   # rear seat heat for runs before calendar events
    'mild': 'skip',
    'heat_cold': 8, 'heat_cool': 6, 'cool_warm': 4, 'cool_hot': 5,
    'passenger': False, 'rear': 'none', 'rear_level': 6,
    'min_battery': 25, 'notify_start': True, 'notify_skip': False,
    'skip_dates': [],
}


# ---------------------------------------------------------------- settings

def unit():
    return markets.get(car.config())['unit']


def config():
    c = dict(DEFAULTS)
    saved = car.read_json(CFG, {})
    u = unit()
    bands = dict(BANDS[u])
    if saved.get('unit') == u:
        bands.update({k: saved[k] for k in BANDS[u] if k in saved})
    c.update({k: v for k, v in saved.items() if k in DEFAULTS})
    c.update(bands, unit=u)
    return c


def hhmm(value, blank=False):
    value = str(value or '').strip()
    if blank and not value:
        return ''
    m = re.fullmatch(r'(\d{1,2}):(\d{2})', value)
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ValueError('Times look like 07:30 or 15:20')
    return '%02d:%s' % (int(m.group(1)), m.group(2))


def date_or_blank(value):
    value = str(value or '').strip()
    return dt.date.fromisoformat(value).isoformat() if value else ''


def number(q, key, low, high, kind=int):
    n = kind(q[key])
    if not low <= n <= high:
        raise ValueError('%s must be %s to %s' % (key.replace('_', ' '), low, high))
    return n


def engine_ok(c):
    engine = str(car.read_json('last.json', {}).get('engine_type', '')).upper()
    return engine.endswith('EV') or c['gas_ack']


def save(q):
    c = config()
    m = markets.get(car.config())
    for k in ('lead',):
        if k in q:
            c[k] = number(q, k, 0, 90)
    if 'minutes' in q:
        c['minutes'] = number(q, 'minutes', 1, 30)
    for k in ('cold_max', 'cool_max', 'warm_min', 'hot_min', 'wheel_max', 'defrost_max'):
        if k in q:
            c[k] = number(q, k, -40, 130, float)
    if 'fog_spread' in q:
        c['fog_spread'] = number(q, 'fog_spread', 0, 15, float)
    for k in ('cold_temp', 'cool_temp', 'warm_temp', 'hot_temp', 'mild_temp'):
        if k in q:
            c[k] = number(q, k, m['min'], m['max'], float)
    for k, allowed in (('heat_cold', (0, 6, 7, 8)), ('heat_cool', (0, 6, 7, 8)), ('cool_warm', (0, 3, 4, 5)),
                       ('cool_hot', (0, 3, 4, 5)), ('rear_level', (6, 7, 8))):
        if k in q:
            if int(q[k]) not in allowed:
                raise ValueError('%s must be one of %s' % (k.replace('_', ' '), allowed))
            c[k] = int(q[k])
    if 'min_battery' in q:
        c['min_battery'] = number(q, 'min_battery', 0, 90)
    for k in ('enabled', 'gas_ack', 'passenger', 'trip_rear', 'notify_start', 'notify_skip'):
        if k in q:
            c[k] = bool(q[k])
    if 'mild' in q:
        if q['mild'] not in ('skip', 'run'):
            raise ValueError('Mild weather is skip or run')
        c['mild'] = q['mild']
    if 'rear' in q:
        if q['rear'] not in REAR:
            raise ValueError('Rear seat heat is none, left, right or both')
        c['rear'] = q['rear']
    for k in ('day_start', 'day_end'):
        if k in q:
            c[k] = hhmm(q[k], blank=True)
    for k in ('active_from', 'active_to'):
        if k in q:
            c[k] = date_or_blank(q[k])
    if 'lat' in q or 'lon' in q:
        if str(q.get('lat', '')).strip() == '' and str(q.get('lon', '')).strip() == '':
            c['lat'] = c['lon'] = None
        else:
            c['lat'], c['lon'] = number(q, 'lat', -90, 90, float), number(q, 'lon', -180, 180, float)
    if 'calendars' in q:
        cals = []
        for cal in q['calendars'][:10]:
            url = str(cal.get('url', '')).strip().replace('webcal://', 'https://', 1)
            if not url:
                continue
            if not url.startswith(('https://', 'http://')):
                raise ValueError('Calendar links start with https:// (or webcal://)')
            cals.append({'name': str(cal.get('name') or 'Calendar')[:40], 'url': url})
        c['calendars'] = cals
    if 'rules' in q:
        rules = []
        for r in q['rules'][:200]:
            match = str(r.get('match', '')).strip()[:120]
            if not match or r.get('kind') not in KINDS or r['kind'] == 'ignore':
                continue
            rules.append({'match': match, 'exact': bool(r.get('exact', True)), 'kind': r['kind'],
                          'before': max(0, min(int(r.get('before') or 0), 240))})
        c['rules'] = rules
    if 'runs' in q:
        runs = []
        for r in q['runs'][:12]:
            days = [bool(x) for x in (list(r.get('days') or []) + [False] * 7)[:7]]
            anchor = r.get('anchor') or ''
            if anchor not in ('', 'start', 'end'):
                raise ValueError('A run follows the day start, the day end or neither')
            runs.append({'name': str(r.get('name') or 'Run %d' % (len(runs) + 1))[:30], 'leave': hhmm(r.get('leave')),
                         'days': days, 'anchor': anchor, 'rear': bool(r.get('rear'))})
        names = [r['name'].lower() for r in runs]
        if len(set(names)) != len(names):
            raise ValueError('Give each run its own name')
        c['runs'] = runs
    if not c['cold_max'] < c['cool_max'] < c['warm_min'] < c['hot_min']:
        raise ValueError('Bands must go cold < cool < warm < hot')
    if c['active_from'] and c['active_to'] and c['active_from'] > c['active_to']:
        raise ValueError('The active period ends before it starts')
    if any(r['anchor'] == 'start' for r in c['runs']) and not c['day_start']:
        raise ValueError('Set the normal day start for runs that follow it')
    if any(r['anchor'] == 'end' for r in c['runs']) and not c['day_end']:
        raise ValueError('Set the normal day end for runs that follow it')
    if c['enabled']:
        if c['lat'] is None:
            raise ValueError('Set the location for the weather forecast first')
        if not engine_ok(c):
            raise ValueError('This car is not electric (or has not been read yet). Acknowledge the enclosed-space '
                             'warning before turning scheduled starts on.')
    car.write_json(CFG, c)
    return c


def skip(date, on=True):
    c = config()
    date = dt.date.fromisoformat(str(date).strip()).isoformat()
    days = set(c['skip_dates'])
    days.add(date) if on else days.discard(date)
    keep = (dt.date.today() - dt.timedelta(days=30)).isoformat()
    c['skip_dates'] = sorted(d for d in days if d >= keep)
    car.write_json(CFG, c)
    return c


# ---------------------------------------------------------------- calendars

WINDOWS_ZONES = {
    'Eastern Standard Time': 'America/New_York', 'Central Standard Time': 'America/Chicago',
    'Mountain Standard Time': 'America/Denver', 'US Mountain Standard Time': 'America/Phoenix',
    'Pacific Standard Time': 'America/Los_Angeles', 'Alaskan Standard Time': 'America/Anchorage',
    'Hawaiian Standard Time': 'Pacific/Honolulu', 'Atlantic Standard Time': 'America/Halifax',
    'GMT Standard Time': 'Europe/London', 'W. Europe Standard Time': 'Europe/Berlin',
    'Romance Standard Time': 'Europe/Paris', 'Central Europe Standard Time': 'Europe/Budapest',
    'AUS Eastern Standard Time': 'Australia/Sydney', 'E. Australia Standard Time': 'Australia/Brisbane',
    'New Zealand Standard Time': 'Pacific/Auckland', 'India Standard Time': 'Asia/Kolkata',
    'Korea Standard Time': 'Asia/Seoul', 'China Standard Time': 'Asia/Shanghai',
    'E. South America Standard Time': 'America/Sao_Paulo', 'UTC': 'UTC',
}


def zone(name):
    if not ZoneInfo or not name:
        return None
    name = name.strip('"')
    for candidate in (name, WINDOWS_ZONES.get(name)):
        if candidate:
            try:
                return ZoneInfo(candidate)
            except Exception:
                pass
    return None


def when(params, value):
    """A DTSTART-style value as a local naive datetime, or a date for all-day values."""
    value = value.strip()
    if 'VALUE=DATE' in params.upper() and 'DATE-TIME' not in params.upper() or len(value) == 8:
        return dt.date(int(value[:4]), int(value[4:6]), int(value[6:8]))
    stamp = dt.datetime.strptime(value[:15], '%Y%m%dT%H%M%S')
    if value.endswith('Z'):
        return stamp.replace(tzinfo=dt.timezone.utc).astimezone().replace(tzinfo=None)
    tz = zone((re.search(r'TZID=([^;:]+)', params) or [None, None])[1])
    return stamp.replace(tzinfo=tz).astimezone().replace(tzinfo=None) if tz else stamp


def unfold(text):
    return re.sub(r'\r?\n[ \t]', '', text).splitlines()


def parse(text):
    """Events as dicts: title, start, end (datetime or date), all_day, rrule, exdates, uid, recurrence_id."""
    events, cur = [], None
    for line in unfold(text):
        if line == 'BEGIN:VEVENT':
            cur = {'exdates': set()}
        elif line == 'END:VEVENT' and cur is not None:
            if 'start' in cur and cur.get('title'):
                cur['all_day'] = not isinstance(cur['start'], dt.datetime)
                if 'end' not in cur:
                    cur['end'] = cur['start'] + (dt.timedelta(days=1) if cur['all_day'] else dt.timedelta(0))
                events.append(cur)
            cur = None
        elif cur is not None and ':' in line:
            key, value = line.split(':', 1)
            name = key.split(';')[0].upper()
            try:
                if name == 'SUMMARY':
                    cur['title'] = value.replace('\\,', ',').replace('\\;', ';').replace('\\n', ' ').strip()
                elif name == 'DTSTART':
                    cur['start'] = when(key, value)
                elif name == 'DTEND':
                    cur['end'] = when(key, value)
                elif name == 'RRULE':
                    cur['rrule'] = dict(p.split('=', 1) for p in value.split(';') if '=' in p)
                elif name == 'EXDATE':
                    for v in value.split(','):
                        x = when(key, v)
                        cur['exdates'].add(x if isinstance(x, dt.date) and not isinstance(x, dt.datetime) else x.date())
                elif name == 'UID':
                    cur['uid'] = value
                elif name == 'RECURRENCE-ID':
                    x = when(key, value)
                    cur['recurrence_id'] = x if not isinstance(x, dt.datetime) else x.date()
            except (ValueError, IndexError):
                pass
    return events


BYDAY = {'MO': 0, 'TU': 1, 'WE': 2, 'TH': 3, 'FR': 4, 'SA': 5, 'SU': 6}


def occurrences(ev, first, last):
    """Dates (first..last) the event starts on. Daily and weekly repeats are expanded; others count once."""
    start = ev['start'] if not isinstance(ev['start'], dt.datetime) else ev['start'].date()
    rule = ev.get('rrule')
    if not rule or rule.get('FREQ') not in ('DAILY', 'WEEKLY'):
        return [start] if first <= start <= last else []
    interval = max(1, int(rule.get('INTERVAL', 1)))
    until = rule.get('UNTIL')
    until = dt.date(int(until[:4]), int(until[4:6]), int(until[6:8])) if until else last
    count = int(rule['COUNT']) if rule.get('COUNT') else None
    days = sorted(BYDAY[d[-2:]] for d in rule.get('BYDAY', '').split(',') if d[-2:] in BYDAY) or [start.weekday()]
    out, n, d = [], 0, start
    while d <= min(until, last) and (count is None or n < count):
        if rule['FREQ'] == 'DAILY':
            hit = (d - start).days % interval == 0
        else:
            week = (d - (start - dt.timedelta(days=start.weekday()))).days // 7
            hit = week % interval == 0 and d.weekday() in days
        if hit:
            n += 1
            if d >= first and d not in ev['exdates']:
                out.append(d)
        d += dt.timedelta(days=1)
    return out


def refresh():
    """Fetch every calendar and keep the next 120 days of events."""
    c = config()
    today = dt.date.today()
    first, last = today - dt.timedelta(days=1), today + dt.timedelta(days=120)
    out, errors = [], []
    for cal in c['calendars']:
        try:
            req = urllib.request.Request(cal['url'], headers={'User-Agent': 'hmg-car-hub'})
            with urllib.request.urlopen(req, timeout=30) as r:
                text = r.read(5_000_000).decode('utf-8', 'replace')
            events = parse(text)
        except Exception as e:
            errors.append('%s: %s' % (cal['name'], str(e)[:120]))
            continue
        moved = {(e.get('uid'), e['recurrence_id']) for e in events if e.get('recurrence_id')}
        for e in events:
            length = e['end'] - e['start']
            for d in occurrences(e, first, last):
                if not e.get('recurrence_id') and (e.get('uid'), d) in moved:
                    continue  # this repeat was moved; the moved copy is its own event
                row = {'calendar': cal['name'], 'title': e['title'], 'date': d.isoformat(), 'all_day': e['all_day']}
                if e['all_day']:
                    row['last'] = (d + max(length, dt.timedelta(days=1)) - dt.timedelta(days=1)).isoformat()
                else:
                    s = dt.datetime.combine(d, e['start'].time())
                    row['time'] = s.strftime('%H:%M')
                    row['end'] = (s + length).strftime('%H:%M')
                out.append(row)
    data = {'fetched': time.strftime('%Y-%m-%d %H:%M'), 'events': out, 'errors': errors}
    car.write_json(EVENTS, data)
    return data


def event_types(data=None):
    """Distinct titles for the picker, with the rule that currently applies."""
    data = data or car.read_json(EVENTS, {'events': []})
    rules = config()['rules']
    seen = {}
    for e in data['events']:
        t = seen.setdefault(e['title'].lower(), {'title': e['title'], 'calendar': e['calendar'], 'count': 0,
                                                 'next': e['date'], 'timed': False})
        t['count'] += 1
        t['next'] = min(t['next'], e['date'])
        t['timed'] = t['timed'] or not e['all_day']
    for t in seen.values():
        rule = match(t['title'], rules)
        t['kind'] = rule['kind'] if rule else 'ignore'
        t['before'] = rule['before'] if rule else 0
        t['suggest'] = next((k for k, rx in SUGGEST if rx.search(t['title'])), 'ignore')
    return sorted(seen.values(), key=lambda t: (t['next'], t['title']))


def match(title, rules):
    low = title.lower()
    for r in rules:
        m = r['match'].lower()
        if (low == m) if r['exact'] else (m in low):
            return r
    return None


# ---------------------------------------------------------------- planning

def minutes(hm):
    h, m = map(int, hm.split(':'))
    return h * 60 + m


def clock(n):
    return '%02d:%02d' % divmod(int(n) % 1440, 60)


def day_plan(d, c, events):
    """Runs for date d as (name, leave datetime, rear seat heat, note), or ([], reason)."""
    iso = d.isoformat()
    if (c['active_from'] and iso < c['active_from']) or (c['active_to'] and iso > c['active_to']):
        return [], 'Outside the active period'
    if iso in c['skip_dates']:
        return [], 'Skipped by you'
    todays = [e for e in events if e['date'] <= iso <= e.get('last', e['date'])]
    hits = [(e, match(e['title'], c['rules'])) for e in todays]
    hits = [(e, r) for e, r in hits if r]
    off = [e for e, r in hits if r['kind'] == 'off']
    if off:
        return [], 'Day off: ' + off[0]['title']
    start = minutes(c['day_start']) if c['day_start'] else None
    end = minutes(c['day_end']) if c['day_end'] else None
    notes = []
    for e, r in hits:
        if r['kind'] == 'late_start' and e.get('time') and start is not None:
            start = minutes(e['time'])
            notes.append('%s, starts %s' % (e['title'], e['time']))
        if r['kind'] == 'early_end' and e.get('time') and end is not None:
            end = minutes(e['time'])
            notes.append('%s, ends %s' % (e['title'], e['time']))
    runs = []
    for run in c['runs']:
        if not run['days'][d.weekday()]:
            continue
        leave = minutes(run['leave'])
        if run['anchor'] == 'start' and start is not None:
            leave += start - minutes(c['day_start'])
        elif run['anchor'] == 'end' and end is not None:
            leave += end - minutes(c['day_end'])
        runs.append((run['name'], leave, run['rear']))
    for e, r in hits:
        if r['kind'] == 'trip' and e.get('time') and e['date'] == iso:
            runs.append((e['title'][:40], minutes(e['time']) - r['before'], c['trip_rear']))
    base = dt.datetime.combine(d, dt.time())
    out = [(name, base + dt.timedelta(minutes=leave), rear, '; '.join(notes)) for name, leave, rear in runs]
    return sorted(out, key=lambda x: x[1]), '' if out else 'Nothing scheduled'


# ---------------------------------------------------------------- weather and settings

def forecast(c):
    key = (c['lat'], c['lon'], c['unit'])
    if WX['data'] and WX['key'] == key and time.time() - WX['at'] < 1800:
        return WX['data']
    q = urllib.parse.urlencode({'latitude': c['lat'], 'longitude': c['lon'], 'forecast_days': 3, 'timezone': 'auto',
                                'hourly': 'temperature_2m,apparent_temperature,dew_point_2m',
                                'temperature_unit': 'fahrenheit' if c['unit'] == 'F' else 'celsius'})
    with urllib.request.urlopen('https://api.open-meteo.com/v1/forecast?' + q, timeout=20) as r:
        data = json.load(r)
    WX.update(at=time.time(), key=key, data=data)
    return data


def weather_at(moment, c):
    h = forecast(c)['hourly']
    times = [dt.datetime.fromisoformat(t) for t in h['time']]
    if not times or moment < times[0] - dt.timedelta(hours=1) or moment > times[-1]:
        return None
    i = min(range(len(times)), key=lambda j: abs((times[j] - moment).total_seconds()))
    pick = lambda k: h.get(k, [None] * len(times))[i]
    return {'temp': pick('temperature_2m'), 'feels': pick('apparent_temperature'), 'dew': pick('dew_point_2m')}


def decide(c, w, rear=True):
    """(climate request, summary), or (None, reason) to leave the car off."""
    t, feels, dew = w['temp'], w.get('feels'), w.get('dew')
    if t is None:
        raise ValueError('No temperature in the forecast')
    feels = t if feels is None else feels
    fog = dew is not None and t - dew <= c['fog_spread']
    clamp = lambda v: markets.temperature(car.config(), v)
    q = {'minutes': min(c['minutes'], car.run_max()), 'air': 1}
    if t <= c['cool_max']:
        band = 'cold' if t <= c['cold_max'] else 'cool'
        level = c['heat_' + band]
        q.update(temp=clamp(c[band + '_temp']), fl=level)
        if c['passenger']:
            q['fr'] = level
        if rear and c['rear'] in ('left', 'both'):
            q['rl'] = c['rear_level']
        if rear and c['rear'] in ('right', 'both'):
            q['rr'] = c['rear_level']
        if t <= c['wheel_max']:
            q['wheel'] = 1
        if t <= c['defrost_max'] or fog:
            q['defrost'] = 1
    elif feels >= c['warm_min']:
        band = 'hot' if feels >= c['hot_min'] else 'warm'
        level = c['cool_' + band]
        q.update(temp=clamp(c[band + '_temp']), fl=level)
        if c['passenger']:
            q['fr'] = level
        if fog:
            q['defrost'] = 1
    else:
        band = 'mild'
        if fog:
            q.update(temp=clamp(c['mild_temp']), defrost=1)
            band = 'mild, windshield fog likely'
        elif c['mild'] == 'run':
            q.update(temp=clamp(c['mild_temp']))
        else:
            return None, 'Mild (%s°%s, feels %s°%s): car left off' % (round(t), c['unit'], round(feels), c['unit'])
    q = {k: v for k, v in q.items() if v not in (0, None)}
    return q, describe(q, band, t, feels, c['unit'])


def describe(q, band, t, feels, u):
    seat = lambda n: ('heat ' if n >= 6 else 'cool ') + ('low', 'medium', 'high')[(n - 6) if n >= 6 else (n - 3)]
    parts = ['%s°%s' % (q['temp'], u)]
    parts += [x for k, x in (('defrost', 'defrost'), ('wheel', 'heated wheel')) if q.get(k)]
    names = {'fl': 'driver', 'fr': 'passenger', 'rl': 'rear left', 'rr': 'rear right'}
    parts += ['%s seat %s' % (names[k], seat(q[k])) for k in names if q.get(k)]
    return '%s (%s°%s, feels %s°%s): %s for %d min' % (band.capitalize(), round(t), u, round(feels), u,
                                                      ', '.join(parts), q['minutes'])


# ---------------------------------------------------------------- running

def plan(days=14):
    c = config()
    events = car.read_json(EVENTS, {'events': []})['events']
    state = car.read_json(STATE, {})
    now = dt.datetime.now()
    out = []
    for i in range(days):
        d = dt.date.today() + dt.timedelta(days=i)
        runs, why = day_plan(d, c, events)
        if not runs:
            if why not in ('Nothing scheduled',):
                out.append({'date': d.isoformat(), 'day': d.strftime('%a'), 'run': '', 'leave': '', 'start': '',
                            'plan': why})
            continue
        for name, leave, rear, note in runs:
            start = leave - dt.timedelta(minutes=c['lead'])
            key = '%s %s' % (d.isoformat(), name)
            row = {'date': d.isoformat(), 'day': d.strftime('%a'), 'run': name, 'note': note,
                   'leave': leave.strftime('%H:%M'), 'start': start.strftime('%H:%M')}
            if key in state:
                row['plan'] = state[key]
            elif start < now:
                row['plan'] = 'Passed'
            elif not c['enabled']:
                row['plan'] = 'Scheduled starts are switched off'
            elif c['lat'] is None:
                row['plan'] = 'Set a location for the forecast'
            else:
                try:
                    w = weather_at(leave, c)
                    row['plan'] = decide(c, w, rear)[1] if w else 'Forecast not out yet'
                except Exception as e:
                    row['plan'] = 'Forecast unavailable: %s' % str(e)[:80]
            out.append(row)
    return out


def finish(key, text, alert=None, urgent=False):
    with LOCK:
        state = car.read_json(STATE, {})
        state[key] = text
        car.write_json(STATE, state)
    car.append_line(LOG, {'ts': car.stamp(), 'run': key, 'result': text})
    if alert:
        notify.send('Scheduled start: ' + alert, urgent)


def busy():
    try:
        import dogmode
        if dogmode.running():
            return 'dog mode or a long run is active'
    except Exception:
        pass
    return None


def execute(key, name, leave, rear, c, do=None, wait=time.sleep):
    do = do or (lambda a, q: car.do(a, dict(q, _source=SOURCE)))
    label = '%s (leave %s)' % (name, leave.strftime('%H:%M'))
    try:
        if not engine_ok(c):
            return finish(key, 'Not started: enclosed-space warning not acknowledged',
                          'not started for %s: acknowledge the enclosed-space warning first.' % label, True)
        reason = busy()
        if reason:
            return finish(key, 'Not started: ' + reason, 'not started for %s because %s.' % (label, reason))
        w = weather_at(leave, c)
        if not w:
            return finish(key, 'Not started: no forecast', 'no forecast for %s, car not started.' % label, True)
        q, summary = decide(c, w, rear)
        if not q:
            return finish(key, summary, ('%s: %s' % (label, summary)) if c['notify_skip'] else None)
        s = do('status', {})
        if str(s.get('engine_is_running')) == 'True':
            return finish(key, 'Not started: the car is on or being driven')
        if str(s.get('air_control_is_on')) == 'True':
            return finish(key, 'Not started: climate was already on')
        batt, plugged = str(s.get('ev_battery_percentage', '')), str(s.get('ev_battery_is_plugged_in', ''))
        if batt.isdigit() and int(batt) < c['min_battery'] and plugged not in ('True', '1', '2'):
            return finish(key, 'Not started: battery at %s%%' % batt,
                          'battery is at %s%% and unplugged, car not started for %s.' % (batt, label), True)
        do('climate', q)
        for _ in range(2):
            wait(40)
            if str(do('status', {}).get('air_control_is_on')) == 'True':
                return finish(key, 'Started. ' + summary,
                              ('car started for %s. %s' % (label, summary)) if c['notify_start'] else None)
        return finish(key, 'Sent, but climate did not show as on. ' + summary,
                      'climate was sent for %s but the car did not show it on. Check the car.' % label, True)
    except Exception as e:
        finish(key, 'Failed: %s' % str(e)[:160], 'starting the car for %s failed: %s' % (label, str(e)[:120]), True)


def tick(now=None, launch=None):
    """Start any run that is due. Each run starts once; a restart within 10 minutes still catches it."""
    c = config()
    if not c['enabled']:
        return
    now = now or dt.datetime.now()
    events = car.read_json(EVENTS, {'events': []})['events']
    runs, _ = day_plan(now.date(), c, events)
    for name, leave, rear, _ in runs:
        start = leave - dt.timedelta(minutes=c['lead'])
        key = '%s %s' % (now.date().isoformat(), name)
        if start <= now < start + dt.timedelta(minutes=10):
            with LOCK:
                state = car.read_json(STATE, {})
                if key in state:
                    continue
                state[key] = 'Starting'
                cutoff = (now.date() - dt.timedelta(days=60)).isoformat()
                car.write_json(STATE, {k: v for k, v in state.items() if k[:10] >= cutoff})
            (launch or (lambda *a: threading.Thread(target=execute, args=a, daemon=True).start()))(
                key, name, leave, rear, c)


def loop():
    last = 0
    while True:
        if time.time() - last > 6 * 3600 and config()['calendars']:
            try:
                refresh()
                last = time.time()
            except Exception as e:
                print('calendar refresh failed:', e, flush=True)
                last = time.time() - 5 * 3600
        try:
            tick()
        except Exception as e:
            print('schedule check failed:', e, flush=True)
        time.sleep(30)


def start():
    threading.Thread(target=loop, daemon=True).start()


def recent(n=20):
    rows = car.read_lines(LOG) if hasattr(car, 'read_lines') else []
    return rows[-n:][::-1]


def handle(q):
    a = q.get('action', 'get')
    extra = {}
    if a == 'save':
        save(q.get('config') or {})
    elif a == 'skip':
        skip(q['date'], True)
    elif a == 'unskip':
        skip(q['date'], False)
    elif a == 'refresh':
        refresh()
    elif a == 'preview':
        w = {k: (float(q[k]) if str(q.get(k, '')).strip() not in ('', 'None') else None) for k in ('temp', 'feels', 'dew')}
        r, text = decide(config(), w, bool(q.get('rear', True)))
        return {'preview': text, 'request': r}
    elif a == 'car_location':
        loc = car.read_json('location.json', {})
        if 'latitude' not in loc:
            raise ValueError('No saved car location yet. Use Locate on the car page first.')
        return {'lat': round(float(loc['latitude']), 3), 'lon': round(float(loc['longitude']), 3)}
    elif a != 'get':
        raise ValueError('Unknown action')
    data = car.read_json(EVENTS, {'events': [], 'fetched': None, 'errors': []})
    c = config()
    m = markets.get(car.config())
    return dict(extra, config=c, plan=plan(), log=recent(), types=event_types(data),
                fetched=data.get('fetched'), errors=data.get('errors', []),
                market={'unit': m['unit'], 'min': m['min'], 'max': m['max']},
                engine=str(car.read_json('last.json', {}).get('engine_type', '')))
