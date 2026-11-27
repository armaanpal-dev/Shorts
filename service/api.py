"""WSGI API: run with Gunicorn in production, wsgiref for development."""
import hashlib
import json
import logging
import mimetypes
import os
import re
import time
from pathlib import Path
from urllib.parse import parse_qs

import engine
from service.store import LimitError, Store
from service.research import ResearchUnavailable, research, validate_interest
from service import youtube
from service.accounts import Accounts
from service import cloud_storage
from service import llm
from service.channel_research import Research
from service.channel_planner import ConfirmNeeded, Planner, PlannerBusy
from service.channel_profile import Profiles
from service.suggestions import Suggestions
from service.schedule import Schedule
from service.scheduler_runner import Runner
from service.automatic_uploads import AutomaticUploads, settings as automatic_settings

log = logging.getLogger('shortlist')
WEB = Path(__file__).resolve().parents[1] / 'web'


class API:
    def __init__(self, root=None):
        self.store = Store(root or os.getenv('DATA_DIR', 'data'))
        self.youtube = youtube.Uploads(self.store)
        self.youtube_connections = youtube.Connections()
        self.accounts = Accounts(self.store)
        self.channel_research = Research(self.store)
        self.planner = Planner(self.store)
        self.profiles = Profiles(self.store)
        self.suggestions = Suggestions(self.store, self.profiles)
        self.automatic = AutomaticUploads(self.store,self.youtube_connections,self.youtube)
        self.schedule = Schedule(self.store)
        self.runner = Runner(self.store, self.youtube_connections, self.youtube)
        if os.getenv('SHORTLIST_SCHEDULER', '1') != '0':
            self.runner.run_forever()

    def __call__(self, env, start_response):
        origin = env.get('HTTP_ORIGIN', '')
        allowed = [x.strip().rstrip('/') for x in os.getenv('ALLOWED_ORIGINS', 'http://127.0.0.1:8080,http://localhost:8080').split(',') if x.strip()]
        headers = [('X-Content-Type-Options', 'nosniff'), ('Referrer-Policy', 'no-referrer'), ('Cache-Control', 'no-store')]
        if origin and origin.rstrip('/') in allowed:
            headers += [('Access-Control-Allow-Origin', origin), ('Vary', 'Origin'),
                        ('Access-Control-Allow-Headers', 'Authorization, Content-Type'),
                        ('Access-Control-Allow-Methods', 'GET, POST, PATCH, OPTIONS'),
                        ('Access-Control-Expose-Headers', 'Content-Disposition, Content-Range')]

        def respond(code, value):
            body = json.dumps(value, ensure_ascii=False).encode()
            start_response(code, headers + [('Content-Type', 'application/json; charset=utf-8'), ('Content-Length', str(len(body)))])
            return [body]

        method, path = env.get('REQUEST_METHOD', 'GET'), env.get('PATH_INFO', '/')
        if origin and origin.rstrip('/') not in allowed:
            return respond('403 Forbidden', {'error': 'This website is not allowed to access the processing service.'})
        if method == 'OPTIONS':
            start_response('204 No Content', headers)
            return []
        try:
            if path == '/api/youtube/config' and method == 'GET':
                return respond('200 OK', {'client_id': youtube.client_id()})
            if path == '/api/youtube/channel' and method == 'POST':
                return respond('200 OK', youtube.channel(self.body(env).get('access_token')))
            if path == '/api/youtube/connection' and method == 'POST':
                raw = self.body(env)
                saved = self.youtube_connections.create(raw.get('access_token'), raw.get('expires_in'))
                self.accounts.profile(saved['channel'])
                self.automatic.resume(saved)
                self.runner.register(saved['channel']['id'], saved['connection_id'])
                return respond('200 OK', saved)
            if path in ('/api/account','/api/account/import') and method == 'POST':
                raw = self.body(env)
                connection = self.youtube_connections.get(raw.get('connection_id'))
                imports = raw.get('projects', [])
                if not isinstance(imports, list) or len(imports) > 100 or any(
                    not isinstance(p, dict) or not isinstance(p.get('id'), str) or not re.fullmatch(r'[a-f0-9]{32}', p['id'])
                    or not isinstance(p.get('token'), str) or len(p['token']) > 200 for p in imports):
                    raise ValueError('Invalid project history. Reload and try again.')
                if path == '/api/account/import':
                    self.accounts.profile(connection['channel'])
                    linked = sum(self.accounts.link(p['id'],p['token'],connection['channel']['id']) for p in imports)
                    return respond('200 OK', {'linked':linked})
                return respond('200 OK', self.accounts.history(connection, imports))
            if path == '/api/youtube/session' and method == 'POST':
                saved=self.youtube_connections.restore(self.body(env).get('connection_id'))
                self.automatic.resume(saved)
                self.runner.register(saved['channel']['id'], saved['connection_id'])
                return respond('200 OK',saved)
            if path == '/api/youtube/disconnect' and method == 'POST':
                return respond('200 OK', self.youtube_connections.disconnect(self.body(env).get('connection_id')))
            if path in ('/api/ai/research','/api/ai/research/status') and method == 'POST':
                raw=self.body(env)
                connection=self.youtube_connections.get(raw.get('connection_id'))
                if path.endswith('/status'):
                    task=raw.get('task_id')
                    if not isinstance(task,str) or not re.fullmatch(r'[a-f0-9]{32}',task): raise ValueError('Invalid research request.')
                    result=self.channel_research.status(connection['channel']['id'],task)
                    return respond('200 OK',result) if result else respond('404 Not Found',{'error':'Research not found for this channel.'})
                focus=raw.get('focus','')
                if not isinstance(focus,str) or len(focus)>120 or re.search(r'[\r\n<>]',focus): raise ValueError('Channel focus must be one line of at most 120 characters.')
                return respond('200 OK',self.channel_research.start(connection,focus,raw.get('refresh',False)))
            if path.startswith('/api/planner/'):
                owner = None
                if path != '/api/planner/estimate':
                    owner = self.planner_owner(env)
                    if not owner:
                        return respond('401 Unauthorized', {'error': 'Missing or invalid planner token.'})
                if path == '/api/planner/packages' and method == 'GET':
                    return respond('200 OK', {'packages': self.planner.list(owner)})
                if method == 'POST' and path in ('/api/planner/estimate', '/api/planner/start', '/api/planner/status', '/api/planner/packages', '/api/planner/packages/delete'):
                    raw = self.body(env)
                    if path in ('/api/planner/estimate', '/api/planner/start'):
                        interest = raw.get('interest', '')
                        if not isinstance(interest, str) or len(interest) > 120 or re.search(r'[\r\n<>]', interest): raise ValueError('Interest must be one line of at most 120 characters.')
                        if path.endswith('/estimate'): return respond('200 OK', self.planner.estimate(interest))
                        client = self.client_hash(env)
                        now = time.time()
                        with self.store.connect() as db:
                            db.execute('BEGIN IMMEDIATE')
                            total = db.execute('SELECT COUNT(*) FROM niche_ai_requests WHERE created>?', (now - 86400,)).fetchone()[0] + db.execute('SELECT COUNT(*) FROM channel_research_tasks WHERE created>?', (now - 86400,)).fetchone()[0]
                            own = db.execute('SELECT COUNT(*) FROM niche_ai_requests WHERE client=? AND created>?', (client, now - 86400)).fetchone()[0]
                            if total >= int(os.getenv('AI_RESEARCH_DAILY_LIMIT', '20')) or own >= int(os.getenv('AI_RESEARCH_CHANNEL_LIMIT', '8')):
                                raise LimitError('The daily AI planning limit has been reached.')
                            db.execute('INSERT INTO niche_ai_requests VALUES(?,?)', (client, now))
                        try:
                            started = self.planner.start(interest, raw.get('confirm') is True, owner)
                            return respond('200 OK', started)
                        except BaseException as exc:
                            # A failed start must not consume quota: release the slot reserved above.
                            with self.store.connect() as db:
                                db.execute('DELETE FROM niche_ai_requests WHERE client=? AND created=?', (client, now))
                            if isinstance(exc, ConfirmNeeded):
                                return respond('409 Conflict', {'error': str(exc), 'percent': exc.percent, 'needs_confirm': True})
                            if isinstance(exc, PlannerBusy):
                                raise LimitError(str(exc))
                            raise
                    if path == '/api/planner/status':
                        task = raw.get('task_id')
                        if not isinstance(task, str) or not re.fullmatch(r'[a-f0-9]{32}', task): raise ValueError('Invalid planner request.')
                        result = self.planner.status(task, owner)
                        return respond('200 OK', result) if result else respond('404 Not Found', {'error': 'Plan not found.'})
                    package_id = raw.get('id')
                    if path.endswith('/delete') or package_id is not None:
                        if not isinstance(package_id, str) or not re.fullmatch(r'[a-f0-9]{32}', package_id): raise ValueError('Invalid package id.')
                    if path.endswith('/delete'):
                        if not self.planner.delete(package_id, owner):
                            return respond('404 Not Found', {'error': 'Package not found.'})
                        return respond('200 OK', {'ok': True})
                    name, package = raw.get('name'), raw.get('package')
                    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80: raise ValueError('Name must be 1 to 80 characters.')
                    if not isinstance(package, dict) or len(json.dumps(package)) > 200_000: raise ValueError('Invalid channel package.')
                    return respond('200 OK', {'id': self.planner.save(package, name.strip(), package_id, owner)})
            if method == 'POST' and path in ('/api/channel/profile', '/api/channel/link-package', '/api/suggestions/estimate', '/api/suggestions/start', '/api/suggestions/status', '/api/suggestions/latest'):
                owner = self.planner_owner(env)
                if not owner:
                    return respond('401 Unauthorized', {'error': 'Missing or invalid planner token.'})
                raw = self.body(env)
                size = raw.get('size')
                if path in ('/api/suggestions/estimate', '/api/suggestions/start') and (type(size) is not int or size not in (7, 14)):
                    raise ValueError('Choose 7 or 14 suggestions.')
                if path == '/api/suggestions/estimate':
                    return respond('200 OK', self.suggestions.estimate(size))
                if path == '/api/suggestions/status':
                    task = raw.get('task_id')
                    if not isinstance(task, str) or not re.fullmatch(r'[a-f0-9]{32}', task): raise ValueError('Invalid suggestions request.')
                    result = self.suggestions.status(task, owner)
                    return respond('200 OK', result) if result else respond('404 Not Found', {'error': 'Suggestions not found.'})
                package_id = raw.get('package_id')
                if path == '/api/channel/link-package':
                    if not isinstance(package_id, str) or not re.fullmatch(r'[a-f0-9]{32}', package_id): raise ValueError('Invalid package id.')
                    if not any(p['id'] == package_id for p in self.planner.list(owner)):
                        return respond('404 Not Found', {'error': 'Package not found.'})
                try:
                    connection = self.youtube_connections.get(raw.get('connection_id'))
                    if path == '/api/channel/profile':
                        return respond('200 OK', self.profiles.get(connection, owner, raw.get('refresh') is True))
                    if path == '/api/channel/link-package':
                        return respond('200 OK', self.profiles.link_package(package_id, connection, owner))
                    if path == '/api/suggestions/latest':
                        result = self.suggestions.latest(connection['channel']['id'], owner)
                        return respond('200 OK', result) if result else respond('404 Not Found', {'error': 'No suggestions yet.'})
                    client = self.client_hash(env)
                    now = time.time()
                    with self.store.connect() as db:
                        db.execute('BEGIN IMMEDIATE')
                        total = db.execute('SELECT COUNT(*) FROM niche_ai_requests WHERE created>?', (now - 86400,)).fetchone()[0] + db.execute('SELECT COUNT(*) FROM channel_research_tasks WHERE created>?', (now - 86400,)).fetchone()[0]
                        own = db.execute('SELECT COUNT(*) FROM niche_ai_requests WHERE client=? AND created>?', (client, now - 86400)).fetchone()[0]
                        if total >= int(os.getenv('AI_RESEARCH_DAILY_LIMIT', '20')) or own >= int(os.getenv('AI_RESEARCH_CHANNEL_LIMIT', '8')):
                            raise LimitError('The daily AI suggestion limit has been reached.')
                        db.execute('INSERT INTO niche_ai_requests VALUES(?,?)', (client, now))
                    try:
                        return respond('200 OK', self.suggestions.start(connection, owner, size, raw.get('confirm') is True))
                    except BaseException as exc:
                        # A failed start must not consume quota: release the slot reserved above.
                        with self.store.connect() as db:
                            db.execute('DELETE FROM niche_ai_requests WHERE client=? AND created=?', (client, now))
                        if isinstance(exc, ConfirmNeeded):
                            return respond('409 Conflict', {'error': str(exc), 'percent': exc.percent, 'needs_confirm': True})
                        if isinstance(exc, PlannerBusy):
                            raise LimitError(str(exc))
                        raise
                except youtube.ConnectionExpired:
                    return respond('401 Unauthorized', {'error': 'Reconnect your channel.', 'reconnect': True})
            if method == 'POST' and path in ('/api/schedule/propose', '/api/schedule/validate', '/api/schedule/save', '/api/schedule/list', '/api/schedule/update', '/api/schedule/cancel', '/api/schedule/recommend'):
                owner = self.planner_owner(env)
                if not owner:
                    return respond('401 Unauthorized', {'error': 'Missing or invalid planner token.'})
                raw = self.body(env)
                name = path.rsplit('/', 1)[1]
                if name == 'propose':
                    return respond('200 OK', self.schedule.propose(raw.get('clips'), raw.get('start_date'), raw.get('days'), raw.get('per_day'), raw.get('times'), raw.get('tz', 'UTC'), raw.get('best_hours'), raw.get('best_hours_tz', 'local')))
                if name in ('update', 'cancel'):
                    slot_id = raw.get('id')
                    if not isinstance(slot_id, str) or not re.fullmatch(r'[a-f0-9]{16}', slot_id): raise ValueError('Invalid slot id.')
                    if name == 'cancel':
                        if not self.schedule.cancel(slot_id, owner):
                            return respond('404 Not Found', {'error': 'Slot not found.'})
                        return respond('200 OK', {'ok': True})
                    try:
                        flags = {k: v for k, v in self.schedule._get(slot_id, owner)['metadata'].items() if k in ('made_for_kids', 'rights_confirmed')}
                        updated = self.schedule.update(slot_id, owner, raw.get('publish_at'), raw.get('metadata'))
                    except LookupError:
                        return respond('404 Not Found', {'error': 'Slot not found.'})
                    if raw.get('metadata') is not None:
                        self.schedule_flags([slot_id], flags)
                        updated['metadata'].update(flags)
                    return respond('200 OK', updated)
                slots = raw.get('slots')
                if name in ('validate', 'save') and (not isinstance(slots, list) or len(slots) > 300 or any(not isinstance(s, dict) for s in slots)):
                    raise ValueError('Provide at most 300 slots.')
                if name == 'save':
                    jobs = raw.get('jobs')
                    if any(not isinstance(s.get('job'), str) or type(s.get('clip')) is not int or not 0 <= s['clip'] < 100 for s in slots): raise ValueError('Each slot needs a job and a clip number.')
                    if type(raw.get('made_for_kids')) is not bool: raise ValueError('Choose whether these Shorts are made for kids.')
                    if raw.get('confirmed') is not True: raise ValueError('Confirm you have the rights to publish these Shorts.')
                    if not isinstance(raw.get('metadata'), dict): raise ValueError('Metadata is missing.')
                    for job in {s['job'] for s in slots}:
                        token = jobs.get(job) if isinstance(jobs, dict) else None
                        if not isinstance(token, str) or len(token) > 200 or not self.store.authorized(job, token):
                            return respond('404 Not Found', {'error': 'Project not found.'})
                try:
                    connection = self.youtube_connections.get(raw.get('connection_id'))
                except youtube.ConnectionExpired:
                    return respond('401 Unauthorized', {'error': 'Reconnect your channel.', 'reconnect': True})
                channel_id = connection['channel']['id']
                if name == 'validate':
                    return respond('200 OK', self.schedule.validate(slots, channel_id, tz=raw.get('tz', 'UTC')))
                if name == 'list':
                    return respond('200 OK', {'slots': self.schedule.list(owner, channel_id)})
                if name == 'recommend':
                    profile = self.profiles.get(connection, owner)
                    return respond('200 OK', {'best_hours': profile.get('best_hours') or [], 'best_hours_tz': profile.get('best_hours_tz', 'local'), 'basis': profile.get('best_hours_basis', '')})
                ids = self.schedule.save(slots, owner, channel_id, raw['metadata'], raw.get('accept_warnings') is True)
                self.schedule_flags(ids, {'made_for_kids': raw['made_for_kids'], 'rights_confirmed': True})
                self.runner.register(channel_id, raw.get('connection_id'))
                return respond('200 OK', {'ids': ids})
            if path=='/api/ai/niche-plan' and method=='POST':
                raw=self.body(env)
                niche=raw.get('niche','')
                sources=raw.get('source_titles',[])
                if not isinstance(niche,str) or not 1<=len(niche)<=120 or re.search(r'[\r\n<>]',niche) or not isinstance(sources,list) or len(sources)>6 or any(not isinstance(s,str) or len(s)>250 for s in sources):
                    raise ValueError('Invalid niche planning request.')
                if not llm.available(): raise llm.AIError('AI planning is not enabled by the studio owner yet.')
                client=self.client_hash(env)
                cache_key='ai-niche:'+hashlib.sha256(json.dumps([client,niche,sources],sort_keys=True).encode()).hexdigest()
                cached=self.store.cached_research(cache_key)
                if cached: return respond('200 OK',cached)
                now=time.time()
                with self.store.connect() as db:
                    db.execute('BEGIN IMMEDIATE')
                    total=db.execute('SELECT COUNT(*) FROM niche_ai_requests WHERE created>?',(now-86400,)).fetchone()[0]+db.execute('SELECT COUNT(*) FROM channel_research_tasks WHERE created>?',(now-86400,)).fetchone()[0]
                    own=db.execute('SELECT COUNT(*) FROM niche_ai_requests WHERE client=? AND created>?',(client,now-86400)).fetchone()[0]
                    if total>=int(os.getenv('AI_RESEARCH_DAILY_LIMIT','20')) or own>=int(os.getenv('AI_RESEARCH_CHANNEL_LIMIT','8')):
                        raise LimitError('The daily AI planning limit has been reached. Standard niche research remains available.')
                    db.execute('INSERT INTO niche_ai_requests VALUES(?,?)',(client,now))
                    db.execute('DELETE FROM niche_ai_requests WHERE created<?',(now-172800,))
                plan=llm.channel_plan({'title':'A new channel','description':niche,'public_search_titles':sources},[],niche)
                result={'strategy':plan,'checked_at':time.time(),'provider':llm.provider_name(),'model':llm.model_name(),'basis':'AI launch hypotheses based on the selected niche and displayed public search titles. Name availability and future performance are not verified.'}
                self.store.save_research(cache_key,result)
                return respond('200 OK',result)
            cancel_match=re.fullmatch(r'/api/jobs/([a-f0-9]{32})/cancel',path)
            if cancel_match and method=='POST':
                job=cancel_match[1]
                if not self.store.authorized(job,env.get('HTTP_AUTHORIZATION','').removeprefix('Bearer ')):
                    return respond('404 Not Found',{'error':'Project not found.'})
                return respond('200 OK',self.store.cancel(job))
            automatic_match=re.fullmatch(r'/api/jobs/([a-f0-9]{32})/automatic-upload',path)
            if automatic_match and method in ('GET','PATCH'):
                job=automatic_match[1]
                if not self.store.authorized(job,env.get('HTTP_AUTHORIZATION','').removeprefix('Bearer ')):
                    return respond('404 Not Found',{'error':'Project not found.'})
                if method=='GET': return respond('200 OK',self.automatic.status(job))
                raw=self.body(env);connection=None
                if raw.get('enabled') or 'settings' in raw: connection=self.youtube_connections.restore(raw.get('connection_id'))
                if 'settings' in raw:
                    if not self.accounts.link(job,env.get('HTTP_AUTHORIZATION','').removeprefix('Bearer '),connection['channel']['id']):
                        raise ValueError('This project belongs to another channel. Connect its original channel.')
                    return respond('200 OK',self.automatic.configure(job,raw['settings'],connection))
                return respond('200 OK',self.automatic.toggle(job,raw.get('enabled'),connection))
            upload_match = re.fullmatch(r'/api/jobs/([a-f0-9]{32})/clips/(\d+)/youtube', path)
            if upload_match and method in ('GET', 'POST'):
                job_id, index = upload_match.groups()
                row = self.store.authorized(job_id, env.get('HTTP_AUTHORIZATION', '').removeprefix('Bearer '))
                if not row:
                    return respond('404 Not Found', {'error': 'Project not found or access has expired.'})
                result = json.loads(row['result']) if row['result'] else None
                index = int(index)
                if row['status'] != 'complete' or not result or index >= len(result['clips']):
                    return respond('409 Conflict', {'error': 'This Short is not available yet.'})
                if method == 'GET':
                    return respond('200 OK', self.youtube.status(job_id, index))
                raw = self.body(env)
                if raw.get('connection_id'):
                    raw['access_token'] = self.youtube_connections.get(raw['connection_id'])['access_token']
                raw['metadata'] = self.metadata(raw.get('metadata', {}))
                return respond('202 Accepted', self.youtube.start(job_id, index, raw))
            if path == '/api/health' and method == 'GET':
                return respond('200 OK', {'ok': True, 'worker_online': self.store.worker_online(),
                    'editorial_review_version':1,
                    'database_backend':self.store.backend,
                    'storage_backend':'supabase' if cloud_storage.configured() else 'local',
                    'ai_research_available':llm.available(),
                    'speech_provider': os.getenv('SPEECH_PROVIDER', 'Local'),
                    'writing_provider': os.getenv('WRITING_PROVIDER', 'Local draft'),
                    'retention_hours': int(os.getenv('RETENTION_HOURS', '24'))})
            if path == '/api/jobs' and method == 'POST':
                if not self.store.worker_online():
                    return respond('503 Service Unavailable', {'error': 'The processing service is temporarily offline. Please try again later.'})
                raw = self.body(env)
                options = self.options(raw)
                # Only trust an injected proxy header when explicitly configured by the operator.
                ip = env.get('REMOTE_ADDR', 'unknown')
                if os.getenv('TRUST_CLOUDFLARE', 'false').lower() == 'true' and ip in ('127.0.0.1', '::1'):
                    ip = env.get('HTTP_CF_CONNECTING_IP', ip)
                elif os.getenv('TRUST_PROXY', 'false').lower() == 'true':
                    ip = env.get('HTTP_X_FORWARDED_FOR', ip).split(',')[-1].strip()
                client = hashlib.sha256(ip.encode()).hexdigest()
                connection=None
                if raw.get('connection_id'):
                    try:
                        connection = self.youtube_connections.get(raw['connection_id'])
                        if options.get('ai_research'):
                            options['channel_id']=connection['channel']['id']
                    except youtube.ConnectionExpired:
                        pass  # Guest creation remains available when a channel session expires.
                automatic=automatic_settings(raw.get('automatic_upload'),connection)
                if automatic and options['mode']=='recommend': raise ValueError('Recommendation analysis never uploads videos. Enable automatic uploads when rendering a set.')
                if automatic: options['automatic_upload']=automatic
                reference=raw.get('recommendation_ref')
                if reference is not None:
                    if options['mode']!='create' or not isinstance(reference,dict) or not isinstance(reference.get('id'),str) or not re.fullmatch(r'[a-f0-9]{32}',reference['id']) or not isinstance(reference.get('token'),str): raise ValueError('Invalid recommendation selection.')
                    previous=self.store.authorized(reference['id'],reference['token'])
                    result=json.loads(previous['result']) if previous and previous['status']=='complete' and previous['result'] else {}
                    indices=reference.get('indices')
                    if result.get('kind')!='recommendations' or result.get('source',{}).get('url')!=options['url'] or result.get('selection_settings')!={'min_seconds':options['min_seconds'],'max_seconds':options['max_seconds']} or not isinstance(indices,list) or not 1<=len(indices)<=5 or any(type(i) is not int or not 0<=i<len(result['recommendations']) for i in indices) or len(set(indices))!=len(indices):
                        raise ValueError('Select one to five recommendations from the same video and duration settings. Analyze again if these changed.')
                    options['recommended_moments']=[result['recommendations'][i] for i in indices];options['count']=len(indices)
                job_id, token = self.store.submit(options, client)
                if connection:
                    self.accounts.link(job_id, token, connection['channel']['id'])
                    if automatic: self.automatic.resume(self.youtube_connections.public(raw['connection_id'],connection))
                return respond('202 Accepted', {'id': job_id, 'token': token, 'status': 'queued'})
            if path == '/api/channel-research' and method == 'POST':
                interest = validate_interest(self.body(env).get('interest', ''))
                key = hashlib.sha256(interest.casefold().encode()).hexdigest()
                cached = self.store.cached_research(key)
                if cached:
                    return respond('200 OK', cached)
                ip = env.get('REMOTE_ADDR', 'unknown')
                if os.getenv('TRUST_CLOUDFLARE', 'false').lower() == 'true' and ip in ('127.0.0.1', '::1'):
                    ip = env.get('HTTP_CF_CONNECTING_IP', ip)
                elif os.getenv('TRUST_PROXY', 'false').lower() == 'true':
                    ip = env.get('HTTP_X_FORWARDED_FOR', ip).split(',')[-1].strip()
                self.store.reserve_research(hashlib.sha256(ip.encode()).hexdigest())
                result = research(interest)
                self.store.save_research(key, result)
                return respond('200 OK', result)
            match = re.fullmatch(r'/api/jobs/([a-f0-9]{32})(?:/clips/(\d+)(?:/(video|subtitles|package))?)?', path)
            if match:
                job_id, index, asset = match.groups()
                token = env.get('HTTP_AUTHORIZATION', '').removeprefix('Bearer ')
                if asset:
                    token = parse_qs(env.get('QUERY_STRING', '')).get('token', [token])[0]
                row = self.store.authorized(job_id, token)
                if not row:
                    return respond('404 Not Found', {'error': 'Project not found or access has expired.'})
                if index is None and method == 'GET':
                    return respond('200 OK', self.store.public(row))
                result = json.loads(row['result']) if row['result'] else None
                if row['status'] != 'complete' or not result or index is None or int(index) >= len(result['clips']):
                    return respond('409 Conflict', {'error': 'This Short is not available yet.'})
                index = int(index)
                folder = self.store.root / job_id / f'short-{index+1}'
                if method == 'PATCH' and not asset:
                    meta = self.metadata(self.body(env))
                    saved_cloud=cloud_storage.manifest(self.store,job_id)
                    if saved_cloud:
                        cloud_storage.restore_clip(self.store,job_id,index)
                    with self.store.connect() as db:
                        db.execute('BEGIN IMMEDIATE')
                        # Reload under the write lock to avoid lost edits on different clips.
                        fresh = db.execute('SELECT result FROM jobs WHERE id=?', (job_id,)).fetchone()
                        if not fresh:
                            return respond('404 Not Found', {'error': 'Project expired.'})
                        result = json.loads(fresh['result'])
                        clip = result['clips'][index]
                        clip['metadata'] = {**meta, 'metadata_method': 'Edited publishing metadata'}
                        clip['score'] = engine.score(clip['text'], clip['metadata'], clip['end']-clip['start'])
                        engine.save_package(folder, clip, result['source'])
                        # Metadata edits must not extend output retention indefinitely.
                        db.execute('UPDATE jobs SET result=? WHERE id=?', (json.dumps(result), job_id))
                        db.execute('UPDATE account_projects SET archive=? WHERE job=?',
                            (json.dumps(self.store.account_snapshot(result)),job_id))
                    if saved_cloud:
                        cloud_storage.upload_clip(self.store,job_id,index)
                    return respond('200 OK', {'clip': clip})
                if method == 'GET' and asset:
                    name = {'video':'short.mp4', 'subtitles':'captions.srt', 'package':'short-package.zip'}[asset]
                    saved_cloud=cloud_storage.manifest(self.store,job_id)
                    entry=saved_cloud.get(f'short-{index+1}/{name}') if saved_cloud else None
                    if entry:
                        signed=cloud_storage.Storage().signed_url(entry['object'],download=asset!='video' or 'download' in parse_qs(env.get('QUERY_STRING','')))
                        start_response('302 Found',headers+[('Location',signed),('Content-Length','0')])
                        return []
                    file = folder / name
                    if not file.is_file():
                        return respond('404 Not Found', {'error': 'File unavailable or expired.'})
                    return self.file(file, env, start_response, headers, download=asset != 'video' or 'download' in parse_qs(env.get('QUERY_STRING','')))
            if method == 'GET' and path in ('/account', '/account.html'):
                start_response('302 Found', headers + [('Location', '/#channel'), ('Content-Length', '0')])
                return []
            if method == 'GET' and path in ('/privacy', '/terms'):
                return self.file(WEB / (path[1:] + '.html'), env, start_response, headers)
            if method == 'GET' and path == '/app-theme.css':
                return self.file(WEB / 'app-theme.css', env, start_response, headers)
            if method == 'GET' and path in ('/', '/index.html', '/favicon.svg', '/workspace.js', '/app.js', '/studio-nav.js', '/studio.css', '/channel-ai.js', '/shared.js', '/account.html', '/account.js', '/account.css', '/youtube.js', '/youtube.css', '/styles.css', '/config.js', '/privacy.html', '/terms.html', '/legal.css'):
                return self.file(WEB / ('index.html' if path == '/' else path[1:]), env, start_response, headers)
            return respond('404 Not Found', {'error': 'Not found'})
        except LimitError as exc:
            return respond('429 Too Many Requests', {'error': str(exc)})
        except ResearchUnavailable as exc:
            return respond('503 Service Unavailable', {'error': str(exc)})
        except youtube.ConnectionExpired as exc:
            return respond('410 Gone', {'error': str(exc)})
        except (ValueError, TypeError, KeyError) as exc:
            return respond('400 Bad Request', {'error': str(exc) if isinstance(exc, ValueError) else 'Invalid request data.'})
        except Exception:
            log.exception('Request failed for %s', path)
            return respond('500 Internal Server Error', {'error': 'The service could not complete this request. Please try again.'})

    def schedule_flags(self, ids, flags):
        """Keep the made-for-kids choice and rights confirmation on each slot's metadata for the runner."""
        with self.store.connect() as db:
            for slot_id in ids:
                row = db.execute('SELECT metadata FROM schedule_slots WHERE id=?', (slot_id,)).fetchone()
                meta = json.loads(row['metadata'] or '{}')
                meta.update(flags)
                db.execute('UPDATE schedule_slots SET metadata=? WHERE id=?', (json.dumps(meta), slot_id))

    @staticmethod
    def planner_owner(env):
        token = env.get('HTTP_AUTHORIZATION', '').removeprefix('Bearer ')
        return hashlib.sha256(token.encode()).hexdigest() if re.fullmatch(r'[A-Za-z0-9_-]{32,128}', token) else ''

    @staticmethod
    def client_hash(env):
        ip = env.get('REMOTE_ADDR', 'unknown')
        if os.getenv('TRUST_CLOUDFLARE', 'false').lower() == 'true' and ip in ('127.0.0.1', '::1'):
            ip = env.get('HTTP_CF_CONNECTING_IP', ip)
        elif os.getenv('TRUST_PROXY', 'false').lower() == 'true':
            ip = env.get('HTTP_X_FORWARDED_FOR', ip).split(',')[-1].strip()
        return hashlib.sha256(ip.encode()).hexdigest()

    @staticmethod
    def body(env):
        length = int(env.get('CONTENT_LENGTH') or 0)
        if length <= 0 or length > 16384:
            raise ValueError('Request body must be between 1 and 16384 bytes.')
        if not env.get('CONTENT_TYPE', '').startswith('application/json'):
            raise ValueError('Use application/json.')
        raw = json.loads(env['wsgi.input'].read(length))
        if not isinstance(raw, dict):
            raise ValueError('Expected a JSON object.')
        return raw

    @staticmethod
    def options(raw):
        url = engine.youtube_url(str(raw.get('url', '')))
        def integer(name, default, low, high):
            v = raw.get(name, default)
            if type(v) is not int or not low <= v <= high:
                raise ValueError(f'{name} must be an integer between {low} and {high}.')
            return v
        count = integer('count', 3, 1, 5)
        mode=raw.get('mode','create')
        if mode not in ('create','recommend'): raise ValueError('Invalid processing mode.')
        minimum = integer('min_seconds', 20, 10, 60)
        maximum = integer('max_seconds', 60, 15, 90)
        if minimum > maximum:
            raise ValueError('Minimum duration cannot exceed maximum duration.')
        layout = raw.get('layout', 'Fit')
        if layout not in ('Fit', 'Center crop') or type(raw.get('burn', True)) is not bool or type(raw.get('ai_research',False)) is not bool:
            raise ValueError('Invalid framing or subtitle setting.')
        return {'url': url, 'count': count, 'min_seconds': minimum, 'max_seconds': maximum, 'layout': layout, 'burn': raw.get('burn', True),'ai_research':raw.get('ai_research',False),'mode':mode}

    @staticmethod
    def metadata(raw):
        from service import metadata_rules
        return metadata_rules.validate(raw)

    @staticmethod
    def file(path, env, start, headers, download=False):
        size = path.stat().st_size
        first, last, code = 0, size-1, '200 OK'
        requested = env.get('HTTP_RANGE')
        if requested:
            match = re.fullmatch(r'bytes=(\d*)-(\d*)', requested)
            if not match or not any(match.groups()):
                start('416 Range Not Satisfiable', headers+[('Content-Range',f'bytes */{size}'), ('Content-Length','0')])
                return []
            a,b = match.groups()
            first, last = (int(a), min(int(b),size-1) if b else size-1) if a else (max(0,size-int(b)),size-1)
            if first > last or first >= size:
                start('416 Range Not Satisfiable', headers+[('Content-Range',f'bytes */{size}'), ('Content-Length','0')])
                return []
            code = '206 Partial Content'
            headers = headers + [('Content-Range', f'bytes {first}-{last}/{size}')]
        headers = headers + [('Content-Type', mimetypes.guess_type(path.name)[0] or 'application/octet-stream'),
                             ('Content-Length',str(max(0,last-first+1))), ('Accept-Ranges','bytes')]
        if download:
            headers.append(('Content-Disposition',f'attachment; filename="{path.name}"'))
        start(code, headers)
        def chunks():
            with path.open('rb') as f:
                f.seek(first)
                remaining = last-first+1
                while remaining > 0:
                    data = f.read(min(256*1024,remaining))
                    if not data:
                        break
                    remaining -= len(data)
                    yield data
        return chunks()


def create_app():
    return API()


if __name__ == '__main__':
    from wsgiref.simple_server import make_server, WSGIRequestHandler
    class QuietHandler(WSGIRequestHandler):
        def log_message(self, fmt, *args):
            # Media query strings include private project tokens. Do not log them.
            pass
    port = int(os.getenv('PORT', '8080'))
    print(f'Shortlist development server: http://127.0.0.1:{port}', flush=True)
    make_server('127.0.0.1', port, create_app(), handler_class=QuietHandler).serve_forever()
