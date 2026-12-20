import os, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'app'))
os.environ.setdefault('DATA_DIR', tempfile.mkdtemp())
import car, comfort, schedule

WX = {'temp': 59.0, 'feels': 55.0, 'dew': 30.0}


class ComfortTests(unittest.TestCase):
    def setUp(self):
        car.write_json('config.json', {})
        car.write_json('schedule.json', {'lat': 1.0, 'lon': 2.0})
        comfort.set_adults({'adults': [{'name': 'Ann', 'pref': 'cooler'}, {'name': 'Bo', 'pref': 'neutral'}], 'driver': 'Ann'})
        patch = mock.patch.object(schedule, 'weather_at', lambda moment, c: dict(WX))
        patch.start()
        self.addCleanup(patch.stop)

    def request(self, **q):
        return comfort.plan(q)[2]

    def test_driver_preference_changes_seat_heat(self):
        self.assertNotIn('fl', self.request(driver='Ann'))
        self.assertEqual(self.request(driver='Bo')['fl'], 6)

    def test_passenger_uses_own_preference(self):
        self.assertNotIn('fr', self.request(driver='Bo', occ='fr', passenger='Ann'))
        self.assertEqual(self.request(driver='Ann', occ='fr', passenger='Bo')['fr'], 6)

    def test_unoccupied_seats_get_nothing(self):
        self.assertFalse({'fr', 'rl', 'rr'} & set(self.request(driver='Bo')))

    def test_driver_cycles_and_names_are_cleaned(self):
        self.assertEqual(comfort.set_adults({'driver': 'next', 'from': 'Ann'})['driver'], 'Bo')
        out = comfort.set_adults({'adults': [{'name': '<b>X</b>', 'pref': 'bad'}] + [{'name': 'n%d' % i} for i in range(6)]})
        self.assertEqual(len(out['adults']), 4)
        self.assertEqual(out['adults'][0], {'name': 'bXb', 'pref': 'neutral'})

    def test_start_sends_one_climate_request(self):
        sent = []
        def do(action, q):
            sent.append(action)
            return {'engine_is_running': False, 'air_control_is_on': False, 'ev_battery_percentage': 80}
        comfort.LAST['at'] = 0
        with mock.patch.object(car, 'do', do), mock.patch.object(comfort, 'verify'), \
                mock.patch.object(schedule, 'engine_ok', lambda c: True), mock.patch.object(schedule, 'busy', lambda: None):
            self.assertTrue(comfort.start({'driver': 'Bo'})['started'])
        self.assertEqual(sent.count('climate'), 1)

    def test_long_run_goes_through_blocks(self):
        car.write_json('config.json', {'override_limit': True})
        calls = []
        status = {'engine_is_running': False, 'air_control_is_on': False, 'ev_battery_percentage': 80}
        import dogmode
        comfort.LAST['at'] = 0
        with mock.patch.object(car, 'do', lambda a, q: status), mock.patch.object(comfort, 'verify'), \
                mock.patch.object(dogmode, 'start_long', lambda q: calls.append(q)), \
                mock.patch.object(schedule, 'engine_ok', lambda c: True), mock.patch.object(schedule, 'busy', lambda: None):
            self.assertEqual(comfort.start({'driver': 'Bo', 'minutes': 90})['minutes'], 90)
        self.assertEqual(calls[0]['minutes'], 90)

    def test_form_edits_and_passenger_cycle(self):
        comfort.adult_set({'n1': 'Cy', 'p1': 'warmer', 'n2': '-', 'n3': 'Di', 'p3': 'cooler'})
        names = [(a['name'], a['pref']) for a in comfort.adults()['adults']]
        self.assertEqual(names, [('Cy', 'warmer'), ('Di', 'cooler')])
        self.assertEqual(comfort.passenger_next({'from': 'No', 'driver': 'Cy'}), {'passenger': 'Di'})
        self.assertEqual(comfort.passenger_next({'from': 'Di', 'driver': 'Cy'}), {'passenger': 'No'})


if __name__ == '__main__':
    unittest.main()
