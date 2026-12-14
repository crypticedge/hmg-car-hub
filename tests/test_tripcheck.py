import os, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'app'))
import tripcheck


class TripCheckTests(unittest.TestCase):
    def test_runs_on_the_chosen_interval_without_retrying_failures(self):
        folder, calls = tempfile.mkdtemp(), []

        def fail():
            calls.append(1)
            raise RuntimeError('offline')
        for now in (100000, 100060, 100000 + 3 * 3600):
            tripcheck.tick(folder, fail, now)
        self.assertEqual(len(calls), 2)

    def test_setting(self):
        folder, calls = tempfile.mkdtemp(), []
        tripcheck.set_hours(folder, '0')
        tripcheck.tick(folder, lambda: calls.append(1), 10 ** 9)
        self.assertEqual(calls, [])
        with self.assertRaises(RuntimeError):
            tripcheck.set_hours(folder, '5')


if __name__ == '__main__':
    unittest.main()
