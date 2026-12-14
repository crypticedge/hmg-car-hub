import datetime, os, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'app'))
os.environ.setdefault('DATA_DIR', tempfile.mkdtemp())
import dogmode


class World:
    """A fake car and clock."""
    def __init__(self):
        self.now, self.on_until, self.calls, self.alerts = 1_000_000.0, 0, [], []
        self.fail, self.battery, self.ignore_starts = None, '80', False

    def wait(self, seconds):
        self.now += seconds

    def do(self, action, q):
        self.calls.append((action, self.now))
        if self.fail:
            raise RuntimeError(self.fail)
        if action == 'climate' and not self.ignore_starts:
            self.on_until = self.now + q['minutes'] * 60
        if action == 'stop':
            self.on_until = 0
        stamp = datetime.datetime.fromtimestamp(self.now).astimezone().isoformat()
        return {'air_control_is_on': str(self.now < self.on_until), 'odometer': '10',
                'ev_battery_percentage': self.battery, 'last_updated_at': stamp}

    def session(self, hours=2, segment=60):
        return dogmode.Session(70, hours, segment, do=self.do, clock=lambda: self.now, wait=self.wait,
                               send=lambda text, urgent: self.alerts.append((text, urgent)))

    def said(self, text):
        return any(text in a for a, _ in self.alerts)


class DogModeTests(unittest.TestCase):
    def test_renews_and_finishes(self):
        w = World()
        w.session(hours=2).run()
        self.assertEqual([c[0] for c in w.calls].count('climate'), 3)
        self.assertTrue(w.said('ends in') and w.said('finished'))
        self.assertFalse(w.said('problem'))

    def test_alerts_and_gives_up_when_start_never_takes(self):
        w = World()
        w.ignore_starts = True
        w.session().run()
        self.assertTrue(w.said('FAILED and gave up'))
        self.assertEqual([c[0] for c in w.calls].count('climate'), dogmode.RETRIES + 1)

    def test_a_failed_check_does_not_stop_climate(self):
        w = World()
        real, broken = w.do, {'left': 1}
        def flaky(action, q):
            if action == 'status' and broken['left'] and w.now > 1_000_300:
                broken['left'] = 0
                raise RuntimeError('network down')
            return real(action, q)
        w.do = flaky
        w.session(hours=0.75).run()
        self.assertTrue(w.said('network down') and w.said('contact restored'))
        self.assertNotIn('stop', [c[0] for c in w.calls])
        self.assertEqual([c[0] for c in w.calls].count('climate'), 1)

    def test_blocked_account_gives_up_at_once(self):
        w = World()
        w.fail = 'Stopped to protect your account and PIN'
        w.session().run()
        self.assertTrue(w.said('Climate may be OFF'))
        self.assertEqual(len(w.calls), 1)

    def test_low_battery_alerts_without_stopping_climate(self):
        w = World()
        w.battery = '20'
        w.session(hours=0.5).run()
        self.assertTrue(w.said('battery is at 20%'))
        self.assertNotIn('stop', [c[0] for c in w.calls])

    def test_needs_acknowledgement_and_tested_alerts(self):
        self.assertRaisesRegex(ValueError, 'Tick the box', dogmode.start, {})
        self.assertRaisesRegex(ValueError, 'test alert', dogmode.start, {'ack': True})


if __name__ == '__main__':
    unittest.main()
