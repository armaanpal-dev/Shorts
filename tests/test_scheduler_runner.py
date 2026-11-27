import hashlib
import io
import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from service import youtube
from service.schedule import Schedule
from service.scheduler_runner import Runner
from service.store import Store

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
META = {'title': 'T', 'caption': 'C', 'description': 'D', 'tags': ['a'], 'hashtags': ['#a']}
CID = 'a' * 43


def at(hours):
    return (NOW + timedelta(hours=hours)).isoformat().replace('+00:00', 'Z')


class FakeConnections:
    def __init__(self):
        self.live = {}

    def get(self, key):
        if key not in self.live:
            raise youtube.ConnectionExpired('gone')
        return {'access_token': 'tok', 'channel': {'id': self.live[key]}}


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.store = Store(self.dir.name)
        self.schedule = Schedule(self.store)
        self.conns = FakeConnections()
        self.conns.live[CID] = 'UC1'
        youtube.Uploads(self.store)   # creates youtube_uploads
        self.uploads = MagicMock()
        self.uploads.start.side_effect = self.record
        self.uploads.status.return_value = {'uploads': [{'channel': 'UC1', 'status': 'uploading', 'video_id': None}]}
        self.runner = Runner(self.store, self.conns, self.uploads)
        self.runner.register('UC1', CID)

    def record(self, job, clip, raw, created=None):
        with self.store.connect() as db:
            db.execute('INSERT INTO youtube_uploads(job,clip,channel,status,message,updated,created) VALUES(?,?,?,?,?,?,?)',
                       (job, clip, raw['channel_id'], 'uploading', '', time.time(), created or time.time()))

    def age(self, minutes):
        with self.store.connect() as db:
            db.execute("UPDATE schedule_slots SET updated=? WHERE state='uploading'", (time.time() - minutes * 60,))

    def add(self, n, job='j', made=False, files=True):
        slots = [{'job': job, 'clip': i, 'publish_at': at(24 + i)} for i in range(n)]
        metas = {'%s:%d' % (job, i): META for i in range(n)}
        ids = self.schedule.save(slots, 'o', 'UC1', metas, accept_warnings=True, now=NOW)
        with self.store.connect() as db:
            for sid in ids:
                db.execute('UPDATE schedule_slots SET metadata=? WHERE id=?',
                           (json.dumps(dict(META, made_for_kids=made, rights_confirmed=True)), sid))
        if files:
            for i in range(n):
                folder = self.store.root / job / ('short-%d' % (i + 1))
                folder.mkdir(parents=True, exist_ok=True)
                (folder / 'short.mp4').write_bytes(b'x')
        return ids

    def states(self):
        return [s['state'] for s in self.schedule.list('o', 'UC1')]

    def test_daily_cap_5(self):
        self.add(7)
        self.assertEqual(self.runner.tick(NOW), 5)
        self.assertEqual(self.runner.tick(NOW + timedelta(hours=1)), 0)
        self.assertEqual(self.states().count('uploading'), 5)
        self.assertEqual(self.runner.tick(NOW + timedelta(days=1)), 2)

    def test_cap_counts_manual_uploads(self):
        for i in range(3):
            self.record('manual', i, {'channel_id': 'UC1'}, created=NOW.timestamp())
        self.record('other', 0, {'channel_id': 'UC2'}, created=NOW.timestamp())
        self.add(4)
        self.assertEqual(self.runner.tick(NOW), 2)
        self.assertEqual(self.states().count('planned'), 2)

    def test_stale_uploading_to_needs_review(self):
        self.add(2)
        self.runner.tick(NOW)
        self.runner.tick(NOW)
        self.assertEqual(self.states(), ['uploading'] * 2)
        self.age(31)
        self.runner.tick(NOW)
        slots = self.schedule.list('o', 'UC1')
        self.assertEqual({(s['state'], s['message']) for s in slots}, {('needs_review', "Upload didn't finish; check it and retry.")})

    def test_startup_reconcile(self):
        self.add(2)
        self.runner.tick(NOW)
        with self.store.connect() as db:
            db.execute('DELETE FROM youtube_uploads WHERE clip=1')   # crashed before YouTube got clip 1
        fresh = Runner(self.store, self.conns, self.uploads)
        self.assertEqual(self.states(), ['needs_review', 'planned'])
        fresh.register('UC1', CID)
        self.assertEqual(fresh.tick(NOW), 1)
        self.assertEqual([c[0][1] for c in self.uploads.start.call_args_list], [0, 1, 1])

    def test_status_error_isolated(self):
        self.add(2)
        self.runner.tick(NOW)
        def status(job, clip):
            if clip == 0:
                raise RuntimeError('db down')
            return {'uploads': [{'channel': 'UC1', 'status': 'complete', 'video_id': 'v1'}]}
        self.uploads.status.side_effect = status
        with self.assertLogs('shortlist', 'ERROR'):
            self.runner.tick(NOW)
        self.assertEqual(self.states(), ['needs_review', 'scheduled'])

    def test_start_error_isolated(self):
        self.add(2)
        def start(job, clip, raw):
            if clip == 0:
                raise RuntimeError('boom')
            self.record(job, clip, raw)
        self.uploads.start.side_effect = start
        self.assertEqual(self.runner.tick(NOW), 2)
        self.assertEqual(self.states(), ['needs_review', 'uploading'])

    def test_start_arguments(self):
        self.add(1, made=True)
        self.runner.tick(NOW)
        job, clip, raw = self.uploads.start.call_args[0]
        self.assertEqual((job, clip), ('j', 0))
        self.assertEqual(raw, {'privacy': 'private', 'made_for_kids': True, 'confirmed': True, 'metadata': META,
                               'access_token': 'tok', 'channel_id': 'UC1', 'publish_at': at(24)})

    def test_claim_once(self):
        self.add(1)
        other = Runner(self.store, self.conns, self.uploads)
        other.register('UC1', CID)
        self.assertEqual(self.runner.tick(NOW) + other.tick(NOW), 1)
        self.assertEqual(self.uploads.start.call_count, 1)

    def test_needs_connection_then_resume(self):
        self.add(2)
        del self.conns.live[CID]
        self.assertEqual(self.runner.tick(NOW), 0)
        self.assertEqual(self.states(), ['needs_connection'] * 2)
        self.conns.live['b' * 43] = 'UC1'
        self.runner.register('UC1', 'b' * 43)
        self.assertEqual(self.runner.tick(NOW), 2)
        self.assertEqual(self.states(), ['uploading'] * 2)

    def test_resume_no_duplicates(self):
        self.add(2)
        self.runner.tick(NOW)
        self.runner.register('UC1', CID)
        fresh = Runner(self.store, self.conns, self.uploads)   # e.g. after a restart
        fresh.register('UC1', CID)
        self.assertEqual(fresh.tick(NOW) + self.runner.tick(NOW), 0)
        self.assertEqual(self.uploads.start.call_count, 2)

    def test_status_to_scheduled(self):
        self.add(2)
        self.runner.tick(NOW)
        self.uploads.status.side_effect = lambda job, clip: {'uploads': [
            {'channel': 'UC1', 'status': 'complete', 'video_id': 'vid'} if clip == 0 else
            {'channel': 'UC1', 'status': 'failed', 'video_id': None, 'message': 'boom'}]}
        self.runner.tick(NOW + timedelta(minutes=1))
        slots = self.schedule.list('o', 'UC1')
        self.assertEqual([(s['state'], s['video_id']) for s in slots], [('scheduled', 'vid'), ('needs_review', None)])

    def test_missing_file_waits(self):
        self.add(1, files=False)
        with patch('service.cloud_storage.restore_clip', return_value=False):
            self.assertEqual(self.runner.tick(NOW), 0)
        self.assertEqual(self.states(), ['planned'])

    def test_start_error_needs_review(self):
        self.add(1)
        self.uploads.start.side_effect = youtube.YouTubeError('nope')
        self.runner.tick(NOW)
        slot = self.schedule.list('o', 'UC1')[0]
        self.assertEqual((slot['state'], slot['message']), ('needs_review', 'nope'))

    def test_busy_slots_requeue_uncounted(self):
        self.add(4)
        def start(job, clip, raw):
            if self.uploads.start.call_count > 2:
                raise youtube.SlotsBusy('Two uploads are already running. Wait for one to finish.')
            self.record(job, clip, raw)
        self.uploads.start.side_effect = start
        self.assertEqual(self.runner.tick(NOW), 2)
        slots = self.schedule.list('o', 'UC1')
        self.assertEqual([s['state'] for s in slots], ['uploading', 'uploading', 'planned', 'planned'])
        with self.store.connect() as db:
            nulls = db.execute("SELECT COUNT(*) FROM schedule_slots WHERE state='planned' AND started IS NULL").fetchone()[0]
        self.assertEqual(nulls, 2)
        day = datetime(NOW.year, NOW.month, NOW.day, tzinfo=timezone.utc).timestamp()
        self.assertEqual(self.runner._used('UC1', day), 2)
        # slots free up: the remaining two start on the next tick
        self.uploads.start.side_effect = self.record
        self.assertEqual(self.runner.tick(NOW + timedelta(minutes=1)), 2)
        self.assertEqual(self.states().count('uploading'), 4)

    def test_non_busy_error_still_needs_review(self):
        self.add(2)
        self.uploads.start.side_effect = youtube.YouTubeError('other problem')
        self.runner.tick(NOW)
        self.assertEqual(self.states(), ['needs_review', 'needs_review'])


