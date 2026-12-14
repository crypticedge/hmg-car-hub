import unittest

from test_dogmode import World, dogmode


class LongRunTests(unittest.TestCase):
    def run_for(self, world, minutes):
        session = dogmode.LongRun({'temp': '70'}, minutes / 60, 30, do=world.do, clock=lambda: world.now,
                                  wait=world.wait, send=lambda t, u: world.alerts.append((t, u)))
        session.run()
        return [c[0] for c in world.calls]

    def test_chains_blocks_without_sending_stop(self):
        calls = self.run_for(World(), 90)
        self.assertEqual(calls.count('climate'), 3)
        self.assertNotIn('stop', calls)

    def test_no_tiny_extra_block(self):
        self.assertEqual(self.run_for(World(), 31).count('climate'), 1)

    def test_does_not_restart_climate_that_was_stopped(self):
        world = World()
        real = world.wait

        def stopped_in_app(seconds):
            real(seconds)
            if world.now > 1_000_900:
                world.on_until = 0

        world.wait = stopped_in_app
        self.assertEqual(self.run_for(world, 90).count('climate'), 1)
        self.assertTrue(world.said('not restarted'))


if __name__ == '__main__':
    unittest.main()
