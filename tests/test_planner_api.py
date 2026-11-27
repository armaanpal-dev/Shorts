import io
import json
import tempfile
import unittest
from unittest.mock import patch

from service import channel_planner
from service.api import API


class PlannerApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.api = API(self.tmp.name)

    def call(self, path, value=None, method='POST'):
        body = json.dumps(value if value is not None else {}).encode()
        env = {'REQUEST_METHOD': method, 'PATH_INFO': path, 'REMOTE_ADDR': '127.0.0.1',
               'CONTENT_TYPE': 'application/json', 'CONTENT_LENGTH': str(len(body)), 'wsgi.input': io.BytesIO(body)}
        out = {}

        def start(code, headers):
            out['code'] = int(code[:3])
        out['body'] = json.loads(b''.join(self.api(env, start)))
        return out

    def test_estimate(self):
        with patch.object(channel_planner.Planner, 'estimate', return_value={'tokens': 5, 'percent_of_daily': 1}) as m:
            r = self.call('/api/planner/estimate', {'interest': 'cooking'})
        self.assertEqual((r['code'], r['body']), (200, {'tokens': 5, 'percent_of_daily': 1}))
        m.assert_called_once_with('cooking')

    def test_start_and_confirm(self):
        with patch.object(channel_planner.Planner, 'start', return_value={'status': 'processing', 'task_id': 'a' * 32}) as m:
            r = self.call('/api/planner/start', {'interest': 'cooking', 'confirm': True})
        self.assertEqual((r['code'], r['body']['task_id']), (200, 'a' * 32))
        m.assert_called_once_with('cooking', True)
        with patch.object(channel_planner.Planner, 'start', side_effect=channel_planner.ConfirmNeeded(70)):
            r = self.call('/api/planner/start', {'interest': 'x'})
        self.assertEqual(r['code'], 409)
        self.assertEqual((r['body']['percent'], r['body']['needs_confirm']), (70, True))
        self.assertIn('error', r['body'])

    def test_start_errors(self):
        with patch.object(channel_planner.Planner, 'start', side_effect=channel_planner.PlannerBusy('busy')):
            self.assertEqual(self.call('/api/planner/start', {'interest': 'x'})['code'], 429)
        with patch.object(channel_planner.Planner, 'start', side_effect=ValueError('no key')):
            self.assertEqual(self.call('/api/planner/start', {'interest': 'x'})['code'], 400)
        for bad in ('a' * 121, 'one\ntwo', '<b>', 5):
            self.assertEqual(self.call('/api/planner/start', {'interest': bad})['code'], 400)
            self.assertEqual(self.call('/api/planner/estimate', {'interest': bad})['code'], 400)

    def test_status(self):
        task = 'b' * 32
        with patch.object(channel_planner.Planner, 'status', return_value={'status': 'processing', 'message': 'm', 'result': None}):
            self.assertEqual(self.call('/api/planner/status', {'task_id': task})['code'], 200)
        with patch.object(channel_planner.Planner, 'status', return_value=None):
            self.assertEqual(self.call('/api/planner/status', {'task_id': task})['code'], 404)
        self.assertEqual(self.call('/api/planner/status', {'task_id': 'nope'})['code'], 400)
        self.assertEqual(self.call('/api/planner/status', {})['code'], 400)

    def test_packages(self):
        pkg = {'niche': {'name': 'n'}}
        r = self.call('/api/planner/packages', {'name': 'Plan', 'package': pkg})
        self.assertEqual(r['code'], 200)
        pid = r['body']['id']
        r = self.call('/api/planner/packages', method='GET')
        self.assertEqual(r['code'], 200)
        self.assertEqual([p['id'] for p in r['body']['packages']], [pid])
        r = self.call('/api/planner/packages', {'name': 'New', 'package': pkg, 'id': pid})
        self.assertEqual(r['body']['id'], pid)
        self.assertEqual(self.call('/api/planner/packages', method='GET')['body']['packages'][0]['name'], 'New')
        self.assertEqual(self.call('/api/planner/packages/delete', {'id': pid}), {'code': 200, 'body': {'ok': True}})
        self.assertEqual(self.call('/api/planner/packages', method='GET')['body']['packages'], [])

    def test_package_validation(self):
        big = {'x': 'y' * 200_001}
        self.assertEqual(self.call('/api/planner/packages', {'name': 'Plan', 'package': big})['code'], 400)
        self.assertEqual(self.call('/api/planner/packages', {'name': '', 'package': {}})['code'], 400)
        self.assertEqual(self.call('/api/planner/packages', {'name': 'n' * 81, 'package': {}})['code'], 400)
        self.assertEqual(self.call('/api/planner/packages', {'name': 'ok', 'package': 'str'})['code'], 400)
        self.assertEqual(self.call('/api/planner/packages', {'name': 'ok', 'package': {}, 'id': 'bad'})['code'], 400)
        self.assertEqual(self.call('/api/planner/packages/delete', {'id': 'bad'})['code'], 400)


if __name__ == '__main__':
    unittest.main()
