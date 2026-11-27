"""Suggestion batches: ranked source videos and Shorts for a connected channel, with deep review of the top 3."""
import json
import re
import logging
import os
import secrets
import shutil
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

import engine
from service import editorial, grounded, llm, youtube, youtube_scan
from service.channel_planner import ConfirmNeeded, PlannerBusy  # noqa: F401  (re-exported for callers)

logger = logging.getLogger(__name__)
STALE = 1800
SIZES = (7, 14)
SCREEN_LIMIT = 40
DEEP_COUNT = 3
DEEP_WINDOWS = 4
WINDOW = 300
MAX_DURATION = 3600
MAX_BYTES = 400 * 1024 * 1024
RESCORE_TOP = 10
NO_KEY = 'Frame-by-frame review needs a Gemini key; ranked from titles, stats and transcripts.'
QUOTA = 'The AI quota ran out, so some suggestions were ranked from views per day only.'
NO_QUERIES = 'Link a saved plan or connect a channel with uploads first.'
RECONNECT = 'Reconnect your channel.'
SHORT_POOL = 'Only %d distinct videos found; try again later or link a broader plan.'
PER_CHANNEL = 2
SIMILAR = 0.6
STOPWORDS = {'hindi', 'english', 'tamil', 'telugu', 'kannada', 'malayalam', 'bengali', 'marathi', 'punjabi', 'urdu',
             'highlights', 'highlight', 'full', 'match', 'vs', 'v', 'official', 'video', 'videos', 'shorts', 'short'}
SCREEN_INSTRUCTIONS = (
    'Rank these YouTube videos as sources for Shorts on the channel described in profile. Return JSON '
    '{"items": [{id, score (0-100), fit_reason, viral_reason, short_angle}]} with one entry per candidate id. '
    'fit_reason says why it fits the channel, viral_reason cites the viral signal in the stats, short_angle is the '
    'Short to cut from it. Never promise virality. Use only the data given.')
RESCORE_INSTRUCTIONS = (
    'Re-score these candidates for the channel in profile, using the frame-by-frame moments where present. Return '
    'JSON {"items": [{id, score (0-100), fit_reason, viral_reason, short_angle}]}. Never promise virality.')
API = 'https://www.googleapis.com/youtube/v3/videos'

_BUSY = set()
_BUSY_LOCK = threading.Lock()


def _text(value, limit=300):
    return str(value).strip()[:limit] if isinstance(value, (str, int, float)) else ''


def _score(value):
    try:
        return max(0, min(100, int(round(float(value)))))
    except (TypeError, ValueError):
        return None


def _licenses(ids):
    """Return {video_id: license} from the Data API, or {} without YOUTUBE_API_KEY or on failure."""
    key = os.environ.get('YOUTUBE_API_KEY')
    if not key or not ids:
        return {}
    out = {}
    try:
        for i in range(0, len(ids), 50):
            r = requests.get(API, params={'part': 'status', 'id': ','.join(ids[i:i + 50]), 'key': key}, timeout=20)
            r.raise_for_status()
            for v in r.json().get('items', []):
                if v.get('id') and (v.get('status') or {}).get('license'):
                    out[v['id']] = v['status']['license']
    except Exception:
        logger.warning('License lookup failed', exc_info=True)
    return out


