"""Researched channel planner: grounded web research + YouTube scan -> one channel package."""
import json
import logging
import os
import secrets
import threading
import time
from datetime import datetime, timezone

from service import editorial, grounded, handles, youtube_scan

logger = logging.getLogger(__name__)
SLOT = threading.Semaphore(1)
STALE = 900
CALLS = 3  # two grounded searches plus one structured package call


class PlannerBusy(ValueError):
    pass


class ConfirmNeeded(ValueError):
    def __init__(self, percent):
        super().__init__('This plan uses about %d%% of your daily Gemini budget. Confirm to continue.' % percent)
        self.percent = percent


SRC = {'type': 'OBJECT', 'properties': {'title': {'type': 'STRING'}, 'url': {'type': 'STRING'}}}
STRS = {'type': 'ARRAY', 'items': {'type': 'STRING'}}
SCHEMA = {'type': 'OBJECT', 'properties': {
    'niche': {'type': 'OBJECT', 'properties': {'name': {'type': 'STRING'}, 'why': {'type': 'STRING'},
                                               'evidence': {'type': 'ARRAY', 'items': SRC}}},
    'formula': {'type': 'OBJECT', 'properties': {
        'topics': STRS, 'title_patterns': STRS, 'video_length': {'type': 'STRING'},
        'posting_rhythm': {'type': 'STRING'}, 'thumbnail_style': {'type': 'STRING'},
        'evidence': {'type': 'ARRAY', 'items': SRC}}},
    'names': {'type': 'ARRAY', 'items': {'type': 'OBJECT', 'properties': {
        'name': {'type': 'STRING'}, 'handle': {'type': 'STRING'}, 'reason': {'type': 'STRING'}}}},
    'description': {'type': 'STRING'}, 'keywords': STRS,
    'links': {'type': 'ARRAY', 'items': {'type': 'OBJECT', 'properties': {
        'label': {'type': 'STRING'}, 'suggestion': {'type': 'STRING'}}}},
    'banner_idea': {'type': 'STRING'}, 'avatar_idea': {'type': 'STRING'},
    'posting_plan': {'type': 'OBJECT', 'properties': {'shorts_per_day': {'type': 'INTEGER'},
                                                      'long_per_week': {'type': 'INTEGER'},
                                                      'best_times_hint': {'type': 'STRING'}}},
    'alternatives': {'type': 'ARRAY', 'items': {'type': 'OBJECT', 'properties': {
        'niche': {'type': 'STRING'}, 'why': {'type': 'STRING'}}}},
}, 'required': ['niche', 'formula', 'names', 'description', 'keywords']}


def _text(value, limit=500):
    return str(value).strip()[:limit] if isinstance(value, (str, int, float)) else ''


def _strs(value, limit):
    return [s for s in (_text(v, 120) for v in value) if s][:limit] if isinstance(value, list) else []


def _int(value, low, high):
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return low


def _sources(result):
    out = []
    for s in (result or {}).get('sources') or []:
        if isinstance(s, dict) and isinstance(s.get('url'), str):
            out.append({'title': _text(s.get('title'), 180), 'url': s['url']})
    return out


def _evidence(items, allowed):
    out, seen = [], set()
    for e in items if isinstance(items, list) else []:
        if not isinstance(e, dict):
            continue
        url = e.get('url')
        if url not in allowed or url in seen:
            continue
        seen.add(url)
        out.append(dict(allowed[url]))
    return out


def _niche_guess(interest, text):
    first = next((line.strip(' #*-•') for line in (text or '').splitlines() if line.strip(' #*-•')), '')
    return (first or interest or 'Trending YouTube topics')[:80]


