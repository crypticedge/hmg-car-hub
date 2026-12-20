"""Web server for the car page and setup, plus a small read-only data feed for Grafana."""
import base64, datetime, hmac, ipaddress, json, os, re, secrets, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import car
import comfort, dogmode, markets, notify, photos, schedule, security, tripcheck

HERE = os.path.dirname(os.path.abspath(__file__))
GRAFANA_URL = os.environ.get('GRAFANA_URL', '').rstrip('/')
MAX_FAILURES, LOCKOUT = 5, 15 * 60
FAILURES = {}  # address -> times of recent wrong passwords


def locked_out(address):
    recent = [t for t in FAILURES.get(address, []) if time.time() - t < LOCKOUT]
    FAILURES[address] = recent
    return len(recent) >= MAX_FAILURES


def local(address):
    """True for home network, this machine and VPN (including 100.64/10) addresses."""
    try:
        ip = ipaddress.ip_address(address.strip())
    except ValueError:
        return False
    ip = getattr(ip, 'ipv4_mapped', None) or ip
    return ip.is_private or ip.is_loopback or (ip.version == 4 and ip in ipaddress.ip_network('100.64.0.0/10'))


def password():
    """HUB_PASSWORD if set, otherwise a random one kept in the data folder."""
    if os.environ.get('HUB_PASSWORD'):
        return os.environ['HUB_PASSWORD']
    if not os.path.exists(car.path('pass')):
        car.write_private('pass', secrets.token_urlsafe(12))
        print('Generated a web password; read it from the file "pass" in the data folder', flush=True)
    with open(car.path('pass')) as f:
        return f.read().strip()


def grafana_admin(cookie):
    match = re.search(r'(?:^|;\s*)grafana_session=([A-Za-z0-9]+)', cookie)
    if not (GRAFANA_URL and match):
        return False
    try:
        request = urllib.request.Request(GRAFANA_URL + '/api/user',
                                         headers={'Cookie': 'grafana_session=' + match.group(1)})
        with urllib.request.urlopen(request, timeout=5) as r:
            return json.load(r).get('isGrafanaAdmin') is True
    except Exception:
        return False


def setup(q):
    if 'photo_days' in q:
        return photos.set_keep(car.DATA, q['photo_days'])
    if 'trip_hours' in q:
        return tripcheck.set_hours(car.DATA, q['trip_hours'])
    if 'alerts' in q:
        notify.save(q)
        return {'ok': 'Alert settings saved', 'alerts': notify.settings()}
    if 'test_alert' in q:
        return notify.test()
    if 'send' in q:
        return car.otp_send(q)
    if 'code' in q:
        return car.otp_verify(q)
    return car.save_setup(q)


