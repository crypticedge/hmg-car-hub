import os, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'app'))
os.environ.setdefault('DATA_DIR', tempfile.mkdtemp())
import car

RECORD = {'steeringWheelHeatCapable': 'YES', 'sideMirrorHeatCapable': 'YES', 'rearWindowHeatCapable': 'YES',
          'vin': 'SHOULD-NOT-APPEAR',
          'additionalVehicleDetails': {'frunkOption': 'Y', 'v2GOption': 'N', 'minTemp': 62, 'maxTemp': 82},
          'seatConfigurations': {'seatConfigs': [
              {'seatLocationID': '1', 'heatingCapable': 'YES', 'ventCapable': 'YES'},
              {'seatLocationID': '3', 'heatingCapable': 'YES', 'ventCapable': 'NO'}]}}


class EquipmentTests(unittest.TestCase):
    def tearDown(self):
        if os.path.exists(car.path('equipment.json')):
            os.remove(car.path('equipment.json'))

    def test_reads_record_without_identifiers(self):
        eq = car.equipment(RECORD)
        self.assertEqual(eq['seats']['rl'], {'heat': True, 'cool': False})
        features = dict(eq['features'])
        self.assertEqual(features['Front trunk'], car.APP_ONLY)
        self.assertEqual(features['Vehicle-to-grid (V2G)'], car.ABSENT)
        self.assertEqual(features['Rear seat ventilation'], car.ABSENT)
        self.assertNotIn('SHOULD-NOT-APPEAR', str(eq))

    def test_states_never_guess(self):
        record = {'additionalVehicleDetails': {'frunkOption': 'Y', 'chargePortDoorOption': 'Y',
                                               'enableValetActivate': 'Y'}}
        pods = {n: s for n, s, _ in car.states(record, {'hoodOpen': True, 'evStatus': {'chargePortDoorOpen': 2}})}
        self.assertEqual(pods, {'Front trunk': 'risk', 'Charge port door': 'off', 'Valet mode': 'unknown'})
        self.assertEqual({s for _, s, _ in car.states(record, {})}, {'unknown'})

    def test_rejects_a_seat_option_the_car_lacks(self):
        car.write_json('equipment.json', car.equipment(RECORD))
        self.assertRaisesRegex(ValueError, 'does not report', car.climate_options, {'rl': '4'})
        self.assertEqual(car.climate_options({'rl': '7', 'fl': '4'}).rear_left_seat, 7)


if __name__ == '__main__':
    unittest.main()
