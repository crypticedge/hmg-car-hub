"""Runs against fake vehicles; never contacts a manufacturer. python -m unittest discover tests"""
import base64, json, os, subprocess, sys, tempfile, threading, time, types, unittest, urllib.error, urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'app'))
os.environ['DATA_DIR'] = tempfile.mkdtemp()
import car, markets, server
from hyundai_kia_connect_api.const import ENGINE_TYPES


def setup(**extra):
    base = dict(brand='hyundai', user='a@example.com', password='x', pin='1234')
    base.update(extra)
    return car.save_setup(base)


class Fake:
    def __init__(self, engine):
        v = types.SimpleNamespace(name='Test', VIN='VIN1', model='M', engine_type=engine, fuel_level=50,
                                  washer_fluid_warning_is_on=True)
        self.vehicles, self.calls, self.token = {'1': v}, [], None

    def __getattr__(self, name):
        return lambda *a: self.calls.append((name, a))


class Tests(unittest.TestCase):
    def setUp(self):
        for f in os.listdir(car.DATA):
            os.remove(car.path(f))
        car.reset()

    def test_limit_and_override(self):
        for brand in car.BRANDS:
            setup(brand=brand)
            self.assertEqual(car.climate_options({'minutes': 30}).duration, 10)
            setup(brand=brand, override_limit=True)
            self.assertEqual(car.climate_options({'minutes': 30}).duration, 30)
            self.assertEqual(car.climate_options({'minutes': 999}).duration, 30)

    def test_rear_cooling_setting(self):
        setup()
        self.assertRaises(ValueError, car.climate_options, {'rl': 4})
        setup(rear_cooling=True)
        self.assertEqual(car.climate_options({'rl': 4}).rear_left_seat, 4)

    def test_setup_rules(self):
        self.assertRaises(ValueError, setup, pin='')
        setup(brand='kia', pin='')
        self.assertRaises(ValueError, setup, brand='toyota')
        setup()
        car.save_setup({'brand': 'hyundai', 'user': 'a@example.com', 'override_limit': True})
        self.assertEqual(car.config()['password'], 'x')
        self.assertRaises(ValueError, car.save_setup, {'brand': 'hyundai', 'user': 'b@example.com'})

    def test_library_picks_each_brand(self):
        for brand, cls in (('hyundai', 'HyundaiBlueLinkApiUSA'), ('genesis', 'HyundaiBlueLinkApiUSA'), ('kia', 'KiaUvoApiUSA')):
            setup(brand=brand)
            self.assertEqual(type(car.build_manager().api).__name__, cls)

    def test_markets(self):
        for name, m in markets.MARKETS.items():
            for brand in m['brands']:
                setup(market=name, brand=brand)
                self.assertTrue(car.build_manager().api)
                temp = car.climate_options({}).set_temp
                self.assertEqual(temp, m['default'])
                self.assertEqual(car.climate_options({'temp': 99}).set_temp, int(m['max']) if m['step'] == 1 else m['max'])
        setup(market='europe')
        self.assertEqual(car.climate_options({'temp': '21.3'}).set_temp, 21.5)
        self.assertRaises(ValueError, setup, market='nz', brand='hyundai')
        self.assertRaises(ValueError, setup, market='mars')
        self.assertRaises(ValueError, setup, market='canada', brand='kia', pin='')
        setup(market='canada')
        self.assertFalse(car.info()['us_bluelink'])

    def test_commands_on_gas_and_electric(self):
        for engine in ENGINE_TYPES:
            setup()
            fake = car.STATE['manager'] = Fake(engine)
            out = car.do('climate', {'minutes': 5, '_source': 'test'})
            self.assertEqual(out['fuel_level'], '50')
            self.assertIn('start_climate', [c[0] for c in fake.calls])
        self.assertEqual(car.actions()[-1]['result'], 'accepted')
        self.assertEqual([i['issue'] for i in car.issues()], ['Washer fluid low'])

    def test_wrong_pin_stops_further_calls(self):
        setup()
        fake = car.STATE['manager'] = Fake(ENGINE_TYPES.EV)
        def bad(*a):
            raise RuntimeError('Invalid PIN, attempts left 2')
        fake.__dict__['lock'] = bad
        self.assertRaises(RuntimeError, car.do, 'lock', {})
        with self.assertRaisesRegex(RuntimeError, 'Stopped to protect'):
            car.do('status', {})

    def test_web_auth_and_secrets(self):
        setup()
        server.Web.auth = 'Basic ' + base64.b64encode(b'admin:pw').decode()
        web = server.ThreadingHTTPServer(('127.0.0.1', 0), server.Web)
        threading.Thread(target=web.serve_forever, daemon=True).start()
        url = 'http://127.0.0.1:%d' % web.server_port
        def get(path, auth=True):
            headers = {'Authorization': server.Web.auth} if auth else {}
            return urllib.request.urlopen(urllib.request.Request(url + path, headers=headers)).read().decode()
        for path in ('/car', '/setup', '/api/setup'):
            self.assertRaises(urllib.error.HTTPError, get, path, False)
        saved = json.loads(get('/api/setup'))
        self.assertNotIn('password', saved)
        self.assertNotIn('pin', saved)
        web.shutdown()


if __name__ == '__main__':
    unittest.main()