class Web(BaseHTTPRequestHandler):
    auth = ''

    def reply(self, code, body, kind='application/json', extra=()):
        self.send_response(code)
        self.send_header('Content-Type', kind + '; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        if os.environ.get('GRAFANA_PUBLIC_URL'):
            # only this site and its Grafana may show these pages in a frame
            self.send_header('Content-Security-Policy',
                             "frame-ancestors 'self' " + os.environ['GRAFANA_PUBLIC_URL'])
        for key, value in extra:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body.encode())

    def address(self):
        # behind our own proxy every connection comes from it, so use the address it reports
        forwarded = self.headers.get('X-Forwarded-For', '')
        if os.environ.get('PROXY_SECRET') and forwarded:
            return forwarded.split(',')[-1].strip()
        return self.client_address[0]

    def allowed(self):
        secret = os.environ.get('PROXY_SECRET', '')
        if secret:
            # outside access: only requests our proxy passed on after Authelia checked both factors
            if hmac.compare_digest(self.headers.get('X-Proxy-Secret', '').encode(), secret.encode()) \
                    and self.headers.get('Remote-User'):
                return True
            self.reply(403, 'sign in through the HTTPS address', 'text/plain')
            return False
        # password only: never for the public internet
        hops = [self.client_address[0]] + [h for h in self.headers.get('X-Forwarded-For', '').split(',') if h]
        if not all(local(h) for h in hops):
            self.reply(403, 'access from outside needs the HTTPS and MFA setup (see README)', 'text/plain')
            return False
        if locked_out(self.address()):
            self.reply(429, 'too many wrong passwords, try again later', 'text/plain')
            return False
        if hmac.compare_digest(self.headers.get('Authorization', '').encode(), self.auth.encode()):
            return True
        # a Grafana admin login also opens the car controls and schedule, but never setup
        if self.path in ('/', '/car', '/api/car', '/schedule', '/api/schedule') and grafana_admin(self.headers.get('Cookie', '')):
            return True
        if self.headers.get('Authorization'):
            FAILURES.setdefault(self.address(), []).append(time.time())
        self.reply(401, 'login required', 'text/plain', [('WWW-Authenticate', 'Basic realm="car"')])
        return False

    def source(self):
        if self.headers.get('User-Agent', '').startswith('curl/'):
            return 'Command line'
        return 'Dashboard (%s)' % self.address()

    def do_GET(self):
        if not self.allowed():
            return
        mfa = bool(os.environ.get('PROXY_SECRET'))
        if self.path == '/security' and mfa:
            with open(os.path.join(HERE, 'security.html')) as f:
                return self.reply(200, f.read(), 'text/html')
        if self.path == '/api/mfa':
            return self.reply(200, json.dumps({'enabled': mfa}))
        page = {'/': 'car', '/car': 'car', '/setup': 'setup', '/schedule': 'schedule'}.get(self.path)
        if page:
            with open(os.path.join(HERE, page + '.html')) as f:
                self.reply(200, f.read(), 'text/html')
        elif self.path == '/api/trip_check':
            self.reply(200, json.dumps(tripcheck.load(car.DATA)))
        elif self.path == '/api/photo_keep':
            self.reply(200, json.dumps({'days': photos.keep_days(car.DATA)}))
        elif self.path == '/api/alerts':
            self.reply(200, json.dumps(notify.settings()))
        elif self.path == '/api/setup':
            c = car.config()
            c.pop('password', None)
            c.pop('pin', None)
            c['markets'] = markets.MARKETS
            self.reply(200, json.dumps(c))
        else:
            self.reply(404, '{}')

    def do_POST(self):
        if not self.allowed():
            return
        try:
            # requiring JSON means other sites cannot post here without a CORS preflight, which fails
            if self.headers.get('Content-Type') != 'application/json':
                raise ValueError('bad request')
            q = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            if self.path == '/security' and os.environ.get('PROXY_SECRET'):
                session = security.Session(self.headers.get('Cookie', ''), self.address())
                if 'password' in q:
                    result = security.start(str(q['password']), session)
                else:
                    result = security.confirm(str(q.get('code', '')), session)
                if session.changed:
                    return self.reply(200, json.dumps(result), extra=[(
                        'Set-Cookie', 'authelia_session=%s; Path=/; Domain=%s; Secure; HttpOnly; SameSite=Lax'
                        % (session.value, os.environ['CAR_HOST']))])
            elif self.path == '/api/setup':
                result = setup(q)
            elif self.path == '/api/schedule':
                result = schedule.handle(q)
            elif str(q['action']).startswith('comfort_'):
                result = comfort.handle(q['action'], q)
            elif q['action'] == 'dog_start':
                result = dogmode.start(q)
            elif q['action'] == 'dog_stop':
                result = dogmode.stop()
            elif q['action'] == 'dog_state':
                result = dogmode.state()
            else:
                # a manual climate command takes over from dog mode
                if q['action'] in ('climate', 'stop') and dogmode.running():
                    dogmode.stop('ended because someone sent a climate command.')
                if q['action'] == 'climate' and car.config().get('override_limit') \
                        and int(q.get('minutes', 10)) > car.run_max():
                    result = dogmode.start_long(dict(q, _source=self.source()))
                else:
                    result = car.do(q['action'], dict(q, _source=self.source()))
            self.reply(200, json.dumps(result))
        except Exception as e:
            self.reply(500, json.dumps({'error': str(e)[:300]}))


