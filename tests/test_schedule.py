import datetime as dt, os, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'app'))
os.environ.setdefault('DATA_DIR', tempfile.mkdtemp())
import car, notify, schedule

ICS = '\r\n'.join([
    'BEGIN:VCALENDAR',
    'BEGIN:VEVENT', 'UID:a', 'SUMMARY:No School - Holiday', 'DTSTART;VALUE=DATE:20270118', 'DTEND;VALUE=DATE:20270119', 'END:VEVENT',
    'BEGIN:VEVENT', 'UID:b', 'SUMMARY:Winter Break', 'DTSTART;VALUE=DATE:20261221', 'DTEND;VALUE=DATE:20270105', 'END:VEVENT',
    'BEGIN:VEVENT', 'UID:c', 'SUMMARY:Early Release', 'DTSTART;TZID=Eastern Standard Time:20270127T135000',
    'DTEND;TZID=Eastern Standard Time:20270127T155000', 'END:VEVENT',
    'BEGIN:VEVENT', 'UID:d', 'SUMMARY:Late Start', 'DTSTART;TZID=America/New_York:20270203T114000',
    'DTEND;TZID=America/New_York:20270203T155000', 'END:VEVENT',
    'BEGIN:VEVENT', 'UID:e', 'SUMMARY:Soccer practice', 'DTSTART;TZID=America/New_York:20270105T173000',
    'DTEND;TZID=America/New_York:20270105T183000', 'RRULE:FREQ=WEEKLY;BYDAY=TU,TH;UNTIL=20270131T000000Z',
    'EXDATE;TZID=America/New_York:20270112T173000', 'END:VEVENT',
    'BEGIN:VEVENT', 'UID:e', 'RECURRENCE-ID;TZID=America/New_York:20270114T173000', 'SUMMARY:Soccer practice',
    'DTSTART;TZID=America/New_York:20270114T180000', 'DTEND;TZID=America/New_York:20270114T190000', 'END:VEVENT',
    'END:VCALENDAR'])


def events():
    first, last = dt.date(2026, 12, 1), dt.date(2027, 3, 1)
    out = []
    parsed = schedule.parse(ICS)
    moved = {(e.get('uid'), e['recurrence_id']) for e in parsed if e.get('recurrence_id')}
    for e in parsed:
        for d in schedule.occurrences(e, first, last):
            if not e.get('recurrence_id') and (e.get('uid'), d) in moved:
                continue
            row = {'calendar': 'School', 'title': e['title'], 'date': d.isoformat(), 'all_day': e['all_day']}
            if e['all_day']:
                row['last'] = (d + (e['end'] - e['start']) - dt.timedelta(days=1)).isoformat()
            else:
                row['time'] = e['start'].strftime('%H:%M')
            out.append(row)
    return out


