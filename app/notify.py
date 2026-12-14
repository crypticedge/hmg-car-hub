"""Phone alerts through ntfy (https://ntfy.sh or your own server) and an optional heartbeat URL."""
import secrets, urllib.request

import car


def settings():
    s = car.read_json('notify.json', {})
    return {'server': s.get('server') or 'https://ntfy.sh', 'topic': s.get('topic', ''),
            'heartbeat': s.get('heartbeat', ''), 'tested': bool(s.get('tested'))}


def save(q):
    old = settings()
    new = {'server': (q.get('server') or old['server']).rstrip('/'),
           'topic': q.get('topic', old['topic']).strip() or 'car-' + secrets.token_urlsafe(12),
           'heartbeat': q.get('heartbeat', old['heartbeat']).strip()}
    for url in (new['server'], new['heartbeat']):
        if url and not url.startswith(('http://', 'https://')):
            raise ValueError('Addresses must start with http:// or https://')
    # a changed destination has to be tested again
    new['tested'] = old['tested'] and new['server'] == old['server'] and new['topic'] == old['topic']
    car.write_json('notify.json', new)
    return new


def send(message, urgent=False):
    """Returns True if the alert was accepted by the server."""
    s = settings()
    if not s['topic']:
        return False
    request = urllib.request.Request('%s/%s' % (s['server'], s['topic']), data=message.encode(),
                                     headers={'Title': 'Car', 'Priority': '5' if urgent else '3',
                                              'Tags': 'rotating_light' if urgent else 'car'})
    try:
        urllib.request.urlopen(request, timeout=15).read()
        return True
    except Exception as e:
        print('alert not sent:', e, flush=True)
        car.append_line('issues.jsonl', {'ts': car.stamp(), 'source': 'Alerts',
                                         'issue': 'Phone alert not sent: ' + message[:100], 'state': 'error'})
        return False


def test():
    if not send('Test alert. If you can read this on your phone, alerts work.', urgent=True):
        raise RuntimeError('The test alert could not be sent')
    s = settings()
    s['tested'] = True
    car.write_json('notify.json', s)
    return {'ok': 'Test sent. Check that it arrived on your phone.'}


def heartbeat():
    url = settings()['heartbeat']
    if url:
        try:
            urllib.request.urlopen(url, timeout=15).read()
        except Exception as e:
            print('heartbeat failed:', e, flush=True)
