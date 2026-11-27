import hashlib
import io
import json
import tempfile
import unittest
from unittest.mock import patch

from service import channel_planner, channel_profile, suggestions, youtube
from service.api import API

T1, T2 = 'a' * 40, 'b' * 40
CONN = {'channel': {'id': 'UC1'}, 'access_token': 'x'}
OWNER1 = hashlib.sha256(T1.encode()).hexdigest()


class PickApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.api = API(self.tmp.name)
        p = patch.object(youtube.Connections, 'get', return_value=CONN)
        self.get = p.start()
        self.addCleanup(p.stop)

    def call(self, path, value=None, token=T1):
        body = json.dumps(value if value is not None else {}).encode()
        env = {'REQUEST_METHOD': 'POST', 'PATH_INFO': path, 'REMOTE_ADDR': '127.0.0.1',
               'CONTENT_TYPE': 'application/json', 'CONTENT_LENGTH': str(len(body)), 'wsgi.input': io.BytesIO(body)}
        if token:
            env['HTTP_AUTHORIZATION'] = 'Bearer ' + token
        out = {}

        def start(code, headers):
            out['code'] = int(code[:3])
        out['body'] = json.loads(b''.join(self.api(env, start)))
        return out

    def test_auth_required(self):
        for path in ('/api/channel/profile', '/api/channel/link-package', '/api/suggestions/estimate',
                     '/api/suggestions/start', '/api/suggestions/status', '/api/suggestions/latest'):
            self.assertEqual(self.call(path, {}, token=None)['code'], 401, path)

    def test_profile(self):
        with patch.object(channel_profile.Profiles, 'get', return_value={'ok': 1}) as m:
            r = self.call('/api/channel/profile', {'connection_id': 'c', 'refresh': True})
        self.assertEqual((r['code'], r['body']), (200, {'ok': 1}))
        m.assert_called_once_with(CONN, OWNER1, True)

    def test_expired(self):
        self.get.side_effect = youtube.ConnectionExpired('gone')
        for path, extra in (('/api/channel/profile', {}), ('/api/suggestions/start', {'size': 7}),
                            ('/api/suggestions/latest', {})):
            r = self.call(path, dict(extra, connection_id='c'))
            self.assertEqual((r['code'], r['body']), (401, {'error': 'Reconnect your channel.', 'reconnect': True}), path)

    def test_link_package(self):
        pid = self.call('/api/planner/packages', {'name': 'P', 'package': {'niche': {}}})['body']['id']
        with patch.object(channel_profile.Profiles, 'get', return_value={'linked': 1}):
            r = self.call('/api/channel/link-package', {'connection_id': 'c', 'package_id': pid})
            self.assertEqual((r['code'], r['body']), (200, {'linked': 1}))
            self.assertEqual(self.call('/api/channel/link-package', {'connection_id': 'c', 'package_id': pid}, token=T2)['code'], 404)
            self.assertEqual(self.call('/api/channel/link-package', {'connection_id': 'c', 'package_id': 'f' * 32})['code'], 404)
        self.assertEqual(self.call('/api/channel/link-package', {'connection_id': 'c', 'package_id': 'bad'})['code'], 400)

    def test_estimate_and_size(self):
        with patch.object(suggestions.Suggestions, 'estimate', return_value={'tokens': 1}) as m:
            r = self.call('/api/suggestions/estimate', {'size': 14})
        self.assertEqual((r['code'], r['body']), (200, {'tokens': 1}))
        m.assert_called_once_with(14)
        for bad in (5, '7', True, None):
            self.assertEqual(self.call('/api/suggestions/estimate', {'size': bad})['code'], 400)
            self.assertEqual(self.call('/api/suggestions/start', {'connection_id': 'c', 'size': bad})['code'], 400)

    def test_start(self):
        with patch.object(suggestions.Suggestions, 'start', return_value={'status': 'processing', 'task_id': 'a' * 32}) as m:
            r = self.call('/api/suggestions/start', {'connection_id': 'c', 'size': 7, 'confirm': True})
        self.assertEqual((r['code'], r['body']['task_id']), (200, 'a' * 32))
        m.assert_called_once_with(CONN, OWNER1, 7, True)
        with patch.object(suggestions.Suggestions, 'start', side_effect=channel_planner.ConfirmNeeded(70)):
            r = self.call('/api/suggestions/start', {'connection_id': 'c', 'size': 7})
        self.assertEqual((r['code'], r['body']['percent'], r['body']['needs_confirm']), (409, 70, True))
        with patch.object(suggestions.Suggestions, 'start', side_effect=channel_planner.PlannerBusy('busy')):
            self.assertEqual(self.call('/api/suggestions/start', {'connection_id': 'c', 'size': 7})['code'], 429)
        with patch.object(suggestions.Suggestions, 'start', side_effect=ValueError('no key')):
            self.assertEqual(self.call('/api/suggestions/start', {'connection_id': 'c', 'size': 7})['code'], 400)

    def test_start_limiter_and_release(self):
        with patch.dict('os.environ', {'AI_RESEARCH_CHANNEL_LIMIT': '2'}):
            with patch.object(suggestions.Suggestions, 'start', side_effect=channel_planner.ConfirmNeeded(70)):
                for _ in range(4):  # failed starts release their slot
                    self.assertEqual(self.call('/api/suggestions/start', {'connection_id': 'c', 'size': 7})['code'], 409)
            with patch.object(suggestions.Suggestions, 'start', return_value={'status': 'processing', 'task_id': 'a' * 32}):
                self.assertEqual(self.call('/api/suggestions/start', {'connection_id': 'c', 'size': 7})['code'], 200)
                self.assertEqual(self.call('/api/suggestions/start', {'connection_id': 'c', 'size': 7})['code'], 200)
                self.assertEqual(self.call('/api/suggestions/start', {'connection_id': 'c', 'size': 7})['code'], 429)

    def test_status(self):
        task = 'b' * 32
        with patch.object(suggestions.Suggestions, 'status', return_value={'status': 'processing', 'message': 'm', 'result': None}) as m:
            self.assertEqual(self.call('/api/suggestions/status', {'task_id': task})['code'], 200)
        m.assert_called_once_with(task, OWNER1)
        with patch.object(suggestions.Suggestions, 'status', return_value=None):
            self.assertEqual(self.call('/api/suggestions/status', {'task_id': task}, token=T2)['code'], 404)
        self.assertEqual(self.call('/api/suggestions/status', {'task_id': 'nope'})['code'], 400)

    def test_latest(self):
        with patch.object(suggestions.Suggestions, 'latest', return_value={'items': []}) as m:
            r = self.call('/api/suggestions/latest', {'connection_id': 'c'})
        self.assertEqual((r['code'], r['body']), (200, {'items': []}))
        m.assert_called_once_with('UC1', OWNER1)
        with patch.object(suggestions.Suggestions, 'latest', return_value=None):
            self.assertEqual(self.call('/api/suggestions/latest', {'connection_id': 'c'})['code'], 404)


if __name__ == '__main__':
    unittest.main()
