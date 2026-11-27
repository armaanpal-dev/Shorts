import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from service import channel_profile
from service.channel_planner import Planner
from service.store import Store
from tests.test_channel_planner import package

OWNER = 'owner-a'
LLM = {'niche': 'Cozy gaming', 'audience': 'Relaxed players', 'tone': 'warm',
       'what_works': ['short loops'], 'what_to_avoid': ['clickbait'],
       'search_queries': ['cozy game clips', 'relaxing gameplay', 'farm sim shorts']}


def conn(views=5000, videos=12):
    return {'access_token': 't', 'channel': {
        'id': 'UC1', 'title': 'Chan', 'handle': '@chan', 'created_at': '2020-01-01T00:00:00Z',
        'analytics_enabled': True, 'statistics': {'subscribers': 100, 'videos': videos, 'views': views}}}


def uploads(n, span_days=30):
    now = datetime.now(timezone.utc)
    out = []
    for i in range(n):
        when = now - timedelta(days=span_days * i / max(n - 1, 1) + 1, hours=i)
        out.append({'video_id': 'v%010d' % i, 'title': 'T%d' % i, 'views': 1000 * (n - i),
                    'views_per_day': 100 * (n - i), 'published': when.isoformat().replace('+00:00', 'Z')})
    return out


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(self.dir.name)
        self.profiles = channel_profile.Profiles(self.store)
        self.ok = {'status': 'ok', 'basis': 'b'}

    def tearDown(self):
        self.dir.cleanup()

    def run_get(self, connection, recent, llm_result=LLM, analytics=None, **kw):
        ch = dict(connection['channel'])
        with mock.patch.object(channel_profile.Research, 'context', return_value=(ch, recent)) as ctx, \
                mock.patch.object(channel_profile, 'snapshot', return_value=analytics or self.ok), \
                mock.patch.object(channel_profile.llm, 'complete', return_value=llm_result) as comp:
            return self.profiles.get(connection, OWNER, **kw), comp, ctx

    def test_existing_channel_profile(self):
        p, comp, _ = self.run_get(conn(), uploads(12))
        self.assertFalse(p['is_new'])
        self.assertEqual(p['channel']['title'], 'Chan')
        self.assertEqual(p['channel']['subscribers'], 100)
        self.assertEqual(p['search_queries'], LLM['search_queries'])
        self.assertEqual(p['niche'], 'Cozy gaming')
        self.assertEqual(len(p['top_videos']), 5)
        self.assertEqual(p['analytics'], {'enabled': True, 'status': 'ok', 'basis': 'b'})
        self.assertIsNone(p['package_id'])
        comp.assert_called_once()

    def test_new_channel_uses_package(self):
        planner = Planner(self.store)
        pid = planner.save(package(), 'P', owner=OWNER)
        planner.link(pid, 'UC1', OWNER)
        p, comp, _ = self.run_get(conn(videos=0), [])
        comp.assert_not_called()
        self.assertTrue(p['is_new'])
        self.assertEqual(p['niche'], 'Cozy gaming')
        self.assertEqual(p['package_id'], pid)
        self.assertTrue(3 <= len(p['search_queries']) <= 6)
        self.assertEqual(p['best_hours_basis'], 'similar channels')

    def test_best_hours_from_channel(self):
        recent = uploads(12)
        p, _, _ = self.run_get(conn(), recent)
        self.assertEqual(p['best_hours_basis'], 'your channel')
        self.assertEqual(p['best_hours_tz'], 'utc')
        top = sorted(recent, key=lambda v: -v['views_per_day'])[:5]
        want = {int(v['published'][11:13]) for v in top}
        self.assertEqual(set(p['best_hours']), want)
        self.assertEqual(len(p['best_hours']), len(set(p['best_hours'])))

    def test_best_hours_fallback(self):
        # low views
        p, _, _ = self.run_get(conn(views=500), uploads(12))
        self.assertEqual((p['best_hours'], p['best_hours_basis'], p['best_hours_tz']), ([18, 20], 'similar channels', 'local'))
        # short span
        p, _, _ = self.run_get(conn(), uploads(12, span_days=5), refresh=True)
        self.assertEqual(p['best_hours_basis'], 'similar channels')
        # hint parsed from package
        planner = Planner(self.store)
        pkg = package()
        pkg['posting_plan']['best_times_hint'] = 'try 07:30 and 21:00'
        planner.link(planner.save(pkg, 'P', owner=OWNER), 'UC1', OWNER)
        p, _, _ = self.run_get(conn(views=500), uploads(12), refresh=True)
        self.assertEqual(p['best_hours'], [7, 21])
        self.assertEqual(p['best_hours_tz'], 'local')

    def test_cached_24h(self):
        p1, comp, _ = self.run_get(conn(), uploads(12))
        p2, comp2, ctx2 = self.run_get(conn(), uploads(12))
        comp2.assert_not_called()
        ctx2.assert_not_called()
        self.assertEqual(p1, p2)
        _, comp3, _ = self.run_get(conn(), uploads(12), refresh=True)
        comp3.assert_called_once()
        with self.store.connect() as db:
            db.execute('UPDATE channel_profiles SET updated=?', (time.time() - 90000,))
        _, comp4, _ = self.run_get(conn(), uploads(12))
        comp4.assert_called_once()

    def test_link_package_scoped_to_owner(self):
        planner = Planner(self.store)
        pid = planner.save(package(), 'P', owner=OWNER)
        with mock.patch.object(channel_profile.Research, 'context', return_value=(conn()['channel'], [])), \
                mock.patch.object(channel_profile, 'snapshot', return_value=self.ok):
            self.profiles.link_package(pid, conn(videos=0), 'someone-else')
            self.assertIsNone(planner.list(OWNER)[0]['channel_id'])
            p = self.profiles.link_package(pid, conn(videos=0), OWNER)
        self.assertEqual(planner.list(OWNER)[0]['channel_id'], 'UC1')
        self.assertEqual(p['package_id'], pid)

    def test_newest_linked_package_wins(self):
        planner = Planner(self.store)
        old = planner.save(package(), 'Old', owner=OWNER)
        new = planner.save(package(), 'New', owner=OWNER)
        planner.link(old, 'UC1', OWNER)
        time.sleep(0.01)
        planner.link(new, 'UC1', OWNER)
        p, _, _ = self.run_get(conn(videos=0), [])
        self.assertEqual(p['package_id'], new)

    def test_expired_connection(self):
        from service import youtube
        with self.assertRaises(youtube.ConnectionExpired):
            youtube.Connections().get('bad')
        with mock.patch.object(channel_profile.Research, 'context', side_effect=youtube.ConnectionExpired('x')):
            with self.assertRaises(youtube.ConnectionExpired):
                self.profiles.get(conn(), OWNER)


if __name__ == '__main__':
    unittest.main()