class Schedule(unittest.TestCase):
    def setUp(self):
        os.environ['TZ'] = 'America/New_York'
        if hasattr(__import__('time'), 'tzset'):
            __import__('time').tzset()
        for name in ('config.json', schedule.CFG, schedule.STATE, schedule.EVENTS, 'last.json', schedule.LOG):
            try:
                os.remove(car.path(name))
            except OSError:
                pass
        car.write_json('config.json', {'market': 'usa', 'brand': 'hyundai'})
        car.write_json('last.json', {'engine_type': 'EngineType.EV'})
        self.c = dict(schedule.config(), day_start='09:40', day_end='15:50', lat=1.0, lon=1.0, enabled=True,
                      rules=[{'match': 'no school - holiday', 'exact': True, 'kind': 'off', 'before': 0},
                             {'match': 'break', 'exact': False, 'kind': 'off', 'before': 0},
                             {'match': 'Early Release', 'exact': True, 'kind': 'early_end', 'before': 0},
                             {'match': 'Late Start', 'exact': True, 'kind': 'late_start', 'before': 0},
                             {'match': 'Soccer practice', 'exact': True, 'kind': 'trip', 'before': 25}],
                      runs=[{'name': 'Drop-off', 'leave': '09:00', 'days': [1, 1, 1, 1, 0, 0, 0], 'anchor': 'start', 'rear': True},
                            {'name': 'Pick-up', 'leave': '15:30', 'days': [1, 1, 1, 1, 1, 0, 0], 'anchor': 'end', 'rear': False}])
        self.ev = events()

    def plan(self, day):
        runs, why = schedule.day_plan(dt.date.fromisoformat(day), self.c, self.ev)
        return [(n, t.strftime('%H:%M'), r) for n, t, r, _ in runs] or why

    def test_calendar_parsing(self):
        practice = sorted(e['date'] for e in self.ev if e['title'] == 'Soccer practice')
        self.assertIn('2027-01-05', practice)
        self.assertNotIn('2027-01-12', practice)          # EXDATE
        self.assertNotIn('2027-02-02', practice)          # after UNTIL
        moved = [e for e in self.ev if e['title'] == 'Soccer practice' and e['date'] == '2027-01-14']
        self.assertEqual([e['time'] for e in moved], ['18:00'])  # the moved copy only
        self.assertEqual(sum(1 for e in self.ev if e['title'] == 'Winter Break'), 1)

    def test_routine_and_calendar(self):
        self.assertEqual(self.plan('2027-01-06'), [('Drop-off', '09:00', True), ('Pick-up', '15:30', False)])
        self.assertEqual(self.plan('2027-01-08'), [('Pick-up', '15:30', False)])       # no Friday drop-off
        self.assertEqual(self.plan('2027-01-18'), 'Day off: No School - Holiday')
        self.assertEqual(self.plan('2026-12-28'), 'Day off: Winter Break')                # contains rule, all-day span
        self.assertEqual(self.plan('2027-01-27'), [('Drop-off', '09:00', True), ('Pick-up', '13:30', False)])
        self.assertEqual(self.plan('2027-02-03'), [('Drop-off', '11:00', True), ('Pick-up', '15:30', False)])
        self.assertEqual(self.plan('2027-01-05'), [('Drop-off', '09:00', True), ('Pick-up', '15:30', False),
                                                   ('Soccer practice', '17:05', False)])
        self.assertEqual(self.plan('2027-01-09'), 'Nothing scheduled')
        self.c['active_to'] = '2027-01-10'
        self.assertEqual(self.plan('2027-01-11'), 'Outside the active period')

    def test_decide_fahrenheit_and_rear(self):
        self.c.update(rear='right', rear_level=7)
        q, text = schedule.decide(self.c, {'temp': 38, 'feels': 33, 'dew': 30}, rear=True)
        self.assertEqual(q, {'minutes': 10, 'air': 1, 'temp': 80, 'fl': 8, 'rr': 7, 'wheel': 1, 'defrost': 1})
        q, _ = schedule.decide(self.c, {'temp': 38, 'feels': 33, 'dew': 30}, rear=False)
        self.assertNotIn('rr', q)
        q, _ = schedule.decide(self.c, {'temp': 92, 'feels': 104, 'dew': 75})
        self.assertEqual((q['temp'], q['fl']), (64, 5))
        self.assertIsNone(schedule.decide(self.c, {'temp': 70, 'feels': 70, 'dew': 55})[0])
        self.assertEqual(schedule.decide(self.c, {'temp': 66, 'feels': 66, 'dew': 64})[0]['defrost'], 1)

    def test_decide_celsius(self):
        car.write_json('config.json', {'market': 'canada', 'brand': 'kia'})
        c = dict(schedule.config(), lat=1, lon=1)
        self.assertEqual(c['unit'], 'C')
        q, text = schedule.decide(c, {'temp': -5, 'feels': -10, 'dew': -8})
        self.assertEqual((q['temp'], q.get('wheel')), (26, 1))
        self.assertIn('°C', text)

    def test_enable_needs_location_and_ack_for_gas(self):
        with self.assertRaises(ValueError):
            schedule.save({'enabled': True})
        schedule.save({'lat': 10, 'lon': 10})
        car.write_json('last.json', {'engine_type': 'EngineType.ICE'})
        with self.assertRaises(ValueError):
            schedule.save({'enabled': True})
        self.assertTrue(schedule.save({'enabled': True, 'gas_ack': True})['enabled'])

    def test_runs_start_once_and_check_the_car(self):
        car.write_json(schedule.CFG, self.c)
        car.write_json(schedule.EVENTS, {'events': self.ev})
        launched = []
        for minute in (39, 40, 41):
            schedule.tick(now=dt.datetime(2027, 1, 6, 8, minute), launch=lambda *a: launched.append(a))
            for a in launched[-1:]:
                schedule.finish(a[0], 'test')
        self.assertEqual([(a[0], a[2].strftime('%H:%M')) for a in launched], [('2027-01-06 Drop-off', '09:00')])
        schedule.weather_at = lambda when, c: {'temp': 40, 'feels': 35, 'dew': 30}
        calls, alerts = [], []
        notify.send = lambda m, u=False: alerts.append(m)
        on = {'v': 'False'}

        def do(action, q):
            calls.append(action)
            if action == 'climate':
                on['v'] = 'True'
            return {'air_control_is_on': on['v'], 'engine_is_running': 'False', 'ev_battery_percentage': '70'}
        leave = dt.datetime(2027, 1, 6, 9, 0)
        schedule.execute('k1', 'Drop-off', leave, True, self.c, do=do, wait=lambda s: None)
        self.assertEqual(calls, ['status', 'climate', 'status'])
        self.assertTrue(car.read_json(schedule.STATE, {})['k1'].startswith('Started.'))
        calls.clear()
        schedule.execute('k2', 'Drop-off', leave, True, self.c, wait=lambda s: None,
                         do=lambda a, q: calls.append(a) or {'engine_is_running': 'True'})
        self.assertEqual(calls, ['status'])
        self.assertIn('being driven', car.read_json(schedule.STATE, {})['k2'])


if __name__ == '__main__':
    unittest.main()
