"""Saved, opt-in publishing plans. OAuth credentials remain in memory."""
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from service import youtube


def settings(raw, connection):
    if raw is None: return None
    if not isinstance(raw,dict) or type(raw.get('enabled')) is not bool:
        raise ValueError('Invalid automatic-upload setting.')
    if not raw['enabled']: return None
    if not connection: raise ValueError('Connect your YouTube channel before enabling automatic uploads.')
    if raw.get('confirmed') is not True or raw.get('rights') is not True or type(raw.get('made_for_kids')) is not bool:
        raise ValueError('Confirm automatic publishing, audience and ownership rights first.')
    privacy=raw.get('privacy','private')
    if privacy not in ('private','public','unlisted'): raise ValueError('Choose automatic-upload visibility.')
    publish_at=youtube.publish_time(raw.get('publish_at'))
    interval=raw.get('interval_minutes',1440)
    if type(interval) is not int or not 10<=interval<=10080: raise ValueError('Publication spacing must be between 10 minutes and seven days.')
    if publish_at and privacy!='private': raise ValueError('Scheduled uploads must stay private until publication.')
    return {'channel_id':connection['channel']['id'],'privacy':privacy,'made_for_kids':raw['made_for_kids'],
            'publish_at':publish_at,'interval_minutes':interval}