T1, T2 = 'a' * 40, 'b' * 40
OWNER1 = hashlib.sha256(T1.encode()).hexdigest()
CONN = {'channel': {'id': 'UC1'}, 'access_token': 'x'}


@patch.dict(os.environ, {'SHORTLIST_SCHEDULER': '0'})
class ScheduleRouteTests(unittest.TestCase):
    def setUp(self):
        from service.api import API
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        with patch.dict(os.environ, {'SHORTLIST_SCHEDULER': '0'}):
            self.api = API(self.tmp.name)
        self.assertIsNone(self.api.runner.thread)
        p = patch.object(youtube.Connections, 'get', return_value=CONN)
        self.get = p.start()
        self.addCleanup(p.stop)
        a = patch.object(Store, 'authorized', side_effect=lambda job, token: {'id': job} if token == 'jt' else None)
        a.start()
        self.addCleanup(a.stop)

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

    def save_body(self, token='jt', **kw):
        future = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
        body = {'connection_id': 'c', 'slots': [{'job': 'j', 'clip': 0, 'publish_at': future}],
                'metadata': {'j:0': META}, 'jobs': {'j': token}, 'made_for_kids': False, 'confirmed': True}
        body.update(kw)
        return body

    def test_auth_required(self):
        for p in ('propose', 'validate', 'save', 'list', 'update', 'cancel', 'recommend'):
            self.assertEqual(self.call('/api/schedule/' + p, {}, token=None)['code'], 401, p)

    def test_propose(self):
        r = self.call('/api/schedule/propose', {'clips': [{'job': 'j', 'clip': 0}], 'start_date': '2026-12-02',
                                                 'days': 1, 'per_day': 1, 'times': ['09:00'], 'tz': 'UTC',
                                                 'best_hours': [18]})
        self.assertEqual(r['code'], 200)
        self.assertEqual(r['body']['slots'][0]['publish_at'], '2026-12-02T09:00:00Z')
        self.assertEqual(self.call('/api/schedule/propose', {'days': 99})['code'], 400)

    def test_validate(self):
        r = self.call('/api/schedule/validate', {'connection_id': 'c', 'slots': [{'publish_at': 'x'}]})
        self.assertEqual((r['code'], r['body']['ok']), (200, False))

    def test_save_list_update_cancel(self):
        r = self.call('/api/schedule/save', self.save_body())
        self.assertEqual(r['code'], 200, r)
        sid = r['body']['ids'][0]
        slots = self.call('/api/schedule/list', {'connection_id': 'c'})['body']['slots']
        self.assertEqual(slots[0]['state'], 'planned')
        self.assertEqual((slots[0]['metadata']['made_for_kids'], slots[0]['metadata']['rights_confirmed']), (False, True))
        meta = dict(META, title='New')
        r = self.call('/api/schedule/update', {'id': sid, 'metadata': meta})
        self.assertEqual((r['code'], r['body']['metadata']['title'], r['body']['metadata']['rights_confirmed']),
                         (200, 'New', True))
        self.assertEqual(self.call('/api/schedule/update', {'id': sid}, token=T2)['code'], 404)
        self.assertEqual(self.call('/api/schedule/cancel', {'id': sid}, token=T2)['code'], 404)
        self.assertEqual(self.call('/api/schedule/cancel', {'id': sid})['code'], 200)
        self.assertEqual(self.call('/api/schedule/list', {'connection_id': 'c'}, token=T2)['body']['slots'], [])

    def test_save_requires_job_token(self):
        self.assertEqual(self.call('/api/schedule/save', self.save_body(token='wrong'))['code'], 404)
        self.assertEqual(self.call('/api/schedule/save', self.save_body(jobs={}))['code'], 404)
        self.assertEqual(self.call('/api/schedule/list', {'connection_id': 'c'})['body']['slots'], [])

    def test_save_requires_confirmation(self):
        self.assertEqual(self.call('/api/schedule/save', self.save_body(confirmed=False))['code'], 400)
        self.assertEqual(self.call('/api/schedule/save', self.save_body(made_for_kids='no'))['code'], 400)
        self.assertEqual(self.call('/api/schedule/save', self.save_body(metadata={}))['code'], 400)

    def test_recommend(self):
        prof = {'best_hours': [18], 'best_hours_tz': 'utc', 'best_hours_basis': 'your channel', 'x': 1}
        with patch('service.channel_profile.Profiles.get', return_value=prof):
            r = self.call('/api/schedule/recommend', {'connection_id': 'c'})
        self.assertEqual(r['body'], {'best_hours': [18], 'best_hours_tz': 'utc', 'basis': 'your channel'})

    def test_expired_connection(self):
        self.get.side_effect = youtube.ConnectionExpired('gone')
        r = self.call('/api/schedule/list', {'connection_id': 'c'})
        self.assertEqual(r['code'], 401)

    def test_connection_registers_runner(self):
        saved = {'connection_id': CID, 'channel': {'id': 'UC9'}, 'expires_at': 0}
        with patch.object(youtube.Connections, 'create', return_value=saved), \
                patch.object(self.api.accounts, 'profile'), patch.object(self.api.automatic, 'resume'):
            self.call('/api/youtube/connection', {'access_token': 't', 'expires_in': 3600})
        self.assertEqual(self.api.runner.channels['UC9'], CID)


if __name__ == '__main__':
    unittest.main()
