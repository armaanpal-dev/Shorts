import unittest
from unittest import mock

from service import grounded


def resp(status=200, data=None):
    r = mock.Mock()
    r.status_code = status
    r.json.return_value = data or {}
    r.content = b'{}'
    return r


def ok(chunks, parts=None, tokens=0):
    return {'candidates': [{'content': {'parts': parts or [{'text': 'A'}, {'text': 'B'}]},
                            'groundingMetadata': {'groundingChunks': chunks}}],
            'usageMetadata': {'totalTokenCount': tokens}}


class GroundedTests(unittest.TestCase):
    def call(self, response):
        with mock.patch('service.grounded.httpx.post', return_value=response) as post:
            try:
                return grounded.search('q', key='k', model='gemini-2.5-flash'), post
            finally:
                self.post = post

    def test_sends_google_search_tool(self):
        _, post = self.call(resp(200, ok([{'web': {'uri': 'https://x.com', 'title': 'X'}}])))
        args, kwargs = post.call_args
        self.assertTrue(args[0].endswith(':generateContent'))
        self.assertEqual(kwargs['json']['tools'], [{'google_search': {}}])
        self.assertNotIn('responseSchema', str(kwargs['json']))
        self.assertEqual(kwargs['headers']['x-goog-api-key'], 'k')

    def test_parses_text_and_sources(self):
        out, _ = self.call(resp(200, ok([{'web': {'uri': 'https://x.com', 'title': 'X'}}], tokens=42)))
        self.assertEqual(out['text'], 'AB')
        self.assertEqual(out['sources'], [{'title': 'X', 'url': 'https://x.com'}])
        self.assertEqual(out['tokens'], 42)

    def test_drops_non_https_sources(self):
        out, _ = self.call(resp(200, ok([{'web': {'uri': 'http://a.com', 'title': 'a'}},
                                         {'web': {'uri': 'javascript:alert(1)', 'title': 'b'}},
                                         {'web': {'uri': 'https://ok.com', 'title': 'ok'}}])))
        self.assertEqual([s['url'] for s in out['sources']], ['https://ok.com'])

    def test_dedupes_caps_and_truncates(self):
        chunks = [{'web': {'uri': 'https://x.com', 'title': 'T' * 300}}] * 2
        chunks += [{'web': {'uri': f'https://s{i}.com', 'title': 's'}} for i in range(30)]
        out, _ = self.call(resp(200, ok(chunks)))
        self.assertEqual(len(out['sources']), 20)
        self.assertEqual(len(out['sources'][0]['title']), 180)

    def test_429_raises_quota(self):
        with self.assertRaises(grounded.GroundedError) as c:
            self.call(resp(429))
        self.assertEqual(c.exception.kind, 'quota')

    def test_403_raises_auth(self):
        with self.assertRaises(grounded.GroundedError) as c:
            self.call(resp(403))
        self.assertEqual(c.exception.kind, 'auth')

    def test_network_and_empty(self):
        import httpx
        with mock.patch('service.grounded.httpx.post', side_effect=httpx.ConnectError('x')):
            with self.assertRaises(grounded.GroundedError) as c:
                grounded.search('q', key='k', model='m')
        self.assertEqual(c.exception.kind, 'network')
        with self.assertRaises(grounded.GroundedError) as c:
            self.call(resp(200, {'candidates': []}))
        self.assertEqual(c.exception.kind, 'empty')

    def test_estimate_tokens(self):
        self.assertEqual(grounded.estimate_tokens(3), 18000)


if __name__ == '__main__':
    unittest.main()
