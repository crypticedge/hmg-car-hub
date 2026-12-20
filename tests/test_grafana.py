import importlib.util, json, os, unittest

spec = importlib.util.spec_from_file_location(
    'add_to_grafana', os.path.join(os.path.dirname(__file__), '..', 'grafana', 'add-to-grafana.py'))
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


class GrafanaAddOnTests(unittest.TestCase):
    def test_without_prometheus_or_embedding(self):
        car, history, schedule, comfort = tool.dashboards('http://car:8082', 'http://feed:8083', None, True)
        self.assertEqual((car['uid'], history['uid'], schedule['uid']), ('hmg-car', 'hmg-car-history', 'hmg-schedule'))
        self.assertIn('${hub_url}/schedule', json.dumps(schedule))
        text = json.dumps([car, history, schedule])
        self.assertNotIn('prometheus', text)
        self.assertNotIn('<iframe', text)
        self.assertNotIn('hub:8083', text)
        self.assertEqual(comfort['uid'], 'hmg-comfort')
        self.assertNotIn('hub:8082', json.dumps(comfort))
        self.assertIn('http://car:8082/api/car', json.dumps(comfort))

    def test_with_prometheus(self):
        car, history, schedule, comfort = tool.dashboards('http://car:8082', 'http://feed:8083', 'mine', False)
        self.assertIn('"uid": "mine"', json.dumps(history))
        self.assertIn('<iframe', json.dumps(car))
        self.assertIn('/schedule', json.dumps(schedule))


if __name__ == '__main__':
    unittest.main()