class Planner:
    def __init__(self, store):
        self.store = store

    def estimate(self, interest):
        tokens = grounded.estimate_tokens(CALLS)
        try:
            daily = int(os.getenv('GEMINI_DAILY_TOKENS', '1000000'))
        except ValueError:
            daily = 1000000
        return {'tokens': tokens, 'percent_of_daily': int(round(100 * tokens / max(daily, 1)))}

    def create_task(self, interest, owner=''):
        task, now = secrets.token_hex(16), time.time()
        with self.store.connect() as db:
            db.execute('INSERT INTO planner_tasks VALUES(?,?,?,?,?,?,?,?)',
                       (task, interest, now, now, 'processing', 'Searching what’s viral now…', None, owner))
        return task

    def start(self, interest, confirm=False, owner=''):
        interest = _text(interest, 200)
        key, models, _ = editorial.vision_settings()
        if not key or not models:
            raise ValueError('The channel planner needs a Gemini key. Add one in Settings, AI or set GEMINI_API_KEY.')
        percent = self.estimate(interest)['percent_of_daily']
        if percent > 50 and not confirm:
            raise ConfirmNeeded(percent)
        if not SLOT.acquire(blocking=False):
            raise PlannerBusy('A channel plan is already being researched. Try again when it finishes.')
        try:
            task = self.create_task(interest, owner)
            threading.Thread(target=self._run_released, args=(task, interest), daemon=True).start()
        except BaseException:
            SLOT.release()
            raise
        return {'status': 'processing', 'task_id': task}

    def _run_released(self, task, interest):
        try:
            self.run(task, interest)
        finally:
            SLOT.release()

    def status(self, task_id, owner=None):
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM planner_tasks WHERE id=?', (task_id,)).fetchone()
        if not row or (owner is not None and row['owner'] != owner):
            return None
        if row['status'] == 'processing' and row['updated'] < time.time() - STALE:
            return {'status': 'failed', 'message': 'This plan was interrupted. Start a new one.', 'result': None}
        return {'status': row['status'], 'message': row['message'],
                'result': json.loads(row['result']) if row['result'] else None}

    def _update(self, task, message, status='processing', result=None):
        with self.store.connect() as db:
            db.execute('UPDATE planner_tasks SET status=?,message=?,result=?,updated=? WHERE id=?',
                       (status, message, json.dumps(result) if result is not None else None, time.time(), task))

    def run(self, task_id, interest):
        try:
            self._pipeline(task_id, interest)
        except Exception:
            logger.exception('Channel planner task %s failed', task_id)
            self._update(task_id, 'The channel plan could not be finished. Try again later.', 'failed')

    def _pipeline(self, task, interest):
        key, models, base_url = editorial.vision_settings()
        if not key or not models:
            raise ValueError('The channel planner needs a Gemini key and model.')
        model = models[0]
        checked = datetime.now(timezone.utc).isoformat(timespec='seconds')
        warnings, a, b, videos = [], None, None, []
        partial = None

        def finish(status, message, generated=None):
            allowed = {}
            for s in _sources(a) + _sources(b):
                allowed.setdefault(s['url'], s)
            for v in videos:
                allowed.setdefault(v.get('url'), {'title': _text(v.get('title'), 180), 'url': v.get('url'),
                                                  'views': v.get('views'), 'date': v.get('upload_date')})
            if not videos:
                warnings.append('no YouTube evidence found for this niche; the plan relies on web research only')
            result = self._validate(generated or {}, interest, a, allowed, videos, checked, warnings, status)
            self._update(task, message, status, result)

        self._update(task, 'Searching what’s viral now…')
        topic = interest or 'any niche'
        try:
            a = grounded.search('What topics and formats are going viral on YouTube right now for %s? '
                                'Name the single most promising niche on the first line, then explain with specifics.'
                                % topic, key=key, model=model, base_url=base_url)
        except grounded.GroundedError as error:
            if error.kind != 'quota':
                raise
            warnings.append('Gemini quota ran out during web research.')
            return finish('partial', 'Gemini quota ran out. Showing what was gathered.')
        niche = _niche_guess(interest, a.get('text'))

        self._update(task, 'Scanning YouTube…')
        seen = set()
        for query in (niche, niche + ' #shorts'):
            for item in youtube_scan.scan(query, limit=20) or []:
                if isinstance(item, dict) and item.get('url') and item['url'] not in seen:
                    seen.add(item['url'])
                    videos.append(item)
        videos.sort(key=lambda v: v.get('views_per_day') or 0, reverse=True)

        self._update(task, 'Studying top channels…')
        try:
            b = grounded.search('What do the fastest-growing YouTube channels in %s have in common? Cover titles, '
                                'video length, posting rhythm and thumbnails.' % niche,
                                key=key, model=model, base_url=base_url)
        except grounded.GroundedError as error:
            if error.kind != 'quota':
                raise
            warnings.append('Gemini quota ran out while studying top channels.')
            return finish('partial', 'Gemini quota ran out. Showing what was gathered.')

        self._update(task, 'Writing your channel package…')
        from service.studio_runtime import configure
        configure()
        from studio import gemini
        prompt = ('Design a new YouTube channel for the interest: %s.\n\nViral research:\n%s\n\nSources A:\n%s\n\n'
                  'Top channel research:\n%s\n\nSources B:\n%s\n\nYouTube scan (top videos):\n%s\n\n'
                  'Return 3-5 channel names with handles, 2-3 alternative niches, a description under 1000 characters '
                  'and at most 15 keywords. Evidence entries must cite ONLY URLs listed above; never invent URLs.'
                  % (topic, a.get('text', ''), json.dumps(_sources(a)), b.get('text', ''), json.dumps(_sources(b)),
                     json.dumps([{k: v.get(k) for k in ('title', 'url', 'views', 'views_per_day', 'is_short')}
                                 for v in videos[:20]])))
        generated = None
        for _ in range(2):
            try:
                value = gemini.generate(key, model, prompt, schema=SCHEMA, max_tokens=8192)
                value = value[0] if isinstance(value, tuple) else value
                if isinstance(value, dict) and isinstance(value.get('niche'), dict):
                    generated = value
                    break
            except Exception:
                logger.exception('Channel planner package generation failed for task %s', task)
        if generated is None:
            warnings.append('Gemini could not write the full channel package. Showing the research gathered.')
            return finish('partial', 'Only part of the package could be written.')

        self._update(task, 'Checking handles…')
        names = []
        for n in generated.get('names') or []:
            if not isinstance(n, dict):
                continue
            handle = handles.normalize(n.get('handle'))
            if not handle:
                continue
            checked_handle = handles.check(handle)
            names.append({'name': _text(n.get('name'), 80), 'handle': (checked_handle.get('handle') or handle).lstrip('@'),
                          'handle_status': checked_handle.get('status', 'unknown'), 'reason': _text(n.get('reason'))})
        generated['names'] = names[:5]
        if len(names) < 3:
            warnings.append('Fewer than three proposed handles were valid.')
        finish('complete', 'Your channel package is ready.', generated)

    def _validate(self, g, interest, a, allowed, videos, checked, warnings, status):
        niche = g.get('niche') if isinstance(g.get('niche'), dict) else {}
        formula = g.get('formula') if isinstance(g.get('formula'), dict) else {}
        plan = g.get('posting_plan') if isinstance(g.get('posting_plan'), dict) else {}
        name = _text(niche.get('name'), 80) or (_niche_guess(interest, a.get('text')) if a else '')
        return {
            'interest': interest, 'checked_at': checked, 'status': status, 'warnings': list(warnings),
            'niche': {'name': name, 'why': _text(niche.get('why'), 1000) or (_text(a.get('text'), 1000) if a else ''),
                      'evidence': _evidence(niche.get('evidence'), allowed) if g else list(allowed.values())[:10]},
            'formula': {'topics': _strs(formula.get('topics'), 10), 'title_patterns': _strs(formula.get('title_patterns'), 10),
                        'video_length': _text(formula.get('video_length'), 120),
                        'posting_rhythm': _text(formula.get('posting_rhythm'), 120),
                        'thumbnail_style': _text(formula.get('thumbnail_style'), 300),
                        'evidence': _evidence(formula.get('evidence'), allowed)},
            'names': [n for n in g.get('names') or [] if isinstance(n, dict) and 'handle_status' in n][:5],
            'description': _text(g.get('description'), 1000), 'keywords': _strs(g.get('keywords'), 15),
            'links': [{'label': _text(l.get('label'), 60), 'suggestion': _text(l.get('suggestion'), 200)}
                      for l in g.get('links') or [] if isinstance(l, dict)][:8],
            'banner_idea': _text(g.get('banner_idea')), 'avatar_idea': _text(g.get('avatar_idea')),
            'posting_plan': {'shorts_per_day': _int(plan.get('shorts_per_day'), 0, 10),
                             'long_per_week': _int(plan.get('long_per_week'), 0, 14),
                             'best_times_hint': _text(plan.get('best_times_hint'), 200), 'basis': 'similar channels'},
            'example_videos': videos[:10],
            'alternatives': [{'niche': _text(x.get('niche'), 80), 'why': _text(x.get('why'))}
                             for x in g.get('alternatives') or [] if isinstance(x, dict)][:3],
        }

    def save(self, package, name, package_id=None, owner=''):
        now, data = time.time(), json.dumps(package)
        name = _text(name, 120) or 'Untitled channel'
        with self.store.connect() as db:
            if package_id and db.execute('SELECT 1 FROM channel_packages WHERE id=? AND owner=?', (package_id, owner)).fetchone():
                db.execute('UPDATE channel_packages SET name=?,package=?,updated=? WHERE id=? AND owner=?',
                           (name, data, now, package_id, owner))
                return package_id
            package_id = secrets.token_hex(16)
            db.execute('INSERT INTO channel_packages VALUES(?,?,?,?,?,?,?)', (package_id, name, now, now, data, None, owner))
        return package_id

    def list(self, owner=''):
        with self.store.connect() as db:
            rows = db.execute('SELECT * FROM channel_packages WHERE owner=? ORDER BY updated DESC', (owner,)).fetchall()
        return [{'id': r['id'], 'name': r['name'], 'created': r['created'], 'updated': r['updated'],
                 'package': json.loads(r['package']), 'channel_id': r['channel_id']} for r in rows]

    def delete(self, package_id, owner=''):
        with self.store.connect() as db:
            if not db.execute('SELECT 1 FROM channel_packages WHERE id=? AND owner=?', (package_id, owner)).fetchone():
                return False
            db.execute('DELETE FROM channel_packages WHERE id=? AND owner=?', (package_id, owner))
        return True

    def link(self, package_id, channel_id, owner=''):
        with self.store.connect() as db:
            db.execute('UPDATE channel_packages SET channel_id=?,updated=? WHERE id=? AND owner=?',
                       (channel_id, time.time(), package_id, owner))
