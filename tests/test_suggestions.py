import os
import tempfile
import unittest
from unittest import mock

from service import llm, suggestions, youtube
from service.channel_planner import ConfirmNeeded, PlannerBusy
from service.store import Store

CONN = {'channel': {'id': 'UCme'}, 'access_token': 't'}
PROFILE = {'channel': {'id': 'UCme', 'title': 'Me'}, 'search_queries': ['cats'], 'niche': 'cats', 'audience': 'a',
           'what_works': [], 'is_new': False, 'best_hours': [18], 'best_hours_tz': 'utc'}


def item(vid, short, channel=None, cid='UCx', vpd=100, title=None, date='20261120'):
    return {'video_id': vid, 'title': title or 'T' + vid, 'url': 'https://www.youtube.com/watch?v=' + vid, 'channel': channel or 'Ch' + vid,
            'channel_url': 'https://www.youtube.com/channel/' + cid, 'views': 1000, 'duration': 40 if short else 600,
            'upload_date': date, 'views_per_day': vpd, 'is_short': short, 'checked_at': 'x'}


def fake_scan(query, limit=20, now=None, store=None):
    if query.endswith('#shorts'):
        return [item('s%d' % i, True, vpd=i) for i in range(10)] + [item('mys', True, 'Me', 'UCme')]
    return [item('l%d' % i, False, vpd=i) for i in range(10)] + [item('myl', False, 'Me', 'UCme'),
                                                                   dict(item('toolong', False), duration=5000)]


def screen(instructions, data, tokens=3000):
    return {'items': [{'id': c['id'], 'score': 90 - n, 'fit_reason': 'fit', 'viral_reason': 'viral',
                       'short_angle': 'angle'} for n, c in enumerate(data['candidates'])]}


class Profiles:
    def __init__(self, profile=PROFILE, error=None):
        self.profile, self.error = profile, error

    def get(self, connection, owner, refresh=False):
        if self.error:
            raise self.error
        return self.profile


class SuggestionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(self.tmp.name)
        patches = [mock.patch.object(suggestions.youtube_scan, 'scan', side_effect=fake_scan),
                   mock.patch.object(suggestions.llm, 'complete', side_effect=screen),
                   mock.patch.object(suggestions.editorial, 'vision_settings', return_value=('', [], None)),
                   mock.patch.object(suggestions, '_licenses', return_value={}),
                   mock.patch.dict(os.environ, {'GEMINI_DAILY_TOKENS': '100000000'})]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def run_batch(self, size=7, profiles=None, owner='o'):
        s = suggestions.Suggestions(self.store, profiles or Profiles())
        task = s.create_task('UCme', owner, size)
        s.run(task, CONN, owner, size)
        return s, task, s.status(task, owner)

    def check_size(self, size):
        _, _, st = self.run_batch(size)
        items = st['result']['items']
        self.assertEqual(len(items), size)
        kinds = [i['kind'] for i in items]
        self.assertGreaterEqual(kinds.count('short'), 2)
        self.assertGreaterEqual(kinds.count('source'), 2)
        ids = [i['id'] for i in items]
        self.assertNotIn('mys', ids)
        self.assertNotIn('toolong', ids)
        self.assertEqual(len(set(ids)), len(ids))

    def test_batch_of_7(self):
        self.check_size(7)

    def test_batch_of_14(self):
        self.check_size(14)

    def test_rights_statuses(self):
        with mock.patch.object(suggestions, '_licenses', return_value={'l9': 'creativeCommon', 'l8': 'youtube'}):
            _, _, st = self.run_batch(14)
        by = {i['id']: i['rights'] for i in st['result']['items']}
        self.assertEqual(by['myl'], 'yours')
        self.assertEqual(by['l9'], 'creative_commons')
        self.assertEqual(by['l8'], 'standard_license')
        self.assertEqual(by['l7'], 'unknown')

    def deep(self, inspect, download=None):
        self.folders, self.dl_calls = [], []

        def dl(url, folder, **kw):
            self.dl_calls.append(kw)
            self.folders.append(folder)
            p = folder / 'source.mp4'
            p.write_bytes(b'x')
            return p, {'duration': 3000}
        with mock.patch.object(suggestions.editorial, 'vision_settings', return_value=('k', ['m'], None)), \
                mock.patch.object(suggestions.engine, 'download', side_effect=download or dl) as d, \
                mock.patch.object(suggestions.editorial, 'inspect_video', side_effect=inspect) as i:
            result = self.run_batch(7)
        return result, d, i

    def test_deep_review_top3_only(self):
        ev = {'status': 'complete', 'events': [{'start': 1, 'end': 5, 'observation': 'o', 'opportunity': 'p',
                                                'suggestions': []}], 'warnings': [], 'tokens': 10}
        (_, _, st), d, i = self.deep(lambda *a, **k: ev)
        self.assertEqual(i.call_count, 3)
        for call in i.call_args_list:
            self.assertLessEqual(call.kwargs['end'], 1200)
        self.assertEqual(d.call_args.kwargs['max_duration'], 3600)
        self.assertEqual(d.call_args.kwargs['max_bytes'], 400 * 1024 * 1024)
        self.assertEqual(d.call_args.kwargs['max_height'], 480)
        self.assertEqual(d.call_args.kwargs['section_seconds'], 1200)
        reviewed = [x for x in st['result']['items'] if x['deep_review']]
        self.assertTrue(reviewed)
        self.assertEqual(reviewed[0]['deep_review']['moments'][0]['opportunity'], 'p')
        for f in self.folders:
            self.assertFalse(f.exists())

    def test_no_gemini_key_warns_and_skips_deep(self):
        with mock.patch.object(suggestions.editorial, 'inspect_video') as i:
            _, _, st = self.run_batch(7)
        i.assert_not_called()
        self.assertIn('Frame-by-frame review needs a Gemini key; ranked from titles, stats and transcripts.',
                      st['result']['warnings'])
        self.assertEqual(st['status'], 'complete')

    def test_deep_failure_keeps_candidate(self):
        def boom(*a, **k):
            raise ValueError('This service accepts source videos up to 60 minutes long.')
        (_, _, st), _, _ = self.deep(lambda *a, **k: {}, download=boom)
        self.assertEqual(st['status'], 'complete')
        failed = [x for x in st['result']['items'] if x['deep_review'] and x['deep_review']['status'] == 'failed']
        self.assertTrue(failed)
        self.assertEqual(failed[0]['deep_review']['moments'], [])
        self.assertTrue(failed[0]['deep_review'].get('note'))
        self.assertGreater(failed[0]['score'], 0)

    def test_sectioned_download_retries_without_section(self):
        calls = []

        def dl(url, folder, **kw):
            calls.append(kw)
            if kw.get('section_seconds'):
                raise RuntimeError('ranges unsupported')
            p = folder / 'source.mp4'
            p.write_bytes(b'x')
            return p, {'duration': 600}
        ev = {'status': 'complete', 'events': [], 'warnings': []}
        (_, _, st), _, i = self.deep(lambda *a, **k: ev, download=dl)
        self.assertEqual(i.call_count, 3)
        self.assertEqual(len(calls), 6)
        self.assertTrue(all(c['max_height'] == 480 for c in calls))
        self.assertNotIn('section_seconds', calls[1])

    def test_deep_quota_stops_batch(self):
        quota = {'status': 'unavailable', 'events': [], 'warnings': ['w'], 'quota': True}
        calls = []

        def complete(instructions, data, tokens=3000):
            calls.append(instructions)
            return screen(instructions, data, tokens)
        with mock.patch.object(suggestions.llm, 'complete', side_effect=complete):
            (_, _, st), _, i = self.deep(lambda *a, **k: quota)
        self.assertEqual(i.call_count, 1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(st['status'], 'partial')
        self.assertIn(suggestions.QUOTA, st['result']['warnings'])
        self.assertEqual(len(st['result']['items']), 7)

    def test_near_duplicates_collapse(self):
        base = "Vaibhav's Record-Breaking 204 | IND A vs UAE"
        dupes = [item('d0', False, 'Cric1', title=base + ' | Hindi | Highlights', vpd=900),
                 item('d1', False, 'Cric2', title=base + ' | English | Highlights', vpd=800),
                 item('d2', False, 'Cric3', title=base + ' Full Match Highlights', vpd=700),
                 item('d3', False, 'Cric4', title=base + ' | Official Video', vpd=600),
                 item('d4', False, 'Cric5', title='🏏 ' + base + ' (Tamil)', vpd=500)]

        def scan(query, limit=20, now=None, store=None):
            return fake_scan(query) + ([] if query.endswith('#shorts') else dupes)

        def rank(instructions, data, tokens=3000):  # the duplicates score highest
            order = sorted(data['candidates'], key=lambda c: not c['id'].startswith('d'))
            return {'items': [{'id': c['id'], 'score': 99 - n} for n, c in enumerate(order)]}
        ev = {'status': 'complete', 'events': [], 'warnings': []}
        with mock.patch.object(suggestions.youtube_scan, 'scan', side_effect=scan),                 mock.patch.object(suggestions.llm, 'complete', side_effect=rank):
            (_, _, st), _, i = self.deep(lambda *a, **k: ev)
        ids = [x['id'] for x in st['result']['items']]
        self.assertEqual(len([x for x in ids if x.startswith('d')]), 1)
        self.assertIn('d0', ids)
        reviewed = [c.args[2] if len(c.args) > 2 else c.kwargs['title'] for c in i.call_args_list]
        self.assertEqual(len(set(reviewed)), 3)
        self.assertEqual(len([t for t in reviewed if 'Vaibhav' in t]), 1)

    def test_per_channel_cap(self):
        def scan(query, limit=20, now=None, store=None):
            short = query.endswith('#shorts')
            return [item(('s' if short else 'l') + str(n), short, 'Same', vpd=n, title='topic %d word%d' % (n, n),
                         date='2026112%d' % n) for n in range(8)]
        with mock.patch.object(suggestions.youtube_scan, 'scan', side_effect=scan):
            _, _, st = self.run_batch(7)
        items = st['result']['items']
        self.assertEqual(len(items), 2)
        self.assertIn('Only 2 distinct videos found; try again later or link a broader plan.', st['result']['warnings'])

    def test_expired_connection(self):
        _, _, st = self.run_batch(7, Profiles(error=youtube.ConnectionExpired('gone')))
        self.assertEqual(st['status'], 'failed')
        self.assertEqual(st['message'], 'Reconnect your channel.')

    def test_quota_partial(self):
        with mock.patch.object(suggestions.llm, 'complete', side_effect=llm.AIError('quota exceeded')):
            _, _, st = self.run_batch(7)
        self.assertEqual(st['status'], 'partial')
        self.assertEqual(st['result']['status'], 'partial')
        self.assertEqual(len(st['result']['items']), 7)

    def test_confirm_needed(self):
        s = suggestions.Suggestions(self.store, Profiles())
        with mock.patch.dict(os.environ, {'GEMINI_DAILY_TOKENS': '1000'}), \
                mock.patch.object(suggestions.llm, 'available', return_value=True):
            self.assertGreater(s.estimate(7)['percent_of_daily'], 50)
            with self.assertRaises(ConfirmNeeded):
                s.start(CONN, 'o', 7)
            with mock.patch.object(suggestions.threading, 'Thread'):
                self.assertEqual(s.start(CONN, 'o', 7, confirm=True)['status'], 'processing')
                with self.assertRaises(PlannerBusy):
                    s.start(CONN, 'o', 7, confirm=True)
                s.start(CONN, 'other', 7, confirm=True)
            with self.assertRaises(ValueError):
                s.start(CONN, 'x', 9, confirm=True)

    def test_owner_scoped_status(self):
        s, task, st = self.run_batch(7, owner='a')
        self.assertIsNotNone(st)
        self.assertIsNone(s.status(task, 'b'))
        self.assertEqual(s.latest('UCme', 'a')['channel_id'], 'UCme')
        self.assertIsNone(s.latest('UCme', 'b'))

    def test_empty_queries_fallback(self):
        p = dict(PROFILE, search_queries=[], niche='', channel={'id': 'UCme', 'title': ''})
        _, _, st = self.run_batch(7, Profiles(p))
        self.assertEqual(st['status'], 'failed')
        self.assertEqual(st['message'], 'Link a saved plan or connect a channel with uploads first.')


if __name__ == '__main__':
    unittest.main()
