import base64, http.client, os, sys, tempfile, threading, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'app'))
os.environ.setdefault('DATA_DIR', tempfile.mkdtemp())
import server


class SignInTests(unittest.TestCase):
    def setUp(self):
        server.FAILURES.clear()
        server.Web.auth = 'Basic ' + base64.b64encode(b'admin:right-password').decode()
        server.Web.log_message = lambda *a: None
        self.web = server.ThreadingHTTPServer(('127.0.0.1', 0), server.Web)
        threading.Thread(target=self.web.serve_forever, daemon=True).start()

    def tearDown(self):
        self.web.shutdown()
        self.web.server_close()

    def get(self, password=None, forwarded=None, extra=()):
        headers = dict(extra)
        if password:
            headers['Authorization'] = 'Basic ' + base64.b64encode(('admin:' + password).encode()).decode()
        if forwarded:
            headers['X-Forwarded-For'] = forwarded
        c = http.client.HTTPConnection('127.0.0.1', self.web.server_port)
        c.request('GET', '/car', headers=headers)
        r = c.getresponse()
        r.read()
        return r

    def test_locks_out_after_wrong_passwords(self):
        self.assertEqual(self.get('right-password').status, 200)
        for _ in range(server.MAX_FAILURES):
            self.assertEqual(self.get('wrong').status, 401)
        self.assertEqual(self.get('right-password').status, 429)

    def test_forwarded_address_is_ignored_without_a_proxy(self):
        for n in range(server.MAX_FAILURES):
            self.get('wrong', forwarded='10.0.0.%d' % n)
        self.assertEqual(self.get('wrong', forwarded='10.0.0.99').status, 429)

    def test_security_headers(self):
        self.assertEqual(self.get('right-password').getheader('Cache-Control'), 'no-store')

    def test_public_address_is_refused_without_mfa(self):
        self.assertEqual(self.get('right-password', forwarded='8.8.8.8').status, 403)
        self.assertEqual(self.get('right-password', forwarded='8.8.8.8, 192.168.1.2').status, 403)
        self.assertFalse(server.local('8.8.8.8'))
        self.assertTrue(server.local('::ffff:192.168.1.5'))
        self.assertTrue(server.local('100.100.1.1'))

    def test_behind_proxy_only_signed_in_requests_pass(self):
        os.environ['PROXY_SECRET'] = 'proxy-test'
        try:
            self.assertEqual(self.get('right-password').status, 403)
            self.assertEqual(self.get(extra={'Remote-User': 'admin'}).status, 403)
            self.assertEqual(self.get(extra={'X-Proxy-Secret': 'proxy-test'}).status, 403)
            self.assertEqual(self.get(extra={'X-Proxy-Secret': 'proxy-test', 'Remote-User': 'admin'}).status, 200)
        finally:
            del os.environ['PROXY_SECRET']


if __name__ == '__main__':
    unittest.main()
