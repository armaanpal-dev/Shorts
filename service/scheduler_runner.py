"""Background runner that uploads planned schedule slots to YouTube as private videos with a publish time."""
import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone

from service import youtube
from service.schedule import DAILY_CAP, LATE, MIN_LEAD, _instant, _now

log = logging.getLogger('shortlist')


def clip_available(store, job, clip):
    """Same lookup Uploads.start uses: the local render, else a restore from cloud storage."""
    if (store.root / job / f'short-{clip + 1}' / 'short.mp4').is_file():
        return True
    try:
        from service import cloud_storage
        return bool(cloud_storage.restore_clip(store, job, clip))
    except Exception:
        log.warning('Scheduled upload: could not restore clip %s of %s', clip, job)
        return False


class Runner:
    def __init__(self, store, connections, uploads):
        self.store, self.connections, self.uploads = store, connections, uploads
        self.channels = {}
        self.lock = threading.Lock()
        self.thread = None
        self.stop = threading.Event()
        with store.connect() as db:
            if getattr(store, 'database_url', None):
                db.execute('ALTER TABLE schedule_slots ADD COLUMN IF NOT EXISTS started REAL')
            elif 'started' not in [r[1] for r in db.execute('PRAGMA table_info(schedule_slots)').fetchall()]:
                db.execute('ALTER TABLE schedule_slots ADD COLUMN started REAL')

    def register(self, channel_id, connection_id):
        with self.lock:
            self.channels[channel_id] = connection_id

    def _set(self, slot_id, state, message, video_id=None, expect=None):
        sql = 'UPDATE schedule_slots SET state=?,message=?,video_id=COALESCE(?,video_id),updated=? WHERE id=?'
        args = [state, message, video_id, time.time(), slot_id]
        if expect:
            sql += ' AND state=?'
            args.append(expect)
        with self.store.connect() as db:
            return db.execute(sql, args).rowcount

    def _connection(self, channel_id):
        with self.lock:
            key = self.channels.get(channel_id)
        if key is None:
            return None
        try:
            row = self.connections.get(key)
        except youtube.ConnectionExpired:
            return None
        return row if row['channel']['id'] == channel_id else None

    def _poll(self):
        with self.store.connect() as db:
            rows = db.execute("SELECT id,job,clip,channel_id FROM schedule_slots WHERE state='uploading'").fetchall()
        for r in rows:
            found = [u for u in self.uploads.status(r['job'], r['clip'])['uploads'] if u['channel'] == r['channel_id']]
            if not found:
                continue
            u = found[0]
            if u['status'] == 'complete' and u.get('video_id'):
                self._set(r['id'], 'scheduled', 'Uploaded; YouTube will publish it at the scheduled time.',
                          u['video_id'], expect='uploading')
            elif u['status'] in ('failed', 'unknown'):
                self._set(r['id'], 'needs_review', u.get('message') or 'Upload failed. Check YouTube Studio.',
                          expect='uploading')

    def tick(self, now=None):
        now = _now(now)
        day = datetime(now.year, now.month, now.day, tzinfo=timezone.utc).timestamp()
        self._poll()
        with self.store.connect() as db:
            channels = [r['channel_id'] for r in db.execute(
                "SELECT DISTINCT channel_id FROM schedule_slots WHERE state IN ('planned','needs_connection')").fetchall()]
        started = 0
        for channel_id in channels:
            connection = self._connection(channel_id)
            with self.store.connect() as db:
                if connection is None:
                    db.execute("UPDATE schedule_slots SET state='needs_connection',message=?,updated=? "
                               "WHERE channel_id=? AND state='planned'",
                               ('Connect this channel again so the scheduled upload can run.', time.time(), channel_id))
                    continue
                db.execute("UPDATE schedule_slots SET state='planned',message='',updated=? "
                           "WHERE channel_id=? AND state='needs_connection'", (time.time(), channel_id))
                used = db.execute('SELECT COUNT(*) FROM schedule_slots WHERE channel_id=? AND started>=?',
                                  (channel_id, day)).fetchone()[0]
                slots = db.execute("SELECT * FROM schedule_slots WHERE channel_id=? AND state='planned' "
                                   'ORDER BY publish_at, created', (channel_id,)).fetchall()
            for slot in slots:
                if used >= DAILY_CAP:
                    break
                publish = _instant(slot['publish_at'])
                if publish is None or publish.timestamp() < now.timestamp() + MIN_LEAD:
                    self._set(slot['id'], 'needs_review', LATE, expect='planned')
                    continue
                if not clip_available(self.store, slot['job'], slot['clip']):
                    continue
                with self.store.connect() as db:
                    claimed = db.execute("UPDATE schedule_slots SET state='uploading',message=?,started=?,updated=? "
                                         "WHERE id=? AND state='planned'",
                                         ('Uploading to YouTube…', now.timestamp(), time.time(), slot['id'])).rowcount
                if claimed != 1:
                    continue
                used += 1
                started += 1
                meta = json.loads(slot['metadata'] or '{}')
                flags = {k: meta.pop(k, None) for k in ('made_for_kids', 'rights_confirmed')}
                try:
                    self.uploads.start(slot['job'], slot['clip'], {
                        'privacy': 'private', 'made_for_kids': flags['made_for_kids'] is True,
                        'confirmed': flags['rights_confirmed'] is True, 'metadata': meta,
                        'access_token': connection['access_token'], 'channel_id': channel_id,
                        'publish_at': slot['publish_at']})
                except youtube.ConnectionExpired:
                    with self.store.connect() as db:
                        db.execute("UPDATE schedule_slots SET state='needs_connection',message=?,started=NULL,updated=? "
                                   'WHERE id=?', ('Connect this channel again so the scheduled upload can run.',
                                                  time.time(), slot['id']))
                except Exception as exc:
                    log.warning('Scheduled upload could not start: %s', exc)
                    self._set(slot['id'], 'needs_review', str(exc) if isinstance(exc, ValueError) else
                              'Upload could not start. Try again.')
        return started

    def run_forever(self, interval=30):
        if self.thread is None:
            def loop():
                while not self.stop.wait(interval):
                    try:
                        self.tick()
                    except Exception:
                        log.exception('Scheduled upload tick failed')
            self.thread = threading.Thread(target=loop, name='schedule-runner', daemon=True)
            self.thread.start()
        return self.thread