class Suggestions:
    def __init__(self, store, profiles):
        self.store = store
        self.profiles = profiles

    def estimate(self, size):
        # Two text calls (screen + re-score) plus up to 4 video windows for each deep-reviewed candidate.
        tokens = grounded.estimate_tokens(2 + DEEP_COUNT * DEEP_WINDOWS)
        try:
            daily = int(os.getenv('GEMINI_DAILY_TOKENS', '1000000'))
        except ValueError:
            daily = 1000000
        return {'tokens': tokens, 'percent_of_daily': int(round(100 * tokens / max(daily, 1)))}

    def create_task(self, channel_id, owner, size):
        task, now = secrets.token_hex(16), time.time()
        with self.store.connect() as db:
            db.execute('INSERT INTO suggestion_batches VALUES(?,?,?,?,?,?,?,?,?)',
                       (task, owner, channel_id, now, now, size, 'processing', 'Reading your channel…', None))
        return task

    def start(self, connection, owner, size, confirm=False):
        if size not in SIZES:
            raise ValueError('Choose 7 or 14 suggestions.')
        if not llm.available():
            raise ValueError("AI suggestions aren't set up yet. Add an AI provider in Settings.")
        percent = self.estimate(size)['percent_of_daily']
        if percent > 50 and not confirm:
            raise ConfirmNeeded(percent)
        with _BUSY_LOCK:
            if owner in _BUSY:
                raise PlannerBusy('Suggestions are already being found. Try again when they finish.')
            _BUSY.add(owner)
        try:
            task = self.create_task(connection['channel']['id'], owner, size)
            threading.Thread(target=self._run_released, args=(task, connection, owner, size), daemon=True).start()
        except BaseException:
            self._release(owner)
            raise
        return {'status': 'processing', 'task_id': task}

    @staticmethod
    def _release(owner):
        with _BUSY_LOCK:
            _BUSY.discard(owner)

    def _run_released(self, task, connection, owner, size):
        try:
            self.run(task, connection, owner, size)
        finally:
            self._release(owner)

    def _row(self, db_row):
        if db_row['status'] == 'processing' and db_row['updated'] < time.time() - STALE:
            return {'status': 'failed', 'message': 'These suggestions were interrupted. Start a new batch.', 'result': None}
        return {'status': db_row['status'], 'message': db_row['message'],
                'result': json.loads(db_row['result']) if db_row['result'] else None}

    def status(self, task_id, owner):
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM suggestion_batches WHERE id=? AND owner=?', (task_id, owner)).fetchone()
        return self._row(row) if row else None

    def latest(self, channel_id, owner):
        with self.store.connect() as db:
            row = db.execute("SELECT result FROM suggestion_batches WHERE channel_id=? AND owner=? AND result IS NOT NULL "
                             "ORDER BY created DESC LIMIT 1", (channel_id, owner)).fetchone()
        return json.loads(row['result']) if row else None

    def _update(self, task, message, status='processing', result=None):
        with self.store.connect() as db:
            db.execute('UPDATE suggestion_batches SET status=?,message=?,result=?,updated=? WHERE id=?',
                       (status, message, json.dumps(result) if result is not None else None, time.time(), task))

    def run(self, task, connection, owner, size):
        try:
            self._pipeline(task, connection, owner, size)
        except youtube.ConnectionExpired:
            logger.warning('Suggestion batch %s stopped: connection expired', task)
            self._update(task, RECONNECT, 'failed')
        except _NoQueries:
            self._update(task, NO_QUERIES, 'failed')
        except Exception:
            logger.exception('Suggestion batch %s failed', task)
            self._update(task, 'The suggestions could not be finished. Try again later.', 'failed')

    def _pipeline(self, task, connection, owner, size):
        checked = datetime.now(timezone.utc).isoformat(timespec='seconds')
        profile = self.profiles.get(connection, owner)
        channel = profile.get('channel') or {}
        channel_id = channel.get('id') or connection['channel']['id']
        queries = [q for q in profile.get('search_queries') or [] if _text(q, 100)]
        if not queries:
            fallback = _text(profile.get('niche'), 100) or _text(channel.get('title'), 100)
            if not fallback:
                raise _NoQueries()
            queries = [fallback]
        warnings, status = [], 'complete'

        self._update(task, 'Scanning YouTube…')
        candidates = self._scan(queries, channel_id, _text(channel.get('title'), 200))
        for c in candidates:
            c['score'] = None
        brief = {k: profile.get(k) for k in ('niche', 'audience', 'what_works', 'is_new')}
        brief['channel'] = _text(channel.get('title'), 200)

        self._update(task, 'Ranking candidates…')
        pool = sorted(candidates, key=lambda c: c['views_per_day'] or 0, reverse=True)[:SCREEN_LIMIT]
        try:
            self._apply(llm.complete(SCREEN_INSTRUCTIONS, {'profile': brief, 'candidates': [self._brief(c) for c in pool]},
                                     tokens=4000), pool)
        except llm.AIError:
            logger.warning('Suggestion screening hit an AI error for batch %s', task)
            status = 'partial'
        self._fallback_scores(pool)
        pool = _distinct(pool)

        key, models, _ = editorial.vision_settings()
        if status == 'partial':
            warnings.append(QUOTA)
        elif not (key and models):
            warnings.append(NO_KEY)
        else:
            quota = False
            for c in [c for c in pool if c['kind'] == 'source'][:DEEP_COUNT]:
                self._update(task, 'Watching %s frame by frame…' % _text(c['title'], 80))
                c['deep_review'], quota = self._deep(c)
                if quota:
                    break
            top = pool[:RESCORE_TOP]
            if quota:
                status = 'partial'
                warnings.append(QUOTA)
            else:
                try:
                    self._apply(llm.complete(RESCORE_INSTRUCTIONS, {'profile': brief, 'candidates': [
                        dict(self._brief(c), score=c['score'], moments=(c['deep_review'] or {}).get('moments', []))
                        for c in top]}, tokens=3000), top)
                except llm.AIError:
                    logger.warning('Suggestion re-scoring hit an AI error for batch %s', task)
                    status = 'partial'
                    warnings.append(QUOTA)
            pool.sort(key=lambda c: c['score'], reverse=True)

        pool = _distinct(pool)
        chosen = self._select(pool, size)
        if len(chosen) < size:
            warnings.append(SHORT_POOL % len(chosen))
        licenses = _licenses([c['id'] for c in chosen if c['rights'] != 'yours'])
        for c in chosen:
            if c['rights'] != 'yours':
                lic = licenses.get(c['id'])
                c['rights'] = 'creative_commons' if lic == 'creativeCommon' else 'standard_license' if lic else 'unknown'
        result = {'channel_id': channel_id, 'checked_at': checked, 'status': status, 'warnings': warnings,
                  'size': size, 'items': [self._public(c) for c in chosen]}
        message = 'Your suggestions are ready.' if status == 'complete' else 'Some suggestions were ranked without AI.'
        self._update(task, message, status, result)

    def _scan(self, queries, channel_id, channel_title):
        out, seen = [], set()
        for q in queries[:6]:
            for kind, query in (('source', q), ('short', (q + ' #shorts')[:120])):
                for v in youtube_scan.scan(query, limit=20, store=self.store) or []:
                    if not isinstance(v, dict) or not v.get('video_id') or v['video_id'] in seen:
                        continue
                    duration = v.get('duration') or 0
                    if kind == 'source' and not (120 <= duration <= 3600):
                        continue
                    if kind == 'short' and not v.get('is_short'):
                        continue
                    own = (str(v.get('channel_url') or '').rstrip('/').endswith('/' + channel_id)
                           or bool(channel_title and v.get('channel') == channel_title))
                    if own and kind == 'short':
                        continue
                    seen.add(v['video_id'])
                    out.append({'id': v['video_id'], 'kind': kind, 'title': _text(v.get('title'), 200),
                                'url': v.get('url'), 'channel': _text(v.get('channel'), 120), 'views': v.get('views'),
                                'views_per_day': v.get('views_per_day'), 'duration': duration,
                                'upload_date': v.get('upload_date'), 'fit_reason': '', 'viral_reason': '',
                                'short_angle': '', 'rights': 'yours' if own else 'unknown', 'deep_review': None,
                                'evidence': [{'title': _text(v.get('title'), 200), 'url': v.get('url'),
                                              'views': v.get('views'), 'date': v.get('upload_date')}]})
        return out

    @staticmethod
    def _brief(c):
        return {k: c[k] for k in ('id', 'kind', 'title', 'channel', 'views_per_day', 'duration')}

    @staticmethod
    def _apply(value, pool):
        by = {c['id']: c for c in pool}
        for entry in (value or {}).get('items') or [] if isinstance(value, dict) else []:
            c = by.get(entry.get('id')) if isinstance(entry, dict) else None
            if not c:
                continue
            score = _score(entry.get('score'))
            if score is not None:
                c['score'] = score
            for k in ('fit_reason', 'viral_reason', 'short_angle'):
                if _text(entry.get(k)):
                    c[k] = _text(entry.get(k))

    @staticmethod
    def _fallback_scores(pool):
        # Rank-based score from views per day for anything the AI did not score.
        ranked = sorted(pool, key=lambda c: c['views_per_day'] or 0, reverse=True)
        for n, c in enumerate(ranked):
            if c['score'] is None:
                c['score'] = max(1, 60 - n)

    def _deep(self, c):
        folder = Path(tempfile.mkdtemp(prefix='shortlist-suggest-'))
        try:
            caps = dict(progress=lambda _: None, max_duration=MAX_DURATION, max_bytes=MAX_BYTES, audio_only=False,
                        max_height=480)
            try:
                source, info = engine.download(c['url'], folder, section_seconds=DEEP_WINDOWS * WINDOW, **caps)
            except Exception:
                logger.warning('Sectioned download failed for %s; retrying whole video at 480p', c['id'])
                shutil.rmtree(folder, ignore_errors=True)
                folder.mkdir(parents=True, exist_ok=True)
                source, info = engine.download(c['url'], folder, **caps)
            duration = float(info.get('duration') or c['duration'] or 0)
            review = editorial.inspect_video(source, duration, title=c['title'], progress=lambda _: None,
                                             start=0, end=min(duration, DEEP_WINDOWS * WINDOW))
            moments = [{'start': e.get('start'), 'end': e.get('end'), 'observation': _text(e.get('observation')),
                        'opportunity': _text(e.get('opportunity'))}
                       for e in (review or {}).get('events') or [] if isinstance(e, dict)]
            return {'status': (review or {}).get('status') or 'complete', 'moments': moments}, bool((review or {}).get('quota'))
        except llm.AIError as error:
            return {'status': 'failed', 'moments': [], 'note': _text(error, 160)}, True
        except Exception as error:
            logger.warning('Deep review failed for %s', c['id'], exc_info=True)
            return {'status': 'failed', 'moments': [],
                    'note': 'Frame-by-frame review was not possible (%s). Ranked from the screening.' % _text(error, 160)}, False
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    @staticmethod
    def _select(pool, size):
        chosen = []
        for kind in ('short', 'source'):
            chosen += [c for c in pool if c['kind'] == kind][:2]
        for c in pool:
            if len(chosen) >= size:
                break
            if c not in chosen:
                chosen.append(c)
        chosen = chosen[:size]
        chosen.sort(key=lambda c: c['score'], reverse=True)
        return chosen

    @staticmethod
    def _public(c):
        return {k: c[k] for k in ('id', 'kind', 'title', 'url', 'channel', 'views', 'views_per_day', 'duration',
                                  'upload_date', 'score', 'fit_reason', 'viral_reason', 'short_angle', 'rights',
                                  'deep_review', 'evidence')}


def _tokens(title):
    words = re.sub(r'[^\w\s]|_', ' ', str(title or '').lower()).split()
    return {w for w in words if w not in STOPWORDS}


def _similar(a, b):
    if a['channel'] and a['channel'] == b['channel'] and a.get('upload_date') and a['upload_date'] == b.get('upload_date'):
        return True
    ta, tb = a['_tokens'], b['_tokens']
    return bool(ta and tb) and len(ta & tb) / len(ta | tb) >= SIMILAR


def _distinct(pool):
    """Highest score first; drop near-duplicates of kept items and cap items per source channel."""
    kept, per_channel = [], {}
    for c in sorted(pool, key=lambda c: c['score'], reverse=True):
        c['_tokens'] = _tokens(c['title'])
        channel = c['channel'].lower()
        if per_channel.get(channel, 0) >= PER_CHANNEL or any(_similar(c, k) for k in kept):
            continue
        per_channel[channel] = per_channel.get(channel, 0) + 1
        kept.append(c)
    return kept


class _NoQueries(Exception):
    pass