# ------------------------------------- Grafana data feed: no login, so local only unless FEED_HOST is set

def number(t, key):
    return (t.get(key) or {}).get('value') or 0


def trips(a, b):
    out = []
    for t in car.read_json('history.json', []):
        ts = int(time.mktime(time.strptime(t['startdate'][:16], '%Y-%m-%d %H:%M')) * 1000)
        if not a <= ts <= b:
            continue
        kwh, miles = (t.get('totalused') or 0) / 1000, t.get('distance') or 0
        row = {'ts': ts, 'label': t['startdate'][5:16], 'mi': miles, 'kwh': round(kwh, 2),
               'mikwh': round(miles / kwh, 2) if kwh else None, 'minutes': round(number(t, 'duration') / 60),
               'avg': number(t, 'avgspeed'), 'max': number(t, 'maxspeed')}
        for key in ('drivetrain', 'climate', 'accessories', 'batterycare', 'regen'):
            row[key] = round((t.get(key) or 0) / 1000, 2)
        out.append(row)
    return out


def days(rows):
    totals = {}
    for r in rows:
        day = datetime.date.fromtimestamp(r['ts'] / 1000)
        total = totals.setdefault(day, {'ts': int(time.mktime(day.timetuple()) * 1000), 'mi': 0})
        total['mi'] += r['mi']
    return list(totals.values())


def summary(rows):
    miles, kwh = sum(r['mi'] for r in rows), sum(r['kwh'] for r in rows)
    return [{'trips': len(rows), 'mi': miles, 'kwh': round(kwh, 1),
             'mikwh': round(miles / kwh, 2) if kwh else None, 'regen': round(sum(r['regen'] for r in rows), 1)}]


def metrics():
    last, out = car.read_json('last.json', {}), ''
    for name, key in (('car_ev_battery_percent', 'ev_battery_percentage'), ('car_range_miles', 'ev_driving_range'),
                      ('car_fuel_percent', 'fuel_level'), ('car_fuel_range_miles', 'fuel_driving_range'),
                      ('car_12v_percent', 'car_battery_percentage'), ('car_odometer_miles', 'odometer')):
        try:
            out += '%s %s\n' % (name, float(last[key]))
        except (KeyError, ValueError, TypeError):
            pass
    return out


class Feed(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        if url.path == '/metrics':
            body, kind = metrics(), 'text/plain; version=0.0.4'
        elif url.path in ('/trips', '/days', '/summary'):
            rows = trips(int(q.get('from', ['0'])[0]), int(q.get('to', ['9999999999999'])[0]))
            shape = {'/trips': lambda r: r, '/days': days, '/summary': summary}[url.path]
            body, kind = json.dumps(shape(rows)), 'application/json'
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type', kind)
        self.end_headers()
        self.wfile.write(body.encode())


def main():
    os.makedirs(car.DATA, exist_ok=True)
    Web.auth = 'Basic ' + base64.b64encode(('admin:' + password()).encode()).decode()
    feed = ThreadingHTTPServer((os.environ.get('FEED_HOST', '127.0.0.1'), int(os.environ.get('FEED_PORT', 8083))), Feed)
    threading.Thread(target=feed.serve_forever, daemon=True).start()
    dogmode.resume()
    tripcheck.start(car.DATA, car.scheduled_trips)
    schedule.start()
    ThreadingHTTPServer((os.environ.get('HOST', ''), int(os.environ.get('PORT', 8082))), Web).serve_forever()


if __name__ == '__main__':
    main()
