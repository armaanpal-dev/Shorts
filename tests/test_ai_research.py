import json
import os
import time
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from service import llm,channel_research
from tests import test_service
from service.worker import process


def sample(video_id='abcdefghijk',owner='UCtest',privacy='public'):
    return {'id':video_id,'snippet':{'title':'Practical beginner advice','description':'Useful steps to test.','channelId':owner,'channelTitle':'Creator','publishedAt':'2026-11-01T00:00:00Z','liveBroadcastContent':'none'},
            'contentDetails':{'duration':'PT6M10S'},'statistics':{'viewCount':'12000','likeCount':'600','commentCount':'40'},'status':{'privacyStatus':privacy,'license':'youtube'}}


class AIResearchTests(unittest.TestCase):
    setUp=test_service.HostedTests.setUp
    request=test_service.HostedTests.request

    def connection(self, channel='UCtest'):
        with patch('service.youtube.channel',return_value={'id':channel,'title':'Test Creator','description':'Practical guides for beginners.'}):
            return self.app.youtube_connections.create('mock-google-access',3600)

    def test_research_needs_connection_and_provider_key(self):
        self.assertEqual(self.request('/api/ai/research','POST',{})['code'],410)
        connection=self.connection()
        with patch.dict(os.environ,{'GROQ_API_KEY':''}),patch('service.channel_research.Research.youtube') as youtube:
            result=self.request('/api/ai/research','POST',{'connection_id':connection['connection_id']})
            self.assertEqual(result['code'],400)
            self.assertIn('not enabled',result['body'].decode())
            youtube.assert_not_called()

    def test_private_videos_are_excluded_and_metrics_are_observed(self):
        self.assertIsNone(channel_research.video_data(sample(privacy='private'),'UCtest'))
        data=channel_research.video_data(sample(),'UCtest')
        self.assertEqual(data['views'],12000)
        self.assertEqual(data['duration_seconds'],370)
        with self.store.connect() as db:
            db.execute('INSERT INTO video_observations VALUES(?,?,?,?,?,?)',('UCtest',data['video_id'],time.time()-7200,10000,500,30))
        self.app.channel_research.observe('UCtest',[data])
        self.assertAlmostEqual(data['observed_views_per_hour'],1000,delta=1)
        self.assertEqual(data['observation_hours'],2.0)

    def test_niche_planning_validates_caches_and_limits_paid_requests(self):
        body={'niche':'Beginner fitness','source_titles':['A first workout']}
        with patch.dict(os.environ,{'GROQ_API_KEY':''}):
            self.assertEqual(self.request('/api/ai/niche-plan','POST',body)['code'],400)
        with patch.dict(os.environ,{'GROQ_API_KEY':'test-only','AI_RESEARCH_DAILY_LIMIT':'1'}),patch('service.llm.channel_plan',return_value={'positioning':'Small daily steps'}) as plan:
            self.assertEqual(self.request('/api/ai/niche-plan','POST',{'niche':'bad\ninput'})['code'],400)
            first=self.request('/api/ai/niche-plan','POST',body)
            self.assertEqual(first['code'],200)
            self.assertEqual(self.request('/api/ai/niche-plan','POST',body)['body'],first['body'])
            plan.assert_called_once()
            self.assertEqual(self.request('/api/ai/niche-plan','POST',{'niche':'Another niche'})['code'],429)

    def test_strategy_requires_complete_experiments_and_filters_promises(self):
        value={'audience':'Beginners','positioning':'Guaranteed viral channel','pillars':['A','B','C'],
               'formats':['Explain','Demonstrate','Compare'],'search_queries':['beginner guide'],
               'weekly_plan':[f'Experiment {i}' for i in range(7)]}
        with patch('service.llm.complete',return_value=value):
            result=llm.channel_plan({},[],'')
            self.assertNotIn('Guaranteed',result['positioning'])
            self.assertEqual(len(result['weekly_plan']),7)
            value['weekly_plan'].pop()
            with self.assertRaises(llm.AIError): llm.channel_plan({},[],'')

    def test_failed_ai_still_exports_a_clearly_identified_draft(self):
        self.store.beat('test-worker')
        saved=self.request('/api/jobs','POST',{**self.options,'ai_research':True})
        self.assertEqual(saved['code'],202)
        job=self.store.claim('test')
        segments=[{'start':i*5,'end':(i+1)*5,'text':'Why start small? Try one useful practical step today.'} for i in range(4)]
        source=Path(self.tmp.name)/'source.mp4'
        def render(source,folder,clip,segments,*args):
            folder.mkdir(parents=True);(folder/'short.mp4').write_bytes(b'synthetic')
            import engine
            engine.write_subtitles(folder,segments,clip['start'],clip['end'])
        with patch('engine.download',return_value=(source,{'title':'Test','url':self.options['url']})),patch('engine.transcribe',return_value=segments),patch('engine.render',side_effect=render),patch('service.editorial.prepare',return_value={}),patch('service.llm.research_clips',side_effect=llm.AIError('Unavailable')):
            result=process(self.store,job,'test')
        self.assertEqual(len(result['clips']),1)
        self.assertNotIn('analysis',result['clips'][0])
        self.assertIn('AI editorial analysis was unavailable',str(result['warnings']))

    def test_worker_survives_a_temporary_queue_outage(self):
        from service import worker
        stop=threading.Event()
        with patch('service.worker.Store',return_value=self.store),patch('service.worker.threading.Event',return_value=stop),patch('service.worker.threading.Thread'),patch('service.worker.signal.signal'),patch('service.worker.cleanup',side_effect=OSError('Temporary DNS failure')),patch.object(stop,'wait',side_effect=lambda seconds:stop.set()) as wait,self.assertLogs('shortlist.worker',level='ERROR'):
            worker.main()
        wait.assert_called_once_with(10)

    def test_model_cannot_invent_source_ids_or_override_real_statistics(self):
        video=channel_research.video_data(sample(),'UCtest')
        response={'recommendations':[{'video_id':'not_a_real_id','fit':'strong'},
            {'video_id':'abcdefghijk','views':999999999,'fit':'strong','reason':'Guaranteed viral content','short_angle':'A practical first step','hook_ideas':['Start small']} ]}
        with patch('service.llm.complete',return_value=response):
            result=llm.rank_videos({}, {},[video])
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]['views'],12000)
        self.assertNotIn('Guaranteed viral',result[0]['reason'])

    def test_transcript_selection_cannot_invent_boundaries_or_overlap(self):
        clip={'start':0,'end':20,'text':'A complete spoken passage.','metadata':{'title':'A passage'},'score':{}}
        candidates=[clip,{**clip,'start':10,'end':30}]
        response={'clips':[{'id':0,'start':-100,'end':9999,'reason':'Clear complete idea','hook':'A first step','title_options':['A useful first step']},{'id':1,'reason':'Overlapping passage'}]}
        with patch('engine.select_clips',return_value=candidates),patch('service.llm.complete',return_value=response):
            result=llm.legacy_candidate_review([], 'Source',2,10,30)
        self.assertEqual([(clip['start'],clip['end']) for clip in result],[(0,20)])
        self.assertIn('not a probability',result[0]['analysis']['basis'])
        with patch('engine.select_clips',return_value=candidates),patch('service.llm.complete',return_value={'clips':[{'id':999}]}):
            with self.assertRaises(llm.AIError): llm.legacy_candidate_review([], 'Source',1,10,30)

    def test_task_status_is_scoped_to_the_channel_and_cache_does_not_call_ai(self):
        a,b=self.connection(),self.connection('UCother')
        task='a'*32
        value={'channel':a['channel'],'strategy':{'positioning':'A specific test'},'recommendations':[]}
        with self.store.connect() as db:
            db.execute('INSERT INTO channel_research_tasks VALUES(?,?,?,?,?,?,?,?)',(task,'UCtest','',time.time(),time.time(),'complete','Ready',json.dumps(value)))
            db.execute('INSERT INTO channel_research_cache VALUES(?,?,?,?)',('UCtest','',time.time(),json.dumps(value)))
        result=self.request('/api/ai/research/status','POST',{'connection_id':b['connection_id'],'task_id':task})
        self.assertEqual(result['code'],404)
        with patch('service.llm.complete') as completion:
            result=self.request('/api/ai/research','POST',{'connection_id':a['connection_id']})
            self.assertTrue(json.loads(result['body'])['cached'])
            completion.assert_not_called()

    def test_full_research_saves_grounded_result_and_excludes_seen_sources_on_refresh(self):
        saved=self.connection();connection=self.app.youtube_connections.get(saved['connection_id'])
        own=channel_research.video_data(sample(),'UCtest')
        other=channel_research.video_data(sample('lmnopqrstuv','UCother'),'UCtest')
        plan={'audience':'Beginners','positioning':'Practical steps','search_queries':['beginner tips'],'pillars':['First steps'],'formats':['Quick explanation'],'weekly_plan':['Test one hook'],'limitations':['Small sample']}
        with patch.object(self.app.channel_research,'context',return_value=(connection['channel'],[own])),\
             patch.object(self.app.channel_research,'youtube',return_value={'items':[{'id':{'videoId':other['video_id']}}]}),\
             patch.object(self.app.channel_research,'videos',return_value=[other]),\
             patch('service.llm.channel_plan',return_value=plan),\
             patch('service.llm.rank_videos',side_effect=lambda channel,plan,videos:[{**v,'fit':'test','reason':'Review the source','short_angle':'A clear step'} for v in videos]) as rank:
            for refresh in (False,True):
                task=('c' if not refresh else 'd')*32
                with self.store.connect() as db:
                    db.execute('INSERT INTO channel_research_tasks VALUES(?,?,?,?,?,?,?,?)',(task,'UCtest','',time.time(),time.time(),'processing','Starting',None))
                channel_research.SLOTS.acquire()
                self.app.channel_research.run(task,connection,'',refresh)
                data=self.app.channel_research.status('UCtest',task)
                self.assertEqual(data['status'],'complete',data)
                self.assertEqual(len(data['result']['recommendations']),0 if refresh else 2)
        self.assertEqual(rank.call_count,1)


if __name__=='__main__':
    unittest.main()
