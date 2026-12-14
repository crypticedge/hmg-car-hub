"""Move two-step sign-in to a new authenticator, through Authelia's own API. There is no way to turn it off."""
import json, os, re, time, urllib.error, urllib.request

def notice():
    with open(os.environ.get('AUTHELIA_NOTICE', '/authelia/notification.txt')) as f:
        return f.read()


class Session:
    """Requests to Authelia carrying the signed-in user's own cookie."""

    def __init__(self, cookie, client):
        match = re.search(r'(?:^|;\s*)authelia_session=([^;\s]+)', cookie)
        self.value, self.changed, self.client = match.group(1) if match else '', False, client

    def call(self, method, path, body):
        headers = {'Content-Type': 'application/json', 'Accept': 'application/json', 'X-Forwarded-Proto': 'https',
                   'X-Forwarded-Host': os.environ['CAR_HOST'], 'X-Forwarded-For': self.client}
        if self.value:
            headers['Cookie'] = 'authelia_session=' + self.value
        request = urllib.request.Request(
            os.environ.get('AUTHELIA_URL', 'http://authelia:9091/authelia') + '/api/' + path,
            data=None if body is None else json.dumps(body).encode(), method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=20) as r:
                out, cookies = json.load(r), r.headers.get_all('Set-Cookie') or []
        except urllib.error.HTTPError as e:
            raise RuntimeError('The sign-in service refused that (%d at %s).' % (e.code, path))
        for cookie in cookies:
            match = re.match(r'authelia_session=([^;]+)', cookie)
            if match and match.group(1) != self.value:
                self.value, self.changed = match.group(1), True
        if out.get('status') != 'OK':
            raise RuntimeError('The sign-in service refused that. Check the password or code.')
        return out.get('data') or {}


def start(password, session):
    """A new key for the authenticator app. The old one keeps working until confirm() succeeds."""
    try:  # ask for the password again, in a separate throwaway session
        Session('', session.client).call('POST', 'firstfactor', {'username': 'admin', 'password': password})
    except RuntimeError:
        raise RuntimeError('Wrong password')
    try:
        before = notice()
    except OSError:
        before = ''
    session.call('POST', 'user/session/elevation', None)
    for _ in range(20):
        text = notice()
        if text != before:
            break
        time.sleep(0.25)
    code = re.findall(r'^\s*([A-Z0-9]{8})\s*$', text, re.M)
    if not code or text == before:
        raise RuntimeError('The sign-in service did not issue a code. Wait a minute and try again.')
    session.call('PUT', 'user/session/elevation', {'otc': code[0]})
    data = session.call('PUT', 'secondfactor/totp/register', {'algorithm': 'SHA1', 'length': 6, 'period': 30})
    return {'key': data['base32_secret'], 'link': data['otpauth_url'], 'qr': qr(data['otpauth_url'])}


def confirm(code, session):
    session.call('POST', 'secondfactor/totp/register', {'token': code.strip()})
    return {'ok': 'Done. Use the new authenticator from now on; the old one no longer works.'}


def qr(text):
    import segno
    return segno.make(text).svg_data_uri(scale=5, border=4, light='white')
