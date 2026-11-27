import json
import time
import unittest
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch
from service.recommendations import analyze
from service.worker import process
from tests import test_service


class PublishingPlanTests(unittest.TestCase):
    setUp=test_service.HostedTests.setUp
    request=test_service.HostedTests.request
    complete=test_service.HostedTests.complete

    def connection(self,channel='UCtest'):
        with patch('service.youtube.channel',return_value={'id':channel,'title':'Test Creator'}):
            return self.app.youtube_connections.create('mock-access-token',3600)

    def automatic(self):
        return {'channel_id':'UCtest','privacy':'private','made_for_kids':False,
                'publish_at':datetime.fromtimestamp(time.time()+86400,timezone.utc).isoformat(timespec='seconds').replace('+00:00','Z'),'interval_minutes':1440}

    def ready(self):
        job,token=self.store.submit({**self.options,'automatic_upload':self.automatic()},'plan-test')
        project={'id':job,'token':token};self.complete(project)
        with self.store.connect() as db:
            result=json.loads(db.execute('SELECT result FROM jobs WHERE id=?',(job,)).fetchone()[0])
            result['clips']*=2
            db.execute('UPDATE jobs SET result=? WHERE id=?',(json.dumps(result),job))
        return project

    def test_automatic_upload_requires_explicit_consent_and_a_channel(self):
        self.store.beat('test')
        enabled={'enabled':True,'rights':True,'confirmed':True,'made_for_kids':False,'privacy':'private'}
        self.assertEqual(self.request('/api/jobs','POST',{**self.options,'automatic_upload':enabled})['code'],400)
        connection=self.connection()
        with patch.object(self.app.automatic,'resume'):
            for change in ({'rights':False},{'confirmed':False},{'made_for_kids':None}):
                self.assertEqual(self.request('/api/jobs','POST',{**self.options,'connection_id':connection['connection_id'],'automatic_upload':{**enabled,**change}})['code'],400)
            result=self.request('/api/jobs','POST',{**self.options,'connection_id':connection['connection_id'],'automatic_upload':enabled})
        self.assertEqual(result['code'],202)
        job=json.loads(result['body'])['id'];plan=self.app.automatic.status(job)
        self.assertTrue(plan['enabled']);self.assertEqual(plan['channel'],'UCtest')
        self.assertNotIn('mock-access-token',json.dumps(plan))

    def test_automatic_runner_schedules_each_short_once_with_spacing(self):
        project=self.ready();connection=self.connection();job=project['id']
        def upload(job,index,raw):
            with self.store.connect() as db:
                db.execute('INSERT INTO youtube_uploads(job,clip,channel,status,message,updated,publish_at,actual_publish_at) VALUES(?,?,?,?,?,?,?,?)',
                    (job,index,'UCtest','complete','Uploaded',time.time(),raw['publish_at'],raw['publish_at']))
        with patch.object(self.app.youtube,'start',side_effect=upload) as start,patch('service.automatic_uploads.time.sleep'):
            self.app.automatic.run(job,connection['connection_id'])
            self.app.automatic.run(job,connection['connection_id'])
        self.assertEqual(start.call_count,2)
        a,b=[datetime.fromisoformat(c.args[2]['publish_at'].replace('Z','+00:00')) for c in start.call_args_list]
        self.assertEqual((b-a).total_seconds(),86400)
        self.assertEqual(self.app.automatic.status(job)['state'],'complete')

    def test_off_switch_prevents_remaining_uploads_and_expired_auth_pauses(self):
        project=self.ready();connection=self.connection();job=project['id']
        self.app.automatic.toggle(job,False)
        with patch.object(self.app.youtube,'start') as start:
            self.app.automatic.run(job,connection['connection_id']);start.assert_not_called()
        with self.store.connect() as db: db.execute("UPDATE automatic_uploads SET enabled=1,state='waiting' WHERE job=?",(job,))
        self.app.youtube_connections.rows.clear()
        self.app.automatic.run(job,connection['connection_id'])
        self.assertEqual(self.app.automatic.status(job)['state'],'needs_connection')

    def test_automatic_plan_and_resume_are_scoped_to_project_and_channel(self):
        project=self.ready();wrong=self.connection('UCother');path=f"/api/jobs/{project['id']}/automatic-upload"
        self.assertEqual(self.request(path,token='incorrect')['code'],404)
        self.assertEqual(self.request(path,'PATCH',{'enabled':True,'connection_id':wrong['connection_id']},project['token'])['code'],400)
        self.assertEqual(self.request(path,'PATCH',{'enabled':False},project['token'])['code'],200)

    def test_restart_retains_plan_and_requires_new_authorization(self):
        from service.automatic_uploads import AutomaticUploads
        project=self.ready();original=self.app.automatic.status(project['id'])
        restarted=AutomaticUploads(self.store,self.app.youtube_connections,self.app.youtube)
        saved=restarted.status(project['id'])
        self.assertEqual(saved['settings'],original['settings'])
        self.assertEqual(saved['state'],'needs_connection')
        self.assertTrue(saved['enabled'])

    def test_created_manual_set_can_enable_scheduled_uploads_later(self):
        job,token=self.store.submit(self.options,'existing-set');self.complete({'id':job,'token':token})
        self.app.accounts.link(job,token,'UCtest')
        plan=self.app.automatic.status(job)
        self.assertFalse(plan['configured']);self.assertTrue(plan['can_configure'])
        path=f'/api/jobs/{job}/automatic-upload';connection=self.connection()
        settings={**self.automatic(),'enabled':True,'confirmed':True,'rights':True}
        with patch.object(self.app.automatic,'resume'):
            result=self.request(path,'PATCH',{'connection_id':connection['connection_id'],'settings':settings},token)
        self.assertEqual(result['code'],200)
        saved=json.loads(result['body']);self.assertTrue(saved['enabled'])
        self.assertEqual(saved['settings']['publish_at'],settings['publish_at'])
        self.app.automatic.toggle(job,False)
        other=self.connection('UCother')
        self.assertEqual(self.request(path,'PATCH',{'connection_id':other['connection_id'],'settings':settings},token)['code'],400)
        self.assertEqual(self.app.automatic.status(job)['channel'],'UCtest')

    def segments(self):
        text='Why should you start with one useful practical step today? Here are three clear steps that solve this common beginner problem.'
        return [{'start':0,'end':20,'text':text},{'start':580,'end':600,'text':text+' Finish by checking the result.'}]

    def test_recommendations_include_end_of_source_and_never_render(self):
        segments=self.segments();result=analyze(segments,'Practical steps',10,30)
        self.assertEqual(result['transcript_end_seconds'],600)
        self.assertEqual(result['recommended_count'],2)
        self.assertTrue(any(c['start']==580 for c in result['recommendations']))
        job,_=self.store.submit({**self.options,'mode':'recommend'},'recommend-test');row=self.store.claim('test')
        with patch('engine.download',return_value=(Path(self.tmp.name)/'source.mp4',{'title':'Practical steps','url':self.options['url']})) as download,patch('engine.transcribe',return_value=segments),patch('engine.render') as render,patch('service.cloud_storage.upload_clip') as cloud:
            result=process(self.store,row,'test')
        self.assertTrue(download.call_args.kwargs['audio_only'])
        self.assertEqual(result['kind'],'recommendations');self.assertEqual(result['clips'],[])
        render.assert_not_called();cloud.assert_not_called()

    def test_selected_recommendations_require_original_project_access(self):
        options={**self.options,'mode':'recommend'};options['url']='https://www.youtube.com/watch?v=abcdefghijk'
        job,token=self.store.submit(options,'rec');self.store.claim('test')
        recommendation=analyze(self.segments(),'Practical steps',10,20)
        self.store.finish(job,'test',{'kind':'recommendations','source':{'title':'Practical steps','url':options['url']},'clips':[],
            'selection_settings':{'min_seconds':10,'max_seconds':20},**recommendation})
        self.store.beat('test')
        reference={'id':job,'token':'incorrect','indices':[1]}
        self.assertEqual(self.request('/api/jobs','POST',{**self.options,'recommendation_ref':reference})['code'],400)
        reference['token']=token
        response=self.request('/api/jobs','POST',{**self.options,'recommendation_ref':reference})
        self.assertEqual(response['code'],202)
        saved=self.store.authorized(json.loads(response['body'])['id'],json.loads(response['body'])['token'])
        self.assertEqual(json.loads(saved['options'])['recommended_moments'][0]['start'],580)


if __name__=='__main__': unittest.main()
