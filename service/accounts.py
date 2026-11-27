"""Channel-owned project history; no Google credentials are written to this database."""
import hashlib
import json
import os
import secrets
import time


class Accounts:
    def __init__(self, store):
        self.store = store

    def profile(self, channel):
        now = time.time()
        with self.store.connect() as db:
            db.execute('''INSERT INTO channel_accounts(channel,profile,created,updated) VALUES(?,?,?,?)
                ON CONFLICT(channel) DO UPDATE SET profile=excluded.profile,updated=excluded.updated''',
                (channel['id'], json.dumps(channel), now, now))
            return dict(db.execute('SELECT created,updated FROM channel_accounts WHERE channel=?', (channel['id'],)).fetchone())

    def link(self, job_id, token, channel_id):
        row = self.store.authorized(job_id, token)
        if not row:
            return False
        snapshot = self.store.account_snapshot(json.loads(row['result'])) if row['result'] else None
        with self.store.connect() as db:
            # Existing ownership cannot be transferred by switching channels.
            db.execute('''INSERT OR IGNORE INTO account_projects
                (job,channel,created,updated,options,status,message,archive,available_until) VALUES(?,?,?,?,?,?,?,?,?)''',
                (job_id, channel_id, row['created'], row['updated'], row['options'], row['status'], row['message'],
                 json.dumps(snapshot) if snapshot else None,
                 row['updated'] + int(os.getenv('RETENTION_HOURS','24')) * 3600 if row['status']=='complete' else None))
            return db.execute('SELECT channel FROM account_projects WHERE job=?', (job_id,)).fetchone()[0] == channel_id

    def history(self, connection, imports):
        channel = connection['channel']
        dates = self.profile(channel)
        for project in imports:
            self.link(project['id'], project['token'], channel['id'])
        with self.store.connect() as db:
            # Older uploads already prove that this channel used the project.
            old_jobs = db.execute('''SELECT DISTINCT j.id,j.token_hash FROM jobs j JOIN youtube_uploads u ON u.job=j.id
                LEFT JOIN account_projects a ON a.job=j.id WHERE u.channel=? AND a.job IS NULL''', (channel['id'],)).fetchall()
            for old in old_jobs:
                row = db.execute('SELECT * FROM jobs WHERE id=?', (old['id'],)).fetchone()
                snapshot = self.store.account_snapshot(json.loads(row['result'])) if row['result'] else None
                db.execute('INSERT OR IGNORE INTO account_projects VALUES(?,?,?,?,?,?,?,?,?)',
                    (row['id'],channel['id'],row['created'],row['updated'],row['options'],row['status'],row['message'],
                     json.dumps(snapshot) if snapshot else None,row['updated']+int(os.getenv('RETENTION_HOURS','24'))*3600))
            rows = db.execute('''SELECT a.*,j.status AS live_status,j.message AS live_message,j.result AS live_result,
                j.updated AS live_updated,s.manifest AS cloud_manifest FROM account_projects a LEFT JOIN jobs j ON j.id=a.job
                LEFT JOIN project_storage s ON s.job=a.job
                WHERE a.channel=? ORDER BY a.created DESC''', (channel['id'],)).fetchall()
            uploads = db.execute('SELECT * FROM youtube_uploads WHERE channel=? ORDER BY updated DESC', (channel['id'],)).fetchall()
            db.execute('DELETE FROM account_project_access WHERE expires<?', (time.time(),))
            projects = []
            for row in rows:
                options = json.loads(row['options'])
                snapshot = self.store.account_snapshot(json.loads(row['live_result'])) if row['live_result'] else json.loads(row['archive'] or '{}')
                status = row['live_status'] or row['status']
                available_until = row['available_until'] or ((row['live_updated'] or row['updated']) + int(os.getenv('RETENTION_HOURS','24'))*3600)
                available = status == 'complete' and (bool(row['cloud_manifest']) or available_until > time.time()) and bool(row['live_result'])
                access = None
                if row['live_status'] and row['live_status'] != 'expired':
                    access = secrets.token_urlsafe(32)
                    db.execute('INSERT INTO account_project_access VALUES(?,?,?,?)',
                        (hashlib.sha256(access.encode()).hexdigest(),row['job'],channel['id'],connection['expires_at']))
                projects.append({'id':row['job'], 'created':row['created'], 'updated':row['live_updated'] or row['updated'],
                    'status':status, 'message':row['live_message'] or row['message'], 'requested_clips':options.get('count'),
                    'source':snapshot.get('source') or {'title':'Video project', 'url':options.get('url')},
                    'clips':snapshot.get('clips', []), 'media_available':available, 'available_until':None if row['cloud_manifest'] else available_until,
                    'storage_backend':'supabase' if row['cloud_manifest'] else 'local',
                    'access_token':access})
            uploaded = []
            for row in uploads:
                item = dict(row)
                item['metadata'] = json.loads(item['metadata']) if item.get('metadata') else None
                # Old records have no metadata snapshot; use the stored project summary if available.
                if not item['metadata']:
                    project = next((p for p in projects if p['id']==item['job']), None)
                    clip = next((c for c in project['clips'] if c['index']==item['clip']), None) if project else None
                    item['metadata'] = clip['metadata'] if clip else {'title':f"Short {item['clip']+1}"}
                if item['status']=='uploading' and item['updated'] < time.time()-300:
                    item.update(status='unknown',message='Upload interrupted. Check YouTube Studio before retrying.')
                uploaded.append(item)
        from service.cloud_storage import configured
        return {'channel':channel, 'account':dates, 'projects':projects, 'uploads':uploaded, 'storage_backend':'supabase' if configured() else 'local',
                'stats':{'projects':len(projects), 'shorts':sum(len(p['clips']) for p in projects),
                         'uploaded':sum(u['status']=='complete' for u in uploaded)}}
