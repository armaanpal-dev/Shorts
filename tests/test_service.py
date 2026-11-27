import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import engine
from service.api import API
from service.store import LimitError, Store
from service.worker import cleanup, process


class HostedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = API(self.tmp.name)
        self.store = self.app.store
        self.options = {'url':'https://youtu.be/abcdefghijk','count':1,'min_seconds':10,'max_seconds':20,'layout':'Fit','burn':True}
        self.envpatch = patch.dict(os.environ, {'MAX_QUEUE':'10','DAILY_JOB_LIMIT':'30','PER_IP_DAILY_LIMIT':'3',
            'ALLOWED_ORIGINS':'https://shortlist.example','TRUST_PROXY':'false','RETENTION_HOURS':'1',
            'SPEECH_PROVIDER':'Local','WRITING_PROVIDER':'Local draft','MIN_FREE_DISK_MB':'0'})
        self.envpatch.start(); self.addCleanup(self.envpatch.stop)

    def request(self,path,method='GET',body=None,token=None,origin=None,extra=None):
        data = json.dumps(body).encode() if body is not None else b''
        route,_,query=path.partition('?')
        env={'REQUEST_METHOD':method,'PATH_INFO':route,'QUERY_STRING':query,'REMOTE_ADDR':'127.0.0.1',
             'CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(data)),'wsgi.input':io.BytesIO(data)}
        if token: env['HTTP_AUTHORIZATION']='Bearer '+token
        if origin: env['HTTP_ORIGIN']=origin
        env.update(extra or {})
        response={}
        def start(code,headers):response.update(code=int(code[:3]),headers=dict(headers))
        response['body']=b''.join(self.app(env,start))
        return response

    def submit(self):
        self.store.beat('test-worker')
        response=self.request('/api/jobs','POST',self.options)
        self.assertEqual(response['code'],202)
        return json.loads(response['body'])

    def complete(self,project):
        job=self.store.claim('worker')
        folder=Path(self.tmp.name)/project['id']/'short-1'
        folder.mkdir(parents=True)
        text='Why does this useful test show how the service works? Here are three simple steps to follow.'
        meta=engine.draft_metadata(text,'Test source')
        clip={'start':0,'end':15,'text':text,'metadata':meta,'score':engine.score(text,meta,15)}
        (folder/'short.mp4').write_bytes(b'0123456789')
        (folder/'captions.srt').write_text('1\n00:00:00,000 --> 00:00:15,000\nHello')
        engine.save_package(folder,clip,{'title':'Test source','url':self.options['url']})
        self.store.finish(project['id'],'worker',result={'source':{'title':'Test source','url':self.options['url']},'clips':[clip]})
        return folder

    def test_offline_worker_rejects_submission(self):
        self.assertEqual(self.request('/api/jobs','POST',self.options)['code'],503)

    def test_create_poll_and_job_access_is_private(self):
        p=self.submit()
        self.assertEqual(self.request('/api/jobs/'+p['id'])['code'],404)
        self.assertEqual(self.request('/api/jobs/'+p['id'],token='wrong')['code'],404)
        response=self.request('/api/jobs/'+p['id'],token=p['token'])
        self.assertEqual(json.loads(response['body'])['status'],'queued')
        self.assertNotIn(p['token'],response['body'].decode())

    def test_validation_and_cors(self):
        self.store.beat('worker')
        self.assertEqual(self.request('/api/jobs','POST',{**self.options,'count':True})['code'],400)
        self.assertEqual(self.request('/api/jobs','POST',{**self.options,'url':'https://localhost/file'})['code'],400)
        self.assertEqual(self.request('/api/health',origin='https://evil.example')['code'],403)
        self.assertEqual(self.request('/api/health',origin='https://shortlist.example')['headers']['Access-Control-Allow-Origin'],'https://shortlist.example')
        self.assertEqual(self.request('/api/jobs','OPTIONS',origin='https://shortlist.example')['code'],204)

    def test_daily_limits_and_queue_capacity(self):
        with patch.dict(os.environ,{'PER_IP_DAILY_LIMIT':'1'}):
            self.store.submit(self.options,'one-client')
            with self.assertRaises(LimitError):self.store.submit(self.options,'one-client')
        with patch.dict(os.environ,{'MAX_QUEUE':'1'}):
            with self.assertRaises(LimitError):self.store.submit(self.options,'second-client')

    def test_claim_is_exclusive_and_restart_recovers(self):
        p=self.submit()
        self.assertIsNotNone(self.store.claim('worker-one'))
        self.assertIsNone(self.store.claim('worker-two'))
        with self.store.connect() as db:db.execute('UPDATE jobs SET lease=? WHERE id=?',(time.time()-1,p['id']))
        reclaimed=self.store.claim('worker-two')
        self.assertEqual(reclaimed['id'],p['id'])
        self.store.finish(p['id'],'worker-one',error='stale worker')
        self.assertEqual(self.store.authorized(p['id'],p['token'])['status'],'processing')
        self.store.finish(p['id'],'worker-two',error='valid worker')
        self.assertEqual(self.store.authorized(p['id'],p['token'])['status'],'failed')

    def test_private_downloads_and_video_ranges(self):
        p=self.submit();self.complete(p)
        base=f'/api/jobs/{p["id"]}/clips/0/video'
        self.assertEqual(self.request(base)['code'],404)
        response=self.request(base+'?token='+p['token'],extra={'HTTP_RANGE':'bytes=2-5'})
        self.assertEqual(response['code'],206);self.assertEqual(response['body'],b'2345')
        self.assertEqual(response['headers']['Content-Range'],'bytes 2-5/10')
        response=self.request(base+'?token='+p['token'],extra={'HTTP_RANGE':'bytes=-3'})
        self.assertEqual(response['body'],b'789')
        response=self.request(base+'?token='+p['token'],extra={'HTTP_RANGE':'bytes=99-100'})
        self.assertEqual(response['code'],416)
        self.assertEqual(self.request('/api/jobs/'+p['id']+'/clips/0/package?token='+p['token'])['code'],200)

    def test_edit_updates_score_and_publishing_kit(self):
        p=self.submit();folder=self.complete(p)
        meta={'title':'Why does this useful test show how the service works?', 'caption':'Three useful steps.',
              'description':'Follow these steps to test the service.', 'tags':['test','service'], 'hashtags':['#Shorts']}
        path=f'/api/jobs/{p["id"]}/clips/0'
        self.assertEqual(self.request(path,'PATCH',meta,token='wrong')['code'],404)
        response=self.request(path,'PATCH',meta,token=p['token'])
        self.assertEqual(response['code'],200)
        self.assertEqual(json.loads(response['body'])['clip']['metadata']['title'],meta['title'])
        self.assertIn(meta['title'],(folder/'publish.txt').read_text())
        self.assertEqual(self.request(path,'PATCH',{**meta,'title':'x'*101},token=p['token'])['code'],400)

    def test_cleanup_expires_files_without_resetting_quota(self):
        p=self.submit();folder=self.complete(p)
        with self.store.connect() as db:db.execute('UPDATE jobs SET updated=? WHERE id=?',(time.time()-7200,p['id']))
        cleanup(self.store)
        self.assertFalse(folder.exists())
        self.assertEqual(self.store.authorized(p['id'],p['token'])['status'],'expired')
        with patch.dict(os.environ,{'PER_IP_DAILY_LIMIT':'1'}):
            self.assertEqual(self.request('/api/jobs','POST',self.options)['code'],429)

    def test_worker_orchestration_exports_each_clip(self):
        p=self.submit();job=self.store.claim('test')
        segments=[{'start':i*5,'end':(i+1)*5,'text':'Why should you try these three practical steps today?'} for i in range(4)]
        source=Path(self.tmp.name)/'source.mp4'
        def fake_render(source,folder,clip,segments,*args):
            folder.mkdir(parents=True);(folder/'short.mp4').write_bytes(b'video')
            engine.write_subtitles(folder,segments,clip['start'],clip['end'])
        with patch('engine.download',return_value=(source,{'title':'Test','url':self.options['url']})),patch('engine.transcribe',return_value=segments),patch('engine.render',side_effect=fake_render):
            result=process(self.store,job,'test')
        self.assertEqual(len(result['clips']),1)
        self.assertTrue((Path(self.tmp.name)/p['id']/'short-1'/'short-package.zip').exists())


if __name__=='__main__':unittest.main()
