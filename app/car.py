"""Vehicle control for Hyundai, Kia and Genesis on top of hyundai_kia_connect_api."""
import base64, datetime, json, os, re, threading, time

import markets
import photos

from hyundai_kia_connect_api import ClimateRequestOptions, VehicleManager
from hyundai_kia_connect_api.const import OTP_NOTIFY_TYPE
from hyundai_kia_connect_api.Token import Token

DATA = os.environ.get('DATA_DIR', '/data')
BRANDS = {'kia': 1, 'hyundai': 2, 'genesis': 3}
DEFAULT_MAX_MINUTES = 10
OVERRIDE_MAX_MINUTES = 240
BLOCK_MINUTES = 30  # longest single start seen to be honored (Hyundai EV); longer ones ran about 15
SEATS = {0, 3, 4, 5, 6, 7, 8}  # 0 off, 3-5 cool, 6-8 heat
READ_ONLY = ('last', 'last_location', 'history', 'actions', 'issues', 'info', 'photos', 'photo')
COMMANDS = ('status', 'refresh', 'lock', 'unlock', 'stop', 'horn', 'lights', 'climate',
            'charge_start', 'charge_stop', 'limits', 'location', 'view', 'trips')
FIELDS = ('name model generation engine_type is_locked engine_is_running air_control_is_on defrost_is_on '
          'steering_wheel_heater_is_on back_window_heater_is_on side_mirror_heater_is_on front_left_seat_status '
          'front_right_seat_status rear_left_seat_status rear_right_seat_status ev_battery_percentage '
          'ev_driving_range ev_battery_is_plugged_in ev_battery_is_charging ev_charge_limits_ac ev_charge_limits_dc '
          'fuel_level fuel_driving_range total_driving_range car_battery_percentage front_left_door_is_open '
          'front_right_door_is_open back_left_door_is_open back_right_door_is_open front_left_window_is_open '
          'front_right_window_is_open back_left_window_is_open back_right_window_is_open trunk_is_open '
          'hood_is_open tire_pressure_all_warning_is_on odometer last_updated_at air_temperature '
          'ev_estimated_current_charge_duration ev_estimated_fast_charge_duration '
          'ev_estimated_station_charge_duration ev_estimated_portable_charge_duration '
          'odometer_unit ev_driving_range_unit fuel_driving_range_unit').split()
WARNINGS = {
    'washer_fluid_warning_is_on': 'Washer fluid low', 'brake_fluid_warning_is_on': 'Brake fluid',
    'smart_key_battery_warning_is_on': 'Key fob battery', 'tire_pressure_all_warning_is_on': 'Tire pressure',
    'tire_pressure_front_left_warning_is_on': 'Tire front left', 'tire_pressure_front_right_warning_is_on': 'Tire front right',
    'tire_pressure_rear_left_warning_is_on': 'Tire rear left', 'tire_pressure_rear_right_warning_is_on': 'Tire rear right',
    'battery_auxiliary_fail_warning_is_on': '12V battery failure', 'auto_cut_battery_prewarning_on': '12V auto cut-off',
    'oil_level_warning_is_on': 'Oil level', 'fuel_level_is_low': 'Fuel low',
}

LOCK = threading.Lock()
STATE = {'manager': None, 'trips': None}


def path(name):
    return os.path.join(DATA, name)


