import unittest
from unittest.mock import MagicMock, patch

from dav import Dav


def response(status, data=b''):
    obj = MagicMock()
    obj.__enter__.return_value = obj
    obj.status = status
    obj.read.return_value = data
    return obj


class DavTests(unittest.TestCase):
    def setUp(self):
        self.client = Dav('https://example.invalid/base/', 'user', 'test')
        self.http = self.enterContext(patch('dav.HTTPSConnection'))
        self.conn = self.http.return_value
        self.enterContext(patch('dav.sleep'))

    def test_path_segments_and_existing_parent(self):
        self.conn.getresponse.side_effect = [response(405), response(201)]
        self.client.ensure(['one two', '\u2605%#'])
        calls = self.conn.request.call_args_list
        self.assertEqual([c.args for c in calls], [('MKCOL', '/base/one%20two'),
                                                     ('MKCOL', '/base/one%20two/%E2%98%85%25%23')])
        for part in ['..', '.', '/', 'a/b', '']:
            with self.assertRaises(ValueError):
                self.client.read([part])

    def test_listing_decodes_paths_and_ignores_collections(self):
        data = b'<multistatus xmlns="DAV:">'
        for href, kind in [(b'/base/a/', b'<collection/>'), (b'/base/a/b/', b'<collection/>'),
                           (b'https://example.invalid/base/a/a%20b', b''), (b'%E2%98%85', b'')]:
            data += (b'<response><href>' + href + b'</href><propstat><prop><resourcetype>' + kind +
                     b'</resourcetype><getcontentlength>19</getcontentlength></prop>'
                     b'<status>HTTP/1.1 200 OK</status></propstat></response>')
        self.conn.getresponse.return_value = response(207, data + b'</multistatus>')
        self.assertEqual(self.client.files(['a']), {'a b': 19, '\u2605': 19})
        request = self.conn.request.call_args
        self.assertEqual(request.args, ('PROPFIND', '/base/a'))
        self.assertEqual(request.kwargs['headers']['Depth'], '1')

    def test_missing_resources(self):
        self.conn.getresponse.return_value = response(404)
        self.assertIsNone(self.client.read(['x']))
        self.assertEqual(self.client.files(['y']), {})

    def test_verified_write_retries_transport_and_delayed_read(self):
        self.conn.getresponse.side_effect = [TimeoutError(), response(503), response(201),
                                             response(200, b'old'), response(200, b'new')]
        self.client.write(['x'], b'new')
        self.assertEqual([c.args[0] for c in self.conn.request.call_args_list],
                         ['PUT', 'PUT', 'PUT', 'GET', 'GET'])
        self.assertEqual(self.conn.close.call_count, 5)

    def test_readback_mismatch_and_retry_budget(self):
        self.conn.getresponse.return_value = response(200, b'old')
        with self.assertRaises(RuntimeError):
            self.client.write(['x'], b'new')
        self.assertEqual(self.conn.request.call_count, 4)
        self.conn.getresponse.return_value = response(429)
        with self.assertRaises(RuntimeError):
            self.client.read(['x'])
        self.assertEqual(self.conn.request.call_count, 7)

    def test_no_redirect_and_sanitized_errors(self):
        with self.assertRaises(ValueError):
            Dav('http://example.invalid', 'user', 'secret')
        self.conn.getresponse.return_value = response(302, b'secret')
        with self.assertRaisesRegex(RuntimeError, r'^GET failed \(HTTP 302\)$'):
            self.client.read(['secret'])
        self.assertEqual(self.conn.request.call_count, 1)

    def test_read_only_redirect_carries_no_authentication(self):
        source = response(302)
        source.getheader.return_value = 'https://cdn.example.invalid/get?sig=a'
        self.conn.getresponse.side_effect = [source, response(200, b'text')]
        client = Dav('https://example.invalid', 'a', 'b', read_hosts=['example.invalid'])
        self.assertEqual(client.read(['note']), b'text')
        download = self.conn.request.call_args
        self.assertEqual(download.args, ('GET', '/get?sig=a'))
        self.assertNotIn('Authorization', download.kwargs['headers'])
        for url in ['https://outside.invalid/file', 'http://example.invalid/file',
                    'https://otherexample.invalid/file', 'https://example.invalid:9999/file']:
            source.getheader.return_value = url
            self.conn.getresponse.side_effect = [source]
            with self.assertRaisesRegex(RuntimeError, 'Unapproved'):
                client.read(['note'])
