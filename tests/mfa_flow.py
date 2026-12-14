"""End-to-end sign-in check against a throwaway test stack on 127.0.0.1:18443/13000 (CAR_HOST=car.internal,
password in ./pw). Registers and replaces the admin authenticator.
NATIVE=/path/to/repo checks an install made with native/setup-https.sh --grafana instead (run as root)."""
import base64, hashlib, hmac, http.client, json, os, re, socket, ssl, struct, subprocess, time

NATIVE = os.environ.get('NATIVE')
PORTS = {443: 443, 3000: 3000} if NATIVE else {443: 18443, 3000: 13000}
ctx, jar, A = ssl._create_unverified_context(), {}, '/authelia/api/'
pw = open('pw').read().strip()


def req(method, path, body=None, port=443, headers={}):
    c = http.client.HTTPSConnection('car.internal', port, context=ctx)
    c.sock = ctx.wrap_socket(socket.create_connection(('127.0.0.1', PORTS[port]), 30),
                             server_hostname='car.internal')
    h = {'Accept': 'application/json' if '/api/' in path or method == 'POST' else 'text/html',
         'Cookie': '; '.join(k + '=' + v for k, v in jar.items()), **headers}
    if body is not None:
        body, h['Content-Type'] = json.dumps(body), 'application/json'
    c.request(method, path, body, h)
    r = c.getresponse()
    d = r.read().decode()
    for k, v in r.getheaders():
        if k.lower() == 'set-cookie':
            name, value = v.split(';')[0].split('=', 1)
            jar[name] = value
    return r.status, d


def check(label, got, want):
    print(('ok  ' if got == want else 'FAIL'), label, got)


def totp(secret):
    time.sleep(31 - time.time() % 30)  # a fresh window: Authelia refuses a reused code
    key = base64.b32decode(secret + '=' * (-len(secret) % 8))
    h = hmac.new(key, struct.pack('>Q', int(time.time()) // 30), hashlib.sha1).digest()
    o = h[-1] & 15
    return '%06d' % ((struct.unpack('>I', h[o:o + 4])[0] & 0x7fffffff) % 10 ** 6)


def password_step():
    jar.clear()
    return req('POST', A + 'firstfactor', {'username': 'admin', 'password': pw})[0]


def sign_in(secret):
    password_step()
    return req('POST', A + 'secondfactor/totp', {'token': totp(secret)})[0]


def one_time_code():
    command = ['cat', NATIVE + '/deploy/authelia/notification.txt'] if NATIVE else \
        ['docker', 'exec', 'mfatest-authelia-1', 'cat', '/config/notification.txt']
    text = subprocess.check_output(command).decode()
    return re.findall(r'^\s*([A-Z0-9]{8})\s*$', text, re.M)[0]


check('no sign-in: car', req('GET', '/car')[0], 302)
check('no sign-in: grafana', req('GET', '/api/user', port=3000)[0], 401)
check('forged headers', req('GET', '/car', headers={'Remote-User': 'admin', 'X-Proxy-Secret': 'x'})[0], 302)
check('password step', password_step(), 200)
check('password only: car', req('GET', '/car')[0], 302)
check('password only: security page', req('GET', '/security')[0], 302)

# first enrollment, as a new user does it
req('POST', A + 'user/session/elevation')
check('server one-time code', req('PUT', A + 'user/session/elevation', {'otc': one_time_code()})[0], 200)
data = json.loads(req('PUT', A + 'secondfactor/totp/register', {'algorithm': 'SHA1', 'length': 6, 'period': 30})[1])
first = data['data']['base32_secret']
check('first enrollment', req('POST', A + 'secondfactor/totp/register', {'token': totp(first)})[0], 200)
check('sign in with first device', sign_in(first), 200)
check('car page', req('GET', '/car')[0], 200)
check('grafana as admin', json.loads(req('GET', '/api/user', port=3000)[1]).get('login'), 'admin')
check('security page', req('GET', '/security')[0], 200)
check('removing the second factor', req('DELETE', A + 'secondfactor/totp')[0], 403)

# move to a new device from the Setup page
check('wrong password', req('POST', '/security', {'password': 'not-the-password'})[0], 500)
status, body = req('POST', '/security', {'password': pw})
check('new QR code', status, 200)
if status != 200:
    raise SystemExit(body)
new = json.loads(body)
check('wrong new code', req('POST', '/security', {'code': '000000'})[0], 500)
keep = dict(jar)
check('old device still works before confirming', sign_in(first), 200)
jar.clear()
jar.update(keep)
status, body = req('POST', '/security', {'code': totp(new['key'])})
check('confirm new device', status, 200)
check('old device after move', sign_in(first), 403)
check('new device after move', sign_in(new['key']), 200)

# lost device: clear on the server, then only the password step is left until re-enrolled
where = [] if NATIVE else ['docker', 'exec', 'mfatest-authelia-1']
config = NATIVE + '/deploy/authelia/configuration.yml' if NATIVE else '/config/configuration.yml'
subprocess.check_call(where + ['authelia', 'storage', 'user', 'totp', 'delete', 'admin', '--config', config])
password_step()
check('after server reset: car still needs two steps', req('GET', '/car')[0], 302)
