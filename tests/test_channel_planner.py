import os
import tempfile
import unittest
from unittest import mock

from service import channel_planner
from service.grounded import GroundedError
from service.store import Store

SRC_A = [{'title': 'A news', 'url': 'https://vertexaisearch.cloud.google.com/grounding-api-redirect/aaa'}]
SRC_B = [{'title': 'B blog', 'url': 'https://example.com/b'}]


def scan_item(vid):
    return {'video_id': vid, 'title': 'T' + vid, 'url': 'https://www.youtube.com/watch?v=' + vid, 'channel': 'C',
            'channel_url': 'https://www.youtube.com/channel/X', 'views': 50000, 'duration': 40,
            'upload_date': '20261120', 'views_per_day': 7000, 'is_short': True, 'checked_at': '2026-11-27T00:00:00+00:00'}


def package(evidence_url=None):
    ev = [{'title': 'A news', 'url': SRC_A[0]['url']}, {'title': 'vid', 'url': 'https://www.youtube.com/watch?v=v1'}]
    if evidence_url:
        ev.append({'title': 'fake', 'url': evidence_url})
    return {
        'niche': {'name': 'Cozy gaming', 'why': 'growing', 'evidence': list(ev)},
        'formula': {'topics': ['a'], 'title_patterns': ['b'], 'video_length': '30s', 'posting_rhythm': 'daily',
                    'thumbnail_style': 'bright', 'evidence': list(ev)},
        'names': [{'name': 'Cozy One', 'handle': '@CozyOne', 'reason': 'r'},
                  {'name': 'Cozy Two', 'handle': 'cozy_two', 'reason': 'r'},
                  {'name': 'Cozy Three', 'handle': '@cozy3', 'reason': 'r'},
                  {'name': 'Bad', 'handle': '!!', 'reason': 'r'}],
        'description': 'd' * 1500, 'keywords': ['k%d' % i for i in range(20)],
        'links': [{'label': 'Discord', 'suggestion': 'community'}], 'banner_idea': 'b', 'avatar_idea': 'a',
        'posting_plan': {'shorts_per_day': 2, 'long_per_week': 1, 'best_times_hint': 'evenings'},
        'alternatives': [{'niche': 'x', 'why': 'y'}, {'niche': 'z', 'why': 'w'}],
    }


class PlannerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {'DATABASE_URL': ''}, clear=False)
        env.start(); self.addCleanup(env.stop)
        self.store = Store(self.tmp.name)
        self.planner = channel_planner.Planner(self.store)
        self.searches = [{'text': 'viral cozy gaming', 'sources': SRC_A, 'tokens': 10},
                         {'text': 'top channels', 'sources': SRC_B, 'tokens': 10}]
        self.patch('service.editorial.vision_settings', return_value=('SECRETKEY123', ['gemini-2.5-flash'], None))
        self.search = self.patch('service.grounded.search', side_effect=self.searches)
        self.scan = self.patch('service.youtube_scan.scan', return_value=[scan_item('v1'), scan_item('v2')])
        self.check = self.patch('service.handles.check', side_effect=lambda h: {'handle': h, 'status': 'appears_free'})
        self.generate = self.patch('studio.gemini.generate', return_value=(package(), 1, 1))

    def patch(self, target, **kw):
        if target.startswith('studio.'):
            from service.studio_runtime import configure
            configure()
        p = mock.patch(target, **kw)
        m = p.start(); self.addCleanup(p.stop)
        return m

    def run_plan(self, interest='cozy games'):
        task = self.planner.create_task(interest)
        self.planner.run(task, interest)
        return self.planner.status(task)

    def urls(self, result):
        return [e['url'] for e in result['niche']['evidence'] + result['formula']['evidence']]

    def test_full_package_saved(self):
        st = self.run_plan()
        self.assertEqual(st['status'], 'complete')
        r = st['result']
        self.assertTrue(3 <= len(r['names']) <= 5)
        self.assertTrue(all('handle_status' in n for n in r['names']))
        allowed = {s['url'] for s in SRC_A + SRC_B} | {'https://www.youtube.com/watch?v=v1', 'https://www.youtube.com/watch?v=v2'}
        self.assertTrue(set(self.urls(r)) <= allowed)
        self.assertLessEqual(len(r['description']), 1000)
        self.assertLessEqual(len(r['keywords']), 15)
        self.assertEqual(r['posting_plan']['basis'], 'similar channels')
        self.assertLessEqual(len(r['example_videos']), 10)
        self.assertEqual(self.scan.call_count, 2)
        self.assertTrue(any('#shorts' in c.args[0] for c in self.scan.call_args_list))

    def test_invented_urls_removed(self):
        self.generate.return_value = (package('https://invented.example/x'), 1, 1)
        r = self.run_plan()['result']
        self.assertNotIn('https://invented.example/x', self.urls(r))
        self.assertIn(SRC_A[0]['url'], self.urls(r))

    def test_plan_without_key_raises_friendly(self):
        with mock.patch('service.editorial.vision_settings', return_value=('', ['m'], None)):
            with self.assertRaises(ValueError) as ctx:
                self.planner.start('x', confirm=True)
        self.assertIn('Gemini', str(ctx.exception))
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM planner_tasks').fetchone()[0], 0)

    def test_plan_with_no_videos_warns(self):
        self.scan.return_value = []
        st = self.run_plan()
        self.assertEqual(st['status'], 'complete')
        self.assertIn('no YouTube evidence found', ' '.join(st['result']['warnings']))

    def test_quota_midway_partial(self):
        self.search.side_effect = [self.searches[0], GroundedError('quota', 'quota')]
        st = self.run_plan()
        self.assertEqual(st['status'], 'partial')
        self.assertTrue(st['result']['niche']['name'])

    def test_partial_package(self):
        self.generate.side_effect = ValueError('invalid JSON')
        st = self.run_plan()
        self.assertEqual(st['status'], 'partial')
        self.assertEqual(self.generate.call_count, 2)
        self.assertTrue(st['result']['niche']['name'])

    def test_generate_failure_logged(self):
        self.generate.side_effect = ValueError('invalid JSON')
        with self.assertLogs('service.channel_planner', level='ERROR') as logs:
            self.run_plan()
        self.assertEqual(len(logs.records), 2)
        self.assertNotIn('SECRETKEY123', ' '.join(logs.output))

    def test_handles_stored_without_at(self):
        r = self.run_plan()['result']
        self.assertEqual([n['handle'] for n in r['names']], ['cozyone', 'cozy_two', 'cozy3'])

    def test_empty_models_raises_friendly(self):
        with mock.patch('service.editorial.vision_settings', return_value=('key', [], None)):
            with self.assertRaises(ValueError) as ctx:
                self.planner.start('x', confirm=True)
        self.assertIn('Gemini', str(ctx.exception))

    def test_confirm_needed(self):
        with mock.patch.dict(os.environ, {'GEMINI_DAILY_TOKENS': '20000'}), \
                mock.patch.object(channel_planner.threading, 'Thread') as thread:
            with self.assertRaises(channel_planner.ConfirmNeeded):
                self.planner.start('x')
            out = self.planner.start('x', confirm=True)
        self.assertEqual(out['status'], 'processing')
        thread.return_value.start.assert_called_once()
        channel_planner.SLOT.release()

    def test_busy_raises_planner_busy(self):
        self.assertTrue(channel_planner.SLOT.acquire(blocking=False))
        try:
            with self.assertRaises(channel_planner.PlannerBusy):
                self.planner.start('x', confirm=True)
        finally:
            channel_planner.SLOT.release()

    def test_owner_scoping(self):
        pid = self.planner.save({'niche': {'name': 'n'}}, 'Mine', owner='A')
        self.assertEqual(self.planner.list('B'), [])
        self.assertFalse(self.planner.delete(pid, 'B'))
        self.assertNotEqual(self.planner.save({}, 'x', pid, 'B'), pid)
        self.planner.link(pid, 'UC1', 'B')
        self.assertIsNone(self.planner.list('A')[0]['channel_id'])
        task = self.planner.create_task('x', 'A')
        self.assertIsNotNone(self.planner.status(task, 'A'))
        self.assertIsNone(self.planner.status(task, 'B'))
        self.assertTrue(self.planner.delete(pid, 'A'))

    def test_owner_column_migrated(self):
        import sqlite3
        root = tempfile.mkdtemp()
        self.addCleanup(__import__('shutil').rmtree, root, True)
        Store(root)
        db = sqlite3.connect(os.path.join(root, 'shortlist.db') if os.path.exists(os.path.join(root, 'shortlist.db')) else Store(root).db)
        db.executescript('DROP TABLE channel_packages; CREATE TABLE channel_packages (id TEXT PRIMARY KEY, name TEXT, created REAL, updated REAL, package TEXT, channel_id TEXT);')
        db.commit(); db.close()
        store = Store(root)
        self.assertEqual(channel_planner.Planner(store).list('A'), [])

    def test_packages_crud(self):
        pid = self.planner.save({'niche': {'name': 'n'}}, 'My plan')
        self.assertEqual([p['id'] for p in self.planner.list()], [pid])
        self.assertEqual(self.planner.save({'niche': {'name': 'm'}}, 'Renamed', pid), pid)
        self.assertEqual(self.planner.list()[0]['name'], 'Renamed')
        self.planner.link(pid, 'UC123')
        self.assertEqual(self.planner.list()[0]['channel_id'], 'UC123')
        self.planner.delete(pid)
        self.assertEqual(self.planner.list(), [])


if __name__ == '__main__':
    unittest.main()