def read_json(name, default):
    try:
        with open(path(name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_private(name, text):
    fd = os.open(path(name), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        f.write(text)


def write_json(name, value):
    write_private(name, json.dumps(value, default=str))


def append_line(name, value):
    with open(path(name), 'a') as f:
        f.write(json.dumps(value) + '\n')


def read_lines(name):
    try:
        with open(path(name)) as f:
            lines = f.read().splitlines()
    except OSError:
        return []
    return [json.loads(x) for x in lines if x.startswith('{') and x.endswith('}')]


def now():
    return datetime.datetime.now().astimezone().strftime('%Y-%m-%d %H:%M %Z')


def stamp():
    return int(time.time() * 1000)


def config():
    return read_json('config.json', {})


def flag(q, key, default=False):
    return str(q.get(key, default)).lower() in ('1', 'true', 'on')


def blocked():
    try:
        with open(path('blocked')) as f:
            return f.read()
    except OSError:
        return None


# ---------------------------------------------------------------- setup and sign-in

def reset():
    STATE['manager'] = None
    if os.path.exists(path('blocked')):
        os.remove(path('blocked'))


def save_setup(q):
    old = config()
    brand = q.get('brand', old.get('brand', 'hyundai'))
    if brand not in BRANDS:
        raise ValueError('Brand must be kia, hyundai or genesis')
    market = q.get('market') or old.get('market') or 'usa'
    if market not in markets.MARKETS:
        raise ValueError('Choose one of the listed markets')
    if brand not in markets.MARKETS[market]['brands']:
        raise ValueError('That brand has no connected service in this market')
    same_account = (brand == old.get('brand') and market == (old.get('market') or 'usa')
                    and q.get('user') in ('', None, old.get('user')))
    c = {'market': market, 'brand': brand,
         'user': q.get('user') or old.get('user', ''),
         'password': q.get('password') or (old.get('password', '') if same_account else ''),
         'pin': q.get('pin') or (old.get('pin', '') if same_account else ''),
         'vehicle': q.get('vehicle', '').strip(),
         'override_limit': flag(q, 'override_limit'),
         'rear_cooling': flag(q, 'rear_cooling')}
    if not c['user'] or not c['password']:
        raise ValueError('Email and password are required')
    if not (market == 'usa' and brand == 'kia') and not (len(c['pin']) == 4 and c['pin'].isdigit()):
        raise ValueError('This brand and market need the 4-digit PIN')
    with LOCK:
        write_json('config.json', c)
        if os.path.exists(path('equipment.json')):
            os.remove(path('equipment.json'))  # may be a different car now
        if not same_account and os.path.exists(path('token.json')):
            os.remove(path('token.json'))
        reset()
    return {'ok': 'Saved'}


def build_manager():
    c = config()
    if not c:
        raise RuntimeError('Enter your account details on the Setup page first')
    saved = None if markets.us_bluelink(c) else read_json('token.json', None)
    m = VehicleManager(region=markets.get(c)['region'], brand=BRANDS[c['brand']], username=c['user'],
                       password=c['password'], pin=c['pin'],
                       token=Token.from_dict(saved) if saved else None)
    if markets.us_bluelink(c):
        hook_bluelink(m, c['pin'])
    return m


def hook_bluelink(m, pin):
    """Hyundai/Genesis: skip the PIN-gated location call on status reads, surface rejections, keep trips."""
    m.api._get_vehicle_location = lambda *a: {}

    def note(response, *args, **kwargs):
        if 'evTripDetails' in response.url:
            try:
                STATE['trips'] = response.json().get('tripdetails')
            except ValueError:
                pass
        if response.request.method == 'POST' and ('/rcs/' in response.url or '/evc/' in response.url):
            if response.status_code >= 300:
                text = response.text.replace(pin, '****')[:200]
                raise RuntimeError('The server rejected the command: HTTP %s %s' % (response.status_code, text))

    m.api.session.hooks['response'].append(note)


def manager():
    if STATE['manager'] is None:
        STATE['manager'] = build_manager()
    return STATE['manager']


def save_token(m):
    if not markets.us_bluelink(config()) and m.token:
        write_json('token.json', m.token.to_dict())


def otp_send(q):
    """Some services (Kia USA, Canada) ask for a one-time code on first sign-in."""
    how = str(q.get('send', 'EMAIL')).upper()
    with LOCK:
        STATE['manager'] = None
        m = manager()
        result = m.login()
        if result is True:
            save_token(m)
            return {'ok': 'Signed in, no code needed'}
        if not result:
            raise RuntimeError('Sign-in failed')
        m.send_otp(OTP_NOTIFY_TYPE.SMS if how == 'SMS' else OTP_NOTIFY_TYPE.EMAIL)
    return {'ok': 'Code sent by %s. Enter it below.' % how.lower()}


def otp_verify(q):
    with LOCK:
        m = STATE['manager']
        if m is None or m.otp_request is None:
            raise RuntimeError('Send a code first')
        m.verify_otp_and_complete_login(str(q.get('code', '')).strip())
        save_token(m)
    return {'ok': 'Signed in'}


def pick_vehicle(m):
    if not m.vehicles:
        raise RuntimeError('No vehicles on this account')
    want = config().get('vehicle', '').lower()
    for vid, v in m.vehicles.items():
        if not want or want in (str(v.name).lower(), str(v.VIN).lower()):
            return vid, v
    raise RuntimeError('No vehicle matches the name or VIN in Setup')


# ---------------------------------------------------------------- options

def max_minutes():
    return OVERRIDE_MAX_MINUTES if config().get('override_limit') else DEFAULT_MAX_MINUTES


APP_ONLY, HERE, ABSENT = 'Manufacturer app only', 'Controlled here', 'Not equipped'
SEAT_IDS = {'1': 'fl', '2': 'fr', '3': 'rl', '4': 'rr'}


def yes(value):
    return str(value).strip().upper() in ('Y', 'YES', 'TRUE', '1')


def states(details, status):
    """[name, 'on' | 'off' | 'risk' | 'unknown', text] for features this app cannot control."""
    more = details.get('additionalVehicleDetails') or {}
    ev = status.get('evStatus') or {}
    out = []

    def add(present, name, value, on, off, active='on'):
        if not present:
            return
        if value is None:
            out.append([name, 'unknown', 'Status not reported'])
        else:
            out.append([name, active if value else 'off', on if value else off])

    def has(key):
        return yes(more.get(key))

    # an open front trunk reduces security; it is read from the hood sensor
    add(has('frunkOption'), 'Front trunk', status.get('hoodOpen'), 'Open', 'Closed', 'risk')
    add(has('chargePortDoorOption'), 'Charge port door', {1: True, 2: False}.get(ev.get('chargePortDoorOpen')),
        'Open', 'Closed')
    add(has('v2LOption'), 'Power out (V2L)', ev.get('batteryDisCharge'), 'Supplying power', 'Off')
    add(str(more.get('batteryPreconditioningOpton', '0')) not in ('0', 'N', ''), 'Battery preconditioning',
        ev.get('batteryPrecondition'), 'Running', 'Off')
    add(has('dkCapable'), 'Digital key', yes(more['dkEnrolled']) if 'dkEnrolled' in more else None,
        'Enrolled', 'Not enrolled')
    for key, name in (('enableValetActivate', 'Valet mode'), ('wifiHotspotCapable', 'Wi-Fi hotspot'),
                      ('alexaIntegrationCapable', 'Alexa'), ('myqGarageDoorServiceCapable', 'myQ garage')):
        add(has(key), name, None, '', '')
    return out


def equipment(details, status=None):
    """What the car has, from the Hyundai/Genesis enrollment record. No account or vehicle identifiers."""
    more = details.get('additionalVehicleDetails') or {}
    seats = {}
    for s in (details.get('seatConfigurations') or {}).get('seatConfigs') or []:
        key = SEAT_IDS.get(str(s.get('seatLocationID')))
        if key:
            seats[key] = {'heat': yes(s.get('heatingCapable')), 'cool': yes(s.get('ventCapable'))}
    out = {'seats': seats, 'wheel': yes(details.get('steeringWheelHeatCapable')),
           'mirrors': yes(details.get('sideMirrorHeatCapable')),
           'rear_window': yes(details.get('rearWindowHeatCapable'))}
    for key, name in (('temp_min', 'minTemp'), ('temp_max', 'maxTemp')):
        if str(more.get(name, '')).isdigit():
            out[key] = int(more[name])
    features = []

    def add(name, present, how):
        features.append([name, how if present else ABSENT])

    for label, keys, kind in (('Front seat heating', ('fl', 'fr'), 'heat'), ('Front seat ventilation', ('fl', 'fr'), 'cool'),
                              ('Rear seat heating', ('rl', 'rr'), 'heat'), ('Rear seat ventilation', ('rl', 'rr'), 'cool')):
        if seats:
            add(label, any(seats.get(k, {}).get(kind) for k in keys), HERE)
    add('Heated steering wheel', out['wheel'], HERE)
    add('Heated side mirrors', out['mirrors'], HERE)
    add('Heated rear window', out['rear_window'], HERE)
    for label, name in (('Front trunk', 'frunkOption'), ('Power charge port door', 'chargePortDoorOption'),
                        ('Vehicle-to-load (V2L)', 'v2LOption'), ('Vehicle-to-grid (V2G)', 'v2GOption'),
                        ('Digital key', 'dkCapable'), ('Valet mode', 'enableValetActivate'),
                        ('Wi-Fi hotspot', 'wifiHotspotCapable'), ('Alexa integration', 'alexaIntegrationCapable'),
                        ('myQ garage door', 'myqGarageDoorServiceCapable')):
        if name in more:
            add(label, yes(more[name]), APP_ONLY)
    if 'batteryPreconditioningOpton' in more:  # spelled this way by the server
        add('Battery preconditioning', str(more['batteryPreconditioningOpton']) not in ('0', 'N', ''), APP_ONLY)
    out['features'] = features
    out['pods'] = states(details, status or {})
    return out


def car_equipment():
    return read_json('equipment.json', None)


def save_equipment(m, v):
    """Uses the record already fetched at sign-in. Never allowed to break a command."""
    if not markets.us_bluelink(config()):
        return
    try:
        details = m.api._get_vehicle_details(m.token, v)
        if details:
            status = (getattr(v, 'data', None) or {}).get('vehicleStatus') or {}
            write_json('equipment.json', dict(equipment(details, status), asof=str(v.last_updated_at)[:16]))
    except Exception as e:
        print('equipment not read', e, flush=True)


def run_max():
    """Longest single start. Longer selections are made of several."""
    return BLOCK_MINUTES if config().get('override_limit') else DEFAULT_MAX_MINUTES


def car_temperature(value, eq):
    """Inside the market's range, and the car's own where it reports one."""
    temp = markets.temperature(config(), value)
    if markets.us_bluelink(config()):
        temp = max(eq.get('temp_min', temp), min(temp, eq.get('temp_max', temp)))
    return temp


def climate_options(q):
    seats, eq = {}, car_equipment() or {}
    for key, name in (('fl', 'front_left'), ('fr', 'front_right'), ('rl', 'rear_left'), ('rr', 'rear_right')):
        level = int(q.get(key) or 0)
        if level not in SEATS:
            raise ValueError('Seat level must be 0, 3-5 (cool) or 6-8 (heat)')
        have = (eq.get('seats') or {}).get(key)
        if have:
            if level and not have['cool' if level < 6 else 'heat']:
                raise ValueError('This car does not report that seat option')
        elif key[0] == 'r' and level in (3, 4, 5) and not config().get('rear_cooling'):
            raise ValueError('Rear seat cooling is turned off in Setup')
        seats[name + '_seat'] = level
    wheel = flag(q, 'wheel') and eq.get('wheel', True)
    rear = flag(q, 'rear') and (eq.get('rear_window', True) or eq.get('mirrors', True))
    return ClimateRequestOptions(
        set_temp=car_temperature(q.get('temp'), eq),
        duration=max(1, min(int(q.get('minutes', 10)), run_max())),
        defrost=flag(q, 'defrost'),
        climate=flag(q, 'air', True),
        heating=4 if wheel and rear else 3 if wheel else 2 if rear else 0,
        steering_wheel=1 if wheel else 0,
        **seats)


def charge_limits(q):
    values = [int(q['ac']), int(q['dc'])]
    if any(x not in range(50, 101, 10) for x in values):
        raise ValueError('Charge limits must be 50 to 100 in steps of 10')
    return values


# ---------------------------------------------------------------- reading

def report(v):
    out = {k: str(getattr(v, k, None)) for k in FIELDS}
    out['fetched'] = now()
    write_json('last.json', out)
    if STATE['manager']:
        save_equipment(STATE['manager'], v)
    return out


def track_warnings(v):
    """Log each car warning when it appears and again when it clears."""
    try:
        last = {e['issue']: e['state'] for e in read_lines('issues.jsonl')}
        seen = {label: str(getattr(v, key)).lower() in ('1', 'true', 'on')
                for key, label in WARNINGS.items() if getattr(v, key, None) is not None}
        for code in getattr(v, 'dtc_descriptions', None) or []:
            seen['Diagnostic code: ' + str(code)[:120]] = True
        if getattr(v, 'dtc_count', None) is not None:
            for issue in last:
                if issue.startswith('Diagnostic code: '):
                    seen.setdefault(issue, False)
        for issue, on in seen.items():
            if on != (last.get(issue) == 'raised'):
                append_line('issues.jsonl', {'ts': int(time.time() * 1000), 'source': 'Car',
                                             'issue': issue, 'state': 'raised' if on else 'cleared'})
    except Exception as e:
        print('issue log failed', e, flush=True)


def actions():
    return read_lines('actions.jsonl')


def issues():
    failed = [{'ts': a['ts'], 'source': 'Car service', 'issue': a['action'] + ' ' + a['result'], 'state': 'error'}
              for a in actions() if a['result'].startswith('failed')]
    return sorted(read_lines('issues.jsonl') + failed, key=lambda e: e['ts'], reverse=True)


def merge_trips():
    if not STATE['trips']:
        return
    merged = {t['startdate']: t for t in read_json('history.json', []) + STATE['trips']}
    write_json('history.json', [merged[k] for k in sorted(merged)])


def history():
    out, previous = [], None
    for t in read_json('history.json', []):
        odometer = (t.get('odometer') or {}).get('value')
        miles = t.get('distance') or 0
        # trip distance is rounded to whole miles; the odometer is finer
        if odometer and previous and miles - 0.01 <= odometer - previous < miles + 1.5:
            miles = round(odometer - previous, 1)
        previous = odometer
        kwh = (t.get('totalused') or 0) / 1000
        out.append({'start': t['startdate'][:16], 'mi': miles, 'kwh': round(kwh, 2),
                    'mi/kWh': round(miles / kwh, 1) if kwh else '-',
                    'regen': round((t.get('regen') or 0) / 1000, 2)})
    return {'trips': out[::-1]}


def info():
    c = config()
    return {'us_bluelink': markets.us_bluelink(c), 'temp': markets.get(c), 'brand': c.get('brand'), 'max_minutes': max_minutes(), 'run_max': run_max(), 'override_limit': bool(c.get('override_limit')),
            'rear_cooling': bool(c.get('rear_cooling')), 'equipment': car_equipment(), 'engine': read_json('last.json', {}).get('engine_type', '')}


# ---------------------------------------------------------------- commands

def locate(m, vid, v):
    if not markets.us_bluelink(config()):
        if v.location_latitude is None:
            raise RuntimeError('No location reported for this vehicle')
        out = {'latitude': v.location_latitude, 'longitude': v.location_longitude,
               'car_reported': str(v.location_last_updated_at), 'fetched': now()}
    else:
        r = m.api.session.get(m.api.API_URL + 'rcs/rfc/findMyCar',
                              headers=m.api._get_vehicle_headers(m.token, v), timeout=60)
        data = r.json()
        coord = data.get('coord')
        if not coord:
            if data.get('errorSubCode') == 'HT_534':
                raise RuntimeError('Location request limit reached. Try again later.')
            raise RuntimeError('No location returned: ' + str(data.get('errorMessage') or r.status_code)[:200])
        out = {'latitude': coord['lat'], 'longitude': coord['lon'],
               'car_reported': data.get('time'), 'fetched': now()}
    write_json('location.json', out)
    return out


def surround(m, vid, q):
    if not markets.us_bluelink(config()):
        raise RuntimeError('Surround view is only available for Hyundai and Genesis in the USA')
    shot = m.request_svm_capture(vid, True)
    if not shot.image_bytes:
        raise RuntimeError('No image came back')
    out = photos.save(DATA, shot)
    if not flag(q, 'noimage'):
        out['image'] = base64.b64encode(shot.image_bytes).decode()
    return out


def scheduled_trips():
    """Only one service gives trips here; asking the others would just use up their request limit."""
    if config() and markets.us_bluelink(config()):
        do('trips', {'_source': 'Schedule'})


def run(action, q):
    if action == 'photos':
        return {'photos': photos.listing(DATA)}
    if action == 'photo':
        return photos.get(DATA, str(q.get('id', '')))
    if action == 'photo_delete':
        return photos.delete(DATA, str(q.get('id', '')))
    if action == 'last':
        return read_json('last.json', {'note': 'Nothing fetched yet'})
    if action == 'last_location':
        return read_json('location.json', {'note': 'Nothing fetched yet'})
    if action == 'history':
        return history()
    if action == 'actions':
        return {'actions': actions()[::-1]}
    if action == 'issues':
        return {'issues': issues()}
    if action == 'info':
        return info()
    if action not in COMMANDS:
        raise RuntimeError('Unknown action')
    options = climate_options(q) if action == 'climate' else charge_limits(q) if action == 'limits' else None
    if action == 'view' and not flag(q, 'ack'):
        raise RuntimeError('Surround view needs confirmation')
    with LOCK:
        if blocked():
            raise RuntimeError('Stopped to protect your account and PIN: ' + blocked() +
                               ' Check it in the official app, then save Setup again.')
        try:
            m = manager()
            m.check_and_refresh_token()
            save_token(m)
            STATE['trips'] = None
            m.update_all_vehicles_with_cached_state()
            merge_trips()
            vid, v = pick_vehicle(m)
            track_warnings(v)
            save_equipment(m, v)
            simple = {'lock': m.lock, 'unlock': m.unlock, 'stop': m.stop_climate,
                      'horn': m.start_hazard_lights_and_horn, 'lights': m.start_hazard_lights,
                      'charge_start': m.start_charge, 'charge_stop': m.stop_charge}
            if action in simple:
                simple[action](vid)
            elif action == 'climate':
                m.start_climate(vid, options)
            elif action == 'limits':
                m.set_charge_limits(vid, *options)
            elif action == 'location':
                return locate(m, vid, v)
            elif action == 'view':
                return surround(m, vid, q)
            elif action == 'refresh':
                m.force_refresh_vehicle_state(vid)
            elif action == 'trips':
                return {'engine': str(v.engine_type), 'trips': STATE['trips']}
            return report(v)
        except Exception as e:
            # a wrong PIN or password locks accounts quickly, so stop until a person checks
            if re.search(r'\bpin\b', str(e), re.I) or type(e).__name__ == 'AuthenticationError':
                write_private('blocked', str(e)[:200])
            raise


KEEP = 'temp minutes defrost wheel rear air fl fr rl rr ac dc'.split()


def record(action, q, result, started):
    try:
        details = ' '.join('%s=%s' % (k, str(q[k])[:8]) for k in KEEP
                           if k in q and str(q[k]) not in ('0', 'False', 'false'))
        append_line('actions.jsonl', {'ts': int(started * 1000),
                                      'action': 'start climate' if action == 'climate' else str(action)[:30],
                                      'source': q.get('_source', 'unknown'), 'details': details,
                                      'result': result[:200], 'seconds': round(time.time() - started, 1)})
    except Exception as e:
        print('action log failed', e, flush=True)


def do(action, q):
    if action in READ_ONLY:
        return run(action, q)
    started = time.time()
    try:
        out = run(action, q)
    except Exception as e:
        record(action, q, 'failed: ' + str(e), started)
        raise
    record(action, q, 'accepted', started)
    return out
