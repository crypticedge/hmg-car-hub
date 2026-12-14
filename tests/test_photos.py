import os, sys, tempfile, types, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'app'))
import photos


class PhotoTests(unittest.TestCase):
    def test_history_keeps_every_capture(self):
        folder = tempfile.mkdtemp()
        for minute in ('01', '02'):
            photos.save(folder, types.SimpleNamespace(
                captured_at='2026-01-01 10:%s:00-05:00' % minute, captured_at_raw=None, latitude=1.0,
                longitude=2.0, image_sizes=(4472, 720, 960, 720, 632), image_bytes=b'jpg' + minute.encode()))
        ids = [p['id'] for p in photos.listing(folder)]
        self.assertEqual(ids, ['20260101100200', '20260101100100'])
        self.assertEqual(photos.get(folder, ids[1])['image'], 'anBnMDE=')
        with self.assertRaises(RuntimeError):
            photos.get(folder, '../pass')

    def test_delete_and_retention(self):
        folder = tempfile.mkdtemp()
        for taken in ('2020-01-01 10:00:00', '2099-01-01 10:00:00', '2099-01-02 10:00:00'):
            photos.save(folder, types.SimpleNamespace(captured_at=taken, captured_at_raw=None, latitude=None,
                                                      longitude=None, image_sizes=None, image_bytes=b'x'))
        self.assertEqual(len(photos.listing(folder)), 3)
        self.assertIn('1 older removed', photos.set_keep(folder, '30')['ok'])
        photos.delete(folder, '20990101100000')
        self.assertEqual([p['id'] for p in photos.listing(folder)], ['20990102100000'])
        for bad in ('../x', '123'):
            with self.assertRaises(RuntimeError):
                photos.delete(folder, bad)


if __name__ == '__main__':
    unittest.main()
