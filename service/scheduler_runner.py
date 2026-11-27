"""Background runner that uploads planned schedule slots to YouTube as private videos with a publish time."""
import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone

from service import youtube
from service.schedule import DAILY_CAP, LATE, MIN_LEAD, _instant, _now

log = logging.getLogger('shortlist')
STALE = 1800   # an upload with no progress for 30 minutes is treated as stuck
STUCK = "Upload didn't finish; check it and retry."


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
        self.reconcile()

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
        except Exception:
            log.exception('Scheduled upload: connection lookup failed for %s', channel_id)
            return None
        return row if row['channel']['id'] == channel_id else None

    def _uploading(self):
        with self.store.connect() as db:
            return db.execute("SELECT id,job,clip,channel_id,updated FROM schedule_slots WHERE state='uploading'").fetchall()

    def _recorded(self, r):
        try:
            with self.store.connect() as db:
                return db.execute('SELECT 1 FROM youtube_uploads WHERE job=? AND clip=? AND channel=?',
                                  (r['job'], r['clip'], r['channel_id'])).fetchone() is not None
        except Exception:
            return True   # unknown: never risk a duplicate upload

    def _check(self, r, force=False):
        """Resolve one uploading slot from the upload status; stale or forced unresolved slots go to needs_review."""
        try:
            found = [u for u in self.uploads.status(r['job'], r['clip'])['uploads'] if u['channel'] == r['channel_id']]
            u = found[0] if found else {}
            if u.get('status') == 'complete' and u.get('video_id'):
                self._set(r['id'], 'scheduled', 'Uploaded; YouTube will publish it at the scheduled time.',
                          u['video_id'], expect='uploading')
            elif u.get('status') in ('failed', 'unknown'):
                self._set(r['id'], 'needs_review', u.get('message') or 'Upload failed. Check YouTube Studio.',
                          expect='uploading')
            elif force or (r['updated'] or 0) < time.time() - STALE:
                self._set(r['id'], 'needs_review', STUCK, expect='uploading')
        except Exception:
            log.exception('Scheduled upload: status check failed for slot %s', r['id'])
            self._set(r['id'], 'needs_review', 'Could not check this upload; check it and retry.', expect='uploading')

    def _poll(self):
        for r in self._uploading():
            self._check(r)

    def reconcile(self):
        """At start-up: slots left uploading by a crash are re-queued only when YouTube never got a record of them."""
        for r in self._uploading():
            if not self._recorded(r):
                with self.store.connect() as db:
                    db.execute("UPDATE schedule_slots SET state='planned',message='',started=NULL,updated=? "
                               "WHERE id=? AND state='uploading'", (time.time(), r['id']))
            else:
                self._check(r, force=True)

    def _used(self, channel_id, day):
        """Uploads started today (UTC) for the channel: runner slots plus manual uploads, counted once each."""
        with self.store.connect() as db:
            done = {(r['job'], r['clip']) for r in db.execute(
                'SELECT job,clip FROM schedule_slots WHERE channel_id=? AND started>=?', (channel_id, day)).fetchall()}
            try:
                done |= {(r['job'], r['clip']) for r in db.execute(
                    'SELECT job,clip FROM youtube_uploads WHERE channel=? AND COALESCE(created,updated)>=?',
                    (channel_id, day)).fetchall()}
            except Exception:
                pass
        return len(done)

    def tick(self, now=None):
        now = _now(now)
        day = datetime(now.year, now.month, now.day, tzinfo=timezone.utc).timestamp()
        self._poll()
        with self.store.connect() as db:
            channels = [r['channel_id'] for r in db.execute(
                "SELECT DISTINCT channel_id FROM schedule_slots WHERE state IN ('planned','needs_connection')").fetchall()]
        started = 0
        busy = False
        for channel_id in channels:
            if busy:
                break
            connection = self._connection(channel_id)
            with self.store.connect() as db:
                if connection is None:
                    db.execute("UPDATE schedule_slots SET state='needs_connection',message=?,updated=? "
                               "WHERE channel_id=? AND state='planned'",
                               ('Connect this channel again so the scheduled upload can run.', time.time(), channel_id))
                    continue
                db.execute("UPDATE schedule_slots SET state='planned',message='',updated=? "
                           "WHERE channel_id=? AND state='needs_connection'", (time.time(), channel_id))
                slots = db.execute("SELECT * FROM schedule_slots WHERE channel_id=? AND state='planned' "
                                   'ORDER BY publish_at, created', (channel_id,)).fetchall()
            used = self._used(channel_id, day)
            for slot in slots:
                if used >= DAILY_CAP:
                    break
                publish = _instant(slot['publish_at'])
                if publish is None or publish.timestamp() < now.timestamp() + MIN_LEAD:
                    self._set(slot['id'], 'needs_review', LATE, expect='planned')
                    continue
                try:
                    available = clip_available(self.store, slot['job'], slot['clip'])
                except Exception:
                    log.exception('Scheduled upload: clip check failed for slot %s', slot['id'])
                    self._set(slot['id'], 'needs_review', 'Could not check the video file; check it and retry.')
                    continue
                if not available:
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
                except youtube.SlotsBusy:
                    # Upload slots are full: requeue uncounted and retry on a later tick.
                    with self.store.connect() as db:
                        db.execute("UPDATE schedule_slots SET state='planned',message='',started=NULL,updated=? "
                                   "WHERE id=? AND state='uploading'", (time.time(), slot['id']))
                    started -= 1
                    busy = True
                    break
                except youtube.ConnectionExpired:
                    with self.store.connect() as db:
                        db.execute("UPDATE schedule_slots SET state='needs_connection',message=?,started=NULL,updated=? "
                                   'WHERE id=?', ('Connect this channel again so the scheduled upload can run.',
                                                  time.time(), slot['id']))
                except Exception as exc:
                    if isinstance(exc, ValueError):
                        log.warning('Scheduled upload could not start: %s', exc)
                    else:
                        log.exception('Scheduled upload could not start')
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
