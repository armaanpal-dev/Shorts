import hashlib
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path


class LimitError(ValueError):
    pass


class JobCancelled(ValueError):
    pass


class Store:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = self.root / 'jobs.sqlite3'
        from service.secrets import database_url
        self.database_url = database_url()
        self.backend = 'postgres' if self.database_url else 'sqlite'
        if self.database_url:
            from service import postgres
            postgres.initialize(self.database_url)
        with self.connect() as db:
            db.executescript('''
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, token_hash TEXT NOT NULL, client TEXT NOT NULL,
                    created REAL NOT NULL, updated REAL NOT NULL, status TEXT NOT NULL,
                    message TEXT NOT NULL, options TEXT NOT NULL, result TEXT,
                    lease REAL, owner TEXT, attempts INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, created);
                CREATE TABLE IF NOT EXISTS heartbeat (name TEXT PRIMARY KEY, updated REAL);
                CREATE TABLE IF NOT EXISTS research_cache (key TEXT PRIMARY KEY, updated REAL NOT NULL, result TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS research_requests (client TEXT NOT NULL, created REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS research_requests_client ON research_requests(client, created);
                CREATE TABLE IF NOT EXISTS channel_accounts (
                    channel TEXT PRIMARY KEY, profile TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS account_projects (
                    job TEXT PRIMARY KEY, channel TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL,
                    options TEXT NOT NULL, status TEXT NOT NULL, message TEXT NOT NULL, archive TEXT, available_until REAL);
                CREATE INDEX IF NOT EXISTS account_projects_channel ON account_projects(channel, created);
                CREATE TABLE IF NOT EXISTS account_project_access (
                    token_hash TEXT PRIMARY KEY, job TEXT NOT NULL, channel TEXT NOT NULL, expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS project_storage (
                    job TEXT PRIMARY KEY, manifest TEXT NOT NULL, updated REAL NOT NULL, local_cleaned INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS channel_research_cache (
                    channel TEXT NOT NULL, focus TEXT NOT NULL, created REAL NOT NULL, result TEXT NOT NULL, PRIMARY KEY(channel,focus));
                CREATE TABLE IF NOT EXISTS channel_research_tasks (
                    id TEXT PRIMARY KEY, channel TEXT NOT NULL, focus TEXT NOT NULL, created REAL NOT NULL,
                    updated REAL NOT NULL,status TEXT NOT NULL,message TEXT NOT NULL,result TEXT);
                CREATE TABLE IF NOT EXISTS recommended_videos (
                    channel TEXT NOT NULL,video_id TEXT NOT NULL,updated REAL NOT NULL,PRIMARY KEY(channel,video_id));
                CREATE TABLE IF NOT EXISTS video_observations (
                    channel TEXT NOT NULL,video_id TEXT NOT NULL,observed REAL NOT NULL,views BIGINT NOT NULL,
                    likes BIGINT,comments BIGINT,PRIMARY KEY(channel,video_id,observed));
                CREATE TABLE IF NOT EXISTS niche_ai_requests (client TEXT NOT NULL,created REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS automatic_uploads (
                    job TEXT PRIMARY KEY,channel TEXT NOT NULL,enabled INTEGER NOT NULL,settings TEXT NOT NULL,
                    state TEXT NOT NULL,message TEXT NOT NULL,updated REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS job_progress (job TEXT PRIMARY KEY,data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS workspace_projects (
                    workspace TEXT NOT NULL, job TEXT NOT NULL, created REAL NOT NULL,
                    PRIMARY KEY(workspace,job));
                CREATE TABLE IF NOT EXISTS planner_tasks (
                    id TEXT PRIMARY KEY, interest TEXT, created REAL, updated REAL, status TEXT, message TEXT, result TEXT, owner TEXT);
                CREATE TABLE IF NOT EXISTS channel_packages (
                    id TEXT PRIMARY KEY, name TEXT, created REAL, updated REAL, package TEXT, channel_id TEXT, owner TEXT);
                CREATE TABLE IF NOT EXISTS channel_profiles (
                    channel_id TEXT NOT NULL, owner TEXT NOT NULL, updated REAL, profile TEXT, PRIMARY KEY(channel_id, owner));
                CREATE TABLE IF NOT EXISTS suggestion_batches (
                    id TEXT PRIMARY KEY, owner TEXT, channel_id TEXT, created REAL, updated REAL, size INT, status TEXT, message TEXT, result TEXT);
                CREATE TABLE IF NOT EXISTS schedule_slots (
                    id TEXT PRIMARY KEY, owner TEXT, channel_id TEXT, job TEXT, clip INT, publish_at TEXT, state TEXT,
                    message TEXT, video_id TEXT, metadata TEXT, created REAL, updated REAL);
                CREATE TABLE IF NOT EXISTS workspace_project_access (
                    token_hash TEXT PRIMARY KEY, workspace TEXT NOT NULL, job TEXT NOT NULL, expires REAL NOT NULL);
            ''')
            for table in ('planner_tasks', 'channel_packages'):
                if self.database_url:
                    db.execute('ALTER TABLE %s ADD COLUMN IF NOT EXISTS owner TEXT' % table)
                elif 'owner' not in [r[1] for r in db.execute('PRAGMA table_info(%s)' % table).fetchall()]:
                    db.execute('ALTER TABLE %s ADD COLUMN owner TEXT' % table)

    @contextmanager
    def connect(self):
        if self.database_url:
            from service import postgres
            with postgres.connect(self.database_url) as db:
                yield db
            return
        db = sqlite3.connect(self.db, timeout=20)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def submit(self, options, client):
        now = time.time()
        job_id, token = secrets.token_hex(16), secrets.token_urlsafe(32)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            active = db.execute("SELECT count(*) FROM jobs WHERE status IN ('queued','processing')").fetchone()[0]
            daily = db.execute('SELECT count(*) FROM jobs WHERE created > ?', (now-86400,)).fetchone()[0]
            per_client = db.execute('SELECT count(*) FROM jobs WHERE client=? AND created>?', (client, now-86400)).fetchone()[0]
            if active >= int(os.getenv('MAX_QUEUE', '10')):
                raise LimitError('The queue is full. Please try again later.')
            if daily >= int(os.getenv('DAILY_JOB_LIMIT', '30')) or per_client >= int(os.getenv('PER_IP_DAILY_LIMIT', '3')):
                raise LimitError('The daily generation limit has been reached. Please try again tomorrow.')
            db.execute('INSERT INTO jobs(id,token_hash,client,created,updated,status,message,options) VALUES(?,?,?,?,?,?,?,?)',
                       (job_id, hashlib.sha256(token.encode()).hexdigest(), client, now, now, 'queued', 'Waiting for a processing slot', json.dumps(options)))
            automatic=options.get('automatic_upload')
            if automatic:
                db.execute('INSERT INTO automatic_uploads VALUES(?,?,?,?,?,?,?)',(job_id,automatic['channel_id'],1,json.dumps(automatic),'waiting','Waiting for finished Shorts.',now))
        return job_id, token

    def authorized(self, job_id, token):
        with self.connect() as db:
            row = db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
        if not row:
            return None
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        if not secrets.compare_digest(row['token_hash'], token_hash):
            with self.connect() as db:
                access = db.execute('''SELECT 1 FROM account_project_access a JOIN account_projects p
                    ON p.job=a.job AND p.channel=a.channel WHERE a.job=? AND a.token_hash=? AND a.expires>?''',
                    (job_id, token_hash, time.time())).fetchone()
            if not access:
                with self.connect() as db:
                    access = db.execute('''SELECT 1 FROM workspace_project_access a JOIN workspace_projects p
                        ON p.workspace=a.workspace AND p.job=a.job
                        WHERE a.job=? AND a.token_hash=? AND a.expires>?''',
                        (job_id, token_hash, time.time())).fetchone()
                if not access:
                    return None
        return dict(row)

    def attach_workspace_projects(self, workspace, projects):
        """Import only projects for which the caller already holds a valid grant."""
        if not isinstance(projects, list) or len(projects) > 100:
            raise ValueError('Provide at most 100 projects.')
        verified = []
        for project in projects:
            if not isinstance(project, dict):
                raise ValueError('Invalid project.')
            job, token = project.get('id'), project.get('token')
            if isinstance(job, str) and isinstance(token, str) and self.authorized(job, token):
                verified.append(job)
        with self.connect() as db:
            for job in verified:
                db.execute('INSERT INTO workspace_projects(workspace,job,created) VALUES(?,?,?) ON CONFLICT(workspace,job) DO NOTHING',
                           (workspace, job, time.time()))

    def list_workspace_projects(self, workspace):
        """Issue expiring access grants; never persist plaintext bearer tokens."""
        now, projects = time.time(), []
        with self.connect() as db:
            db.execute('DELETE FROM workspace_project_access WHERE expires<?', (now,))
            rows = db.execute('''SELECT j.* FROM jobs j JOIN workspace_projects p ON p.job=j.id
                WHERE p.workspace=? ORDER BY j.created DESC LIMIT 100''', (workspace,)).fetchall()
            for row in rows:
                token = secrets.token_urlsafe(32)
                db.execute('INSERT INTO workspace_project_access(token_hash,workspace,job,expires) VALUES(?,?,?,?)',
                           (hashlib.sha256(token.encode()).hexdigest(), workspace, row['id'], now + 86400))
                result = json.loads(row['result']) if row['result'] else {}
                options = json.loads(row['options'])
                source = result.get('source') or {}
                projects.append({'id': row['id'], 'token': token, 'status': row['status'],
                                 'title': source.get('title') or options.get('url', 'YouTube project'),
                                 'sourceUrl': source.get('url') or options.get('url'), 'created': row['created']})
        return projects

    def claim(self, owner):
        now = time.time()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute("UPDATE jobs SET status='cancelled',message='Stopped at your request.',owner=NULL WHERE status='cancelling' AND lease<?",(now,))
            db.execute("UPDATE jobs SET status=CASE WHEN attempts<2 THEN 'queued' ELSE 'failed' END, message='Worker interrupted; retrying if possible', owner=NULL WHERE status='processing' AND lease<?", (now,))
            row = db.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY created LIMIT 1").fetchone()
            if not row:
                return None
            db.execute("UPDATE jobs SET status='processing',owner=?,lease=?,updated=?,attempts=attempts+1 WHERE id=?", (owner, now+120, now, row['id']))
            return {**dict(row), 'owner': owner}

    def beat(self, owner, job_id=None):
        now = time.time()
        with self.connect() as db:
            db.execute('INSERT OR REPLACE INTO heartbeat(name,updated) VALUES(?,?)', (owner, now))
            if job_id:
                db.execute("UPDATE jobs SET lease=? WHERE id=? AND owner=? AND status='processing'", (now+120, job_id, owner))

    def worker_online(self):
        with self.connect() as db:
            return bool(db.execute('SELECT 1 FROM heartbeat WHERE updated>? LIMIT 1', (time.time()-90,)).fetchone())

    def cached_research(self, key):
        with self.connect() as db:
            row = db.execute('SELECT result FROM research_cache WHERE key=? AND updated>?', (key, time.time()-21600)).fetchone()
        return json.loads(row['result']) if row else None

    def reserve_research(self, client):
        now = time.time()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM research_requests WHERE created<?', (now-86400,))
            count = db.execute('SELECT count(*) FROM research_requests WHERE client=?', (client,)).fetchone()[0]
            if count >= 8:
                raise LimitError('Daily channel research limit reached. Please try again tomorrow.')
            db.execute('INSERT INTO research_requests(client,created) VALUES(?,?)', (client, now))

    def save_research(self, key, result):
        with self.connect() as db:
            db.execute('INSERT OR REPLACE INTO research_cache(key,updated,result) VALUES(?,?,?)',
                       (key, time.time(), json.dumps(result)))

    def progress(self, job_id, owner, message):
        self.check_processing(job_id,owner)
        with self.connect() as db:
            changed = db.execute("UPDATE jobs SET message=?,updated=? WHERE id=? AND owner=? AND status='processing'", (message, time.time(), job_id, owner)).rowcount
            if not changed:
                raise RuntimeError('This job lease is no longer owned by this worker.')

    def check_processing(self,job,owner):
        with self.connect() as db:
            row=db.execute('SELECT status,owner FROM jobs WHERE id=?',(job,)).fetchone()
        if row and row['status'] in ('cancelling','cancelled'): raise JobCancelled('Stopped at your request.')
        if not row or row['owner']!=owner or row['status']!='processing': raise RuntimeError('This job lease is no longer owned by this worker.')

    def cancel(self,job):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT status FROM jobs WHERE id=?',(job,)).fetchone()
            if row and row['status'] in ('queued','processing'):
                state='cancelled' if row['status']=='queued' else 'cancelling'
                message='Stopped at your request.' if state=='cancelled' else 'Stopping at the next safe checkpoint…'
                db.execute('UPDATE jobs SET status=?,message=?,updated=? WHERE id=?',(state,message,time.time(),job))
                db.execute('UPDATE account_projects SET status=?,message=?,updated=? WHERE job=?',(state,message,time.time(),job))
            if row:
                db.execute("UPDATE automatic_uploads SET enabled=0,state='disabled',message='Stop requested. No remaining automatic uploads will start.',updated=? WHERE job=?",(time.time(),job))
        with self.connect() as db: return self.public(db.execute('SELECT * FROM jobs WHERE id=?',(job,)).fetchone())

    def save_progress(self,job,owner,value):
        with self.connect() as db:
            changed=db.execute("UPDATE jobs SET updated=updated WHERE id=? AND owner=? AND status='processing'",(job,owner)).rowcount
            if not changed: raise JobCancelled('Processing stopped or its worker changed.')
            db.execute('INSERT INTO job_progress VALUES(?,?) ON CONFLICT(job) DO UPDATE SET data=excluded.data',(job,json.dumps(value)))

    def finish(self, job_id, owner, result=None, error=None):
        with self.connect() as db:
            db.execute("UPDATE jobs SET status='cancelled',message='Stopped at your request.',result=NULL,lease=NULL,updated=? WHERE id=? AND owner=? AND status='cancelling'",(time.time(),job_id,owner))
            db.execute("UPDATE jobs SET status=?,message=?,result=?,updated=?,lease=NULL WHERE id=? AND owner=? AND status='processing'",
                       ('failed' if error else 'complete', error or ('Recommended Shorts are ready' if result and result.get('kind')=='recommendations' else 'Your Shorts are ready'), json.dumps(result) if result else None, time.time(), job_id, owner))
            # Keep account history after downloadable media has expired.
            row = db.execute('SELECT status,message,updated,result FROM jobs WHERE id=?', (job_id,)).fetchone()
            if row and row['status'] in ('complete','failed','cancelled'):
                snapshot = self.account_snapshot(json.loads(row['result'])) if row['result'] else None
                cloud=db.execute('SELECT 1 FROM project_storage WHERE job=?',(job_id,)).fetchone()
                db.execute('UPDATE account_projects SET status=?,message=?,updated=?,archive=?,available_until=? WHERE job=?',
                    (row['status'], row['message'], row['updated'], json.dumps(snapshot) if snapshot else None,
                     None if cloud else row['updated'] + int(os.getenv('RETENTION_HOURS','24')) * 3600, job_id))

    @staticmethod
    def account_snapshot(result):
        return {'source':result.get('source', {}), 'storage':result.get('storage'), 'clips':[
            {'index':i, 'start':clip.get('start',0), 'end':clip.get('end',0), 'metadata':clip.get('metadata',{}), 'analysis':clip.get('analysis')}
            for i, clip in enumerate(result.get('clips', []))]}

    def public(self, row):
        with self.connect() as db:
            ahead = db.execute("SELECT count(*) FROM jobs WHERE status IN ('queued','processing') AND created<?", (row['created'],)).fetchone()[0]
            progress=db.execute('SELECT data FROM job_progress WHERE job=?',(row['id'],)).fetchone()
        return {'id': row['id'], 'status': row['status'], 'message': row['message'],
                'mode':json.loads(row['options']).get('mode','create'),
                'progress':json.loads(progress[0]) if progress else None,
                'queue_ahead': ahead if row['status'] == 'queued' else 0,
                'created': row['created'], 'result': json.loads(row['result']) if row['result'] else None}
