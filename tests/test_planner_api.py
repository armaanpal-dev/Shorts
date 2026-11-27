import hashlib
import io
import json
import tempfile
import unittest
from unittest.mock import patch

from service import channel_planner
from service.api import API


T1, T2 = 'a' * 40, 'b' * 40


class PlannerApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.api = API(self.tmp.name)

    def call(self, path, value=None, method='POST', token=T1):
        body = json.dumps(value if value is not None else {}).encode()
        env = {'REQUEST_METHOD': method, 'PATH_INFO': path, 'REMOTE_ADDR': '127.0.0.1',
               'CONTENT_TYPE': 'application/json', 'CONTENT_LENGTH': str(len(body)), 'wsgi.input': io.BytesIO(body)}
        if token:
            env['HTTP_AUTHORIZATION'] = 'Bearer ' + token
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
        m.assert_called_once_with('cooking', True, hashlib.sha256(T1.encode()).hexdigest())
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

    def test_auth_required(self):
        for path, method in (('/api/planner/packages', 'GET'), ('/api/planner/packages', 'POST'),
                             ('/api/planner/packages/delete', 'POST'), ('/api/planner/start', 'POST'),
                             ('/api/planner/status', 'POST')):
            self.assertEqual(self.call(path, {}, method, token=None)['code'], 401)
            self.assertEqual(self.call(path, {}, method, token='short')['code'], 401)
            self.assertEqual(self.call(path, {}, method, token='bad token!' * 5)['code'], 401)

    def test_packages_isolated_between_tokens(self):
        pid = self.call('/api/planner/packages', {'name': 'Mine', 'package': {}})['body']['id']
        self.assertEqual(self.call('/api/planner/packages', method='GET', token=T2)['body']['packages'], [])
        self.assertEqual(self.call('/api/planner/packages/delete', {'id': pid}, token=T2)['code'], 404)
        other = self.call('/api/planner/packages', {'name': 'Hijack', 'package': {}, 'id': pid}, token=T2)['body']['id']
        self.assertNotEqual(other, pid)
        mine = self.call('/api/planner/packages', method='GET')['body']['packages']
        self.assertEqual([(p['id'], p['name']) for p in mine], [(pid, 'Mine')])

    def test_status_scoped_to_starter(self):
        with patch.object(channel_planner.Planner, 'start', side_effect=lambda i, c, owner: self.planner_start(i, owner)):
            task = self.call('/api/planner/start', {'interest': 'x'})['body']['task_id']
        self.assertEqual(self.call('/api/planner/status', {'task_id': task})['code'], 200)
        self.assertEqual(self.call('/api/planner/status', {'task_id': task}, token=T2)['code'], 404)

    def planner_start(self, interest, owner):
        return {'status': 'processing', 'task_id': self.api.planner.create_task(interest, owner)}

    def test_start_rate_limited(self):
        with patch.dict('os.environ', {'AI_RESEARCH_CHANNEL_LIMIT': '2', 'AI_RESEARCH_DAILY_LIMIT': '20'}),                 patch.object(channel_planner.Planner, 'start', return_value={'status': 'processing', 'task_id': 'a' * 32}) as m:
            codes = [self.call('/api/planner/start', {'interest': 'x'})['code'] for _ in range(3)]
        self.assertEqual(codes, [200, 200, 429])
        self.assertEqual(m.call_count, 2)
        with patch.dict('os.environ', {'AI_RESEARCH_DAILY_LIMIT': '2'}),                 patch.object(channel_planner.Planner, 'start', return_value={'status': 'processing', 'task_id': 'a' * 32}):
            self.assertEqual(self.call('/api/planner/start', {'interest': 'x'})['code'], 429)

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