class AutomaticUploads:
    def __init__(self,store,connections,uploads):
        self.store,self.connections,self.uploads=store,connections,uploads
        self.lock=threading.RLock();self.running={};self.keys={}
        with self.store.connect() as db:
            db.execute("UPDATE automatic_uploads SET state='needs_connection',message='The studio restarted. Reconnect the destination channel to resume saved automatic uploads.' WHERE enabled=1 AND state IN ('waiting','uploading')")

    def status(self,job):
        with self.store.connect() as db:
            row=db.execute('SELECT * FROM automatic_uploads WHERE job=?',(job,)).fetchone()
            project=db.execute('SELECT status,result FROM jobs WHERE id=?',(job,)).fetchone()
        can_configure=bool(project and project['status']=='complete' and project['result'] and json.loads(project['result']).get('clips'))
        if not row: return {'configured':False,'enabled':False,'state':'disabled','can_configure':can_configure,'message':'Automatic uploads are off. You can enable them for this created set, or schedule each Short below.'}
        value=dict(row);value['configured']=True;value['enabled']=bool(value['enabled']);value['settings']=json.loads(value['settings'])
        value['can_configure']=can_configure
        return value

    def configure(self,job,raw,connection):
        saved=settings(raw,connection)
        if not saved: raise ValueError('Review and confirm the publishing settings before enabling automatic uploads.')
        with self.lock:
            plan=self.status(job)
            if not plan['can_configure']: raise ValueError('Create this set first before configuring its automatic uploads.')
            if plan['configured'] and (plan['enabled'] or plan['channel']!=saved['channel_id']): raise ValueError('Turn off the saved plan and connect its original channel before changing publishing settings.')
            with self.store.connect() as db:
                db.execute('INSERT INTO automatic_uploads VALUES(?,?,?,?,?,?,?) ON CONFLICT(job) DO UPDATE SET enabled=1,settings=excluded.settings,state=excluded.state,message=excluded.message,updated=excluded.updated',
                    (job,saved['channel_id'],1,json.dumps(saved),'waiting','Preparing automatic uploads for the remaining Shorts.',time.time()))
        self.resume(connection)
        return self.status(job)

    def update(self,job,state,message):
        with self.store.connect() as db:
            db.execute('UPDATE automatic_uploads SET state=?,message=?,updated=? WHERE job=?',(state,message,time.time(),job))

    def toggle(self,job,enabled,connection=None):
        if type(enabled) is not bool: raise ValueError('Choose whether automatic uploads are on or off.')
        with self.lock:
            plan=self.status(job)
            if not plan['configured']: raise ValueError('Set up this set’s publishing settings before enabling automatic uploads.')
            if enabled and (not connection or connection['channel']['id']!=plan['channel']):
                raise ValueError('Reconnect the original destination channel to resume automatic uploads.')
            with self.store.connect() as db:
                project=db.execute('SELECT status FROM jobs WHERE id=?',(job,)).fetchone()
                if enabled and (not project or project['status'] in ('cancelled','cancelling','failed','expired')):
                    raise ValueError('This project has stopped or expired. Create a new set to enable automatic uploads.')
                db.execute('UPDATE automatic_uploads SET enabled=?,state=?,message=?,updated=? WHERE job=?',
                    (int(enabled),'waiting' if enabled else 'disabled','Waiting for finished Shorts.' if enabled else 'Automatic uploads are off. Uploads already started and confirmed YouTube schedules continue.',time.time(),job))
        if enabled: self.resume(connection)
        return self.status(job)

    def resume(self,connection):
        channel=connection['channel']['id']
        with self.store.connect() as db:
            rows=db.execute("SELECT job FROM automatic_uploads WHERE channel=? AND enabled=1 AND state IN ('waiting','uploading','needs_connection')",(channel,)).fetchall()
        for row in rows:
            with self.lock:
                self.keys[row['job']]=connection['connection_id']
                if row['job'] in self.running: continue
                token=object();self.running[row['job']]=token
            threading.Thread(target=self.run,args=(row['job'],connection['connection_id'],token),daemon=True).start()

    def release(self,job,token):
        if self.running.get(job) is token: self.running.pop(job,None);self.keys.pop(job,None)

    def run(self,job,key,token=None):
        try:
            while True:
                with self.lock:
                    plan=self.status(job)
                    if not plan['enabled']: self.release(job,token);return
                with self.lock: key=self.keys.get(job,key)
                try: connection=self.connections.get(key)
                except youtube.ConnectionExpired:
                    with self.lock:
                        if self.keys.get(job,key)!=key: continue
                        self.update(job,'needs_connection','Reconnect the destination YouTube channel to resume automatic uploads. Your plan is saved.')
                        self.release(job,token)
                    return
                with self.store.connect() as db:
                    project=db.execute('SELECT status,result FROM jobs WHERE id=?',(job,)).fetchone()
                if not project or project['status'] in ('failed','expired','cancelled','cancelling'):
                    self.update(job,'failed','The video project is unavailable. No further automatic uploads will start.');return
                if project['status']!='complete': time.sleep(3);continue
                result=json.loads(project['result']);clips=result.get('clips',[])
                complete=True
                for index,clip in enumerate(clips):
                    rows=self.uploads.status(job,index)['uploads']
                    row=next((row for row in rows if row['channel']==plan['channel']),None)
                    if row and row['status']=='complete':
                        if row.get('publish_at') and not row.get('actual_publish_at'):
                            self.update(job,'needs_review','YouTube did not confirm a publication schedule. Review the upload in YouTube Studio.');return
                        continue
                    complete=False
                    if row:
                        if row['status']!='uploading':
                            self.update(job,'needs_review','An upload needs attention. Check YouTube Studio and the Short’s upload status before retrying.');return
                        break
                    with self.lock:
                        current=self.status(job)
                        if not current['enabled']: self.release(job,token);return
                        saved=current['settings'];publish_at=saved['publish_at']
                        if publish_at:
                            date=datetime.fromisoformat(publish_at.replace('Z','+00:00'))+timedelta(minutes=index*saved['interval_minutes'])
                            publish_at=date.astimezone(timezone.utc).isoformat().replace('+00:00','Z')
                        try:
                            self.uploads.start(job,index,{'access_token':connection['access_token'],'channel_id':plan['channel'],
                                'privacy':saved['privacy'],'publish_at':publish_at,'made_for_kids':saved['made_for_kids'],
                                'metadata':clip['metadata'],'confirmed':True})
                        except youtube.YouTubeError as error:
                            if 'Two uploads are already running' in str(error): break
                            self.update(job,'needs_review',str(error));return
                        self.update(job,'uploading',f'Automatically uploading Short {index+1}/{len(clips)}. Turn off to stop remaining uploads.')
                    break
                if complete:
                    with self.lock:
                        self.update(job,'complete','All Shorts were uploaded. Check each upload for visibility and any confirmed publication time.')
                        self.release(job,token)
                    return
                time.sleep(3)
        except Exception:
            try: self.update(job,'needs_connection','Automatic uploads paused after a service interruption. Reconnect your channel to resume safely.')
            except Exception: pass
        finally:
            with self.lock:
                self.release(job,token)
