import io
import json
import tempfile
import unittest
from unittest.mock import patch

from service.api import API
from service.research import feed_items, research, validate_interest, ResearchUnavailable


class ResearchTests(unittest.TestCase):
    def test_feed_parsing_and_validation(self):
        xml = b'<rss><channel><item><title>Useful guide</title><link>https://example.com/guide</link><pubDate>Wed, 28 Oct 2026 10:00:00 GMT</pubDate><source>Example</source></item><item><title>Unsafe</title><link>javascript:alert(1)</link></item></channel></rss>'
        self.assertEqual(feed_items(xml), [{'title': 'Useful guide', 'url': 'https://example.com/guide', 'source': 'Example', 'date': '2026-10-28'}])
        self.assertEqual(validate_interest('  home  cooking  '), 'home cooking')
        with self.assertRaises(ValueError):
            validate_interest('one\ntwo')

    def test_research_selects_supported_niche_and_fails_closed(self):
        def feed(kind, query):
            if 'beginner guide' in query:
                return [{'title': 'Photography guide', 'url': 'https://example.com/one', 'source': 'Example', 'date': None}]
            return []
        with patch('service.research.fetch_feed', side_effect=feed):
            result = research('photography')
        self.assertEqual(result['recommendation']['niche'], 'photography for beginners')
        self.assertEqual(result['recommendation']['channel_title'], 'photography Made Simple')
        self.assertTrue(result['recommendation']['sources'])
        with patch('service.research.fetch_feed', return_value=[]):
            with self.assertRaises(ResearchUnavailable):
                research()

    def test_api_cache_and_daily_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = API(tmp)
            def call(interest):
                body = json.dumps({'interest': interest}).encode()
                env = {'REQUEST_METHOD': 'POST', 'PATH_INFO': '/api/channel-research', 'REMOTE_ADDR': '127.0.0.1',
                       'CONTENT_TYPE': 'application/json', 'CONTENT_LENGTH': str(len(body)), 'wsgi.input': io.BytesIO(body)}
                response = {}
                def start(code, headers): response['code'] = int(code[:3])
                response['body'] = b''.join(api(env, start))
                return response
            fake = {'checked_at': '2026-10-28T10:00:00+00:00', 'recommendation': {'niche': 'test'}, 'alternatives': []}
            with patch('service.api.research', return_value=fake) as scan:
                self.assertEqual(call('gardening')['code'], 200)
                self.assertEqual(call('Gardening')['code'], 200)
                self.assertEqual(scan.call_count, 1)
                self.assertEqual(call('bad\ninput')['code'], 400)
                for i in range(1, 8):
                    self.assertEqual(call(f'topic {i}')['code'], 200)
                self.assertEqual(call('one more')['code'], 429)


if __name__ == '__main__':
    unittest.main()
