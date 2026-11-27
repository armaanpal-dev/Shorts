import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from service.schedule import Schedule
from service.store import Store

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
META = {'title': 'T', 'caption': 'C', 'description': 'D', 'tags': ['a'], 'hashtags': ['#a']}


def clips(n):
    return [{'job': 'j', 'clip': i} for i in range(n)]


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.s = Schedule(Store(self.dir.name))

    def propose(self, n=3, **kw):
        args = dict(start_date='2026-12-02', days=2, per_day=2, times=['09:00', '18:00'], tz='UTC', best_hours=[18])
        args.update(kw)
        return self.s.propose(clips(n), **args)

    def test_propose_days_per_day_times(self):
        out = self.propose(5)
        self.assertEqual([x['publish_at'] for x in out['slots']], [
            '2026-12-02T09:00:00Z', '2026-12-02T18:00:00Z', '2026-12-03T09:00:00Z', '2026-12-03T18:00:00Z'])
        self.assertEqual([x['clip'] for x in out['slots']], [0, 1, 2, 3])
        self.assertTrue(out['warnings'])  # the fifth clip did not fit

    def test_recommended_time_mapping(self):
        utc = self.propose(1, tz='Asia/Kolkata', best_hours=[18], best_hours_tz='utc')
        self.assertEqual(utc['slots'][0]['recommended'], '23:30')
        self.assertEqual(utc['slots'][0]['publish_at'], '2026-12-02T03:30:00Z')
        local = self.propose(1, tz='Asia/Kolkata', best_hours=[18], best_hours_tz='local')
        self.assertEqual(local['slots'][0]['recommended'], '18:00')
        with self.assertRaises(ValueError):
            self.propose(1, tz='Not/AZone')

    def test_sixty_day_limit(self):
        for bad in (dict(days=61), dict(days=0), dict(per_day=6), dict(per_day=0), dict(times=['9am']), dict(start_date='x')):
            with self.assertRaises(ValueError, msg=str(bad)):
                self.propose(1, **bad)
        self.assertEqual(len(self.propose(300, days=60, per_day=5)['slots']), 300)

    def test_publish_at_min_10_minutes(self):
        ok = self.s.validate([{'publish_at': '2026-12-01T12:10:00Z'}], 'UCa', NOW)
        self.assertTrue(ok['ok'])
        bad = self.s.validate([{'publish_at': '2026-12-01T12:09:00Z'}], 'UCa', NOW)
        self.assertFalse(bad['ok'])
        self.assertEqual(bad['unreachable'], [0])
        self.assertFalse(self.s.validate([{'publish_at': '2026-12-05T10:00:00'}], 'UCa', NOW)['ok'])

    def test_over_cap_marks_and_shifts(self):
        self.s.save([{'job': 'e', 'clip': i, 'publish_at': '2026-12-20T10:00:00Z'} for i in range(25)], 'o', 'UCa',
                    {('e', i): META for i in range(25)}, now=NOW)
        slots = self.s.propose(clips(90), start_date='2026-12-02', days=30, per_day=3, times=['09:00', '12:00', '18:00'],
                               tz='UTC', best_hours=[18])['slots']
        res = self.s.validate(slots, 'UCa', NOW)
        self.assertFalse(res['ok'])
        self.assertIn(0, res['unreachable'])
        self.assertNotIn(89, res['unreachable'])
        self.assertTrue(res['shift_to'] > '2026-12-02')
        shifted = self.s.propose(clips(90), start_date=res['shift_to'], days=30, per_day=3,
                                 times=['09:00', '12:00', '18:00'], tz='UTC', best_hours=[18])['slots']
        self.assertTrue(self.s.validate(shifted, 'UCa', NOW)['ok'])
        # another channel is not affected by the backlog
        self.assertTrue(self.s.validate(slots, 'UCb', NOW)['ok'])
        with self.assertRaises(ValueError):
            self.s.save(slots, 'o', 'UCa', {}, now=NOW)

    def test_save_accept_warnings_marks_needs_review(self):
        slots = [{'job': 'j', 'clip': i, 'publish_at': '2026-12-01T13:00:00Z'} for i in range(7)]
        meta = {('j', i): META for i in range(7)}
        with self.assertRaises(ValueError):
            self.s.save(slots, 'o', 'UCa', meta, now=NOW)
        self.s.save(slots, 'o', 'UCa', meta, accept_warnings=True, now=NOW)
        states = sorted(r['state'] for r in self.s.list('o', 'UCa'))
        self.assertEqual(states, ['needs_review'] * 2 + ['planned'] * 5)

    def test_owner_scoped(self):
        ids = self.s.save([{'job': 'j', 'clip': 0, 'publish_at': '2026-12-02T10:00:00Z'}], 'alice', 'UCa', {('j', 0): META}, now=NOW)
        self.assertEqual(self.s.list('bob', 'UCa'), [])
        self.assertFalse(self.s.cancel(ids[0], 'bob'))
        with self.assertRaises(LookupError):
            self.s.update(ids[0], 'bob', metadata=META)
        self.assertEqual(self.s.list('alice', 'UCa')[0]['state'], 'planned')
        self.assertTrue(self.s.cancel(ids[0], 'alice'))
        self.assertEqual(self.s.list('alice', 'UCa')[0]['state'], 'cancelled')

    def test_metadata_validation(self):
        slot = [{'job': 'j', 'clip': 0, 'publish_at': '2026-12-02T10:00:00Z'}]
        for bad in ({**META, 'title': ''}, {**META, 'title': 'x' * 100 + 'y'}, {**META, 'tags': ['t'] * 16}, {k: v for k, v in META.items() if k != 'caption'}):
            with self.assertRaises(ValueError):
                self.s.save(slot, 'o', 'UCa', {('j', 0): bad}, now=NOW)
        with self.assertRaises(ValueError):  # missing metadata
            self.s.save(slot, 'o', 'UCa', {}, now=NOW)
        sid = self.s.save(slot, 'o', 'UCa', {'j:0': {**META, 'title': ' Hi '}}, now=NOW)[0]
        self.assertEqual(self.s.list('o', 'UCa')[0]['metadata']['title'], 'Hi')
        self.s.update(sid, 'o', metadata={**META, 'title': 'New'})
        self.assertEqual(self.s.list('o', 'UCa')[0]['metadata']['title'], 'New')
        with self.assertRaises(ValueError):
            self.s.update(sid, 'o', metadata={**META, 'tags': ['t'] * 16})


if __name__ == '__main__':
    unittest.main()
