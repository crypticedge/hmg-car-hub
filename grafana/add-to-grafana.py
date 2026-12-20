#!/usr/bin/env python3
"""Adds the car dashboards to a Grafana you already run. It only creates its own folder ("Car"), data source
and three dashboards. Sign in with a service account token in GRAFANA_TOKEN, or --user (asks for the password).

    python3 grafana/add-to-grafana.py --grafana http://grafana-host:3000 --car-url http://car-host:8082
"""
import argparse, base64, getpass, json, os, sys, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
FOLDER, SOURCE, PLUGIN = 'hmg-car', 'hmg-car-api', 'yesoreyeram-infinity-datasource'
CONTROL, FORMS = 'hmg-car-ctl', 'volkovlabs-form-panel'  # sends the comfort buttons' commands to the car page


def dashboards(car_url, feed_url, prometheus, link, control_url=None):
    """The dashboards, adjusted to the Grafana they are going into."""
    out = []
    for name in ('car', 'car-history', 'schedule', 'comfort'):
        with open(os.path.join(HERE, 'dashboards', name + '.json')) as f:
            text = f.read().replace('http://hub:8083', feed_url).replace('"carapi"', '"%s"' % SOURCE) \
                .replace('http://hub:8082', control_url or car_url)
        board = json.loads(text)
        board.update(uid='hmg-' + name, id=None)
        panels = []
        for panel in board['panels']:
            if (panel.get('datasource') or {}).get('type') == 'prometheus':
                if not prometheus:
                    continue
                panel = json.loads(json.dumps(panel).replace('"uid": "prom"', '"uid": %s' % json.dumps(prometheus)))
            panels.append(panel)
        board['panels'] = panels
        for variable in board.get('templating', {}).get('list', []):
            if variable['name'] == 'hub_url':
                variable.update(query=car_url, current={'text': car_url, 'value': car_url})
        if name in ('car', 'schedule') and link:
            page = {'car': 'car page', 'schedule': 'schedule page'}[name]
            board['panels'][0].update(gridPos={'x': 0, 'y': 0, 'w': 24, 'h': 3}, options={
                'mode': 'markdown', 'content': '[Open the %s](${hub_url}/%s)' % (page, name)})
        out.append(board)
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--grafana', required=True, help='address of your Grafana')
    p.add_argument('--car-url', required=True, help='car page address as your browser reaches it')
    p.add_argument('--feed-url', default='http://localhost:8083', help='trip data address as Grafana reaches it')
    p.add_argument('--prometheus', help='uid of your Prometheus data source, if it scrapes the car service')
    p.add_argument('--control-url', help='car page address as Grafana itself reaches it, for the comfort buttons (default: --car-url)')
    p.add_argument('--link', action='store_true', help='link to the car page instead of embedding it')
    p.add_argument('--user', help='Grafana admin user, instead of GRAFANA_TOKEN')
    a = p.parse_args()
    if os.environ.get('GRAFANA_TOKEN'):
        auth = 'Bearer ' + os.environ['GRAFANA_TOKEN']
    elif a.user:
        password = os.environ.get('GRAFANA_PASSWORD') or getpass.getpass('Grafana password: ')
        auth = 'Basic ' + base64.b64encode((a.user + ':' + password).encode()).decode()
    else:
        sys.exit('Set GRAFANA_TOKEN or give --user')

    def call(method, path, body=None, missing_ok=False):
        request = urllib.request.Request(a.grafana.rstrip('/') + path, method=method,
                                         data=None if body is None else json.dumps(body).encode(),
                                         headers={'Authorization': auth, 'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(request, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404 and missing_ok:
                return None
            sys.exit('Grafana refused %s %s: %d %s' % (method, path, e.code, e.read().decode()[:200]))

    if call('GET', '/api/plugins/%s/settings' % PLUGIN, missing_ok=True) is None:
        sys.exit('First install the Infinity plugin on your Grafana (%s) and restart it.' % PLUGIN)
    if call('GET', '/api/folders/' + FOLDER, missing_ok=True) is None:
        call('POST', '/api/folders', {'uid': FOLDER, 'title': 'Car'})
    source = {'name': 'Car history (hmg-car-hub)', 'uid': SOURCE, 'type': PLUGIN, 'access': 'proxy',
              'jsonData': {'allowedHosts': [a.feed_url]}}
    if call('GET', '/api/datasources/uid/' + SOURCE, missing_ok=True) is None:
        call('POST', '/api/datasources', source)
    else:
        call('PUT', '/api/datasources/uid/' + SOURCE, source)
    control = (a.control_url or a.car_url).rstrip('/')
    with_forms = call('GET', '/api/plugins/%s/settings' % FORMS, missing_ok=True) is not None
    if not with_forms:
        print('Skipping the Car comfort dashboard: install the Business Forms plugin (%s) and run this again.' % FORMS)
    else:
        csource = {'name': 'Car controls (hmg-car-hub)', 'uid': CONTROL, 'type': PLUGIN, 'access': 'proxy',
                   'jsonData': {'allowedHosts': [control]}}
        if call('GET', '/api/datasources/uid/' + CONTROL, missing_ok=True) is None:
            call('POST', '/api/datasources', csource)
        else:
            call('PUT', '/api/datasources/uid/' + CONTROL, csource)
    for board in dashboards(a.car_url.rstrip('/'), a.feed_url.rstrip('/'), a.prometheus, a.link, control):
        if board['uid'] == 'hmg-comfort' and not with_forms:
            continue
        call('POST', '/api/dashboards/db', {'dashboard': board, 'folderUid': FOLDER, 'overwrite': True})
        print('Added dashboard: %s/d/%s' % (a.grafana.rstrip('/'), board['uid']))


if __name__ == '__main__':
    main()
