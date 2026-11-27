import base64
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx
import requests

from service import editorial, analytics, research, llm
from service.store import JobCancelled
from service.studio_runtime import configure
configure()
from studio import gemini


class VideoReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.source=Path(self.temp.name)/'source.mp4'
        self.source.write_bytes(b'original')
        settings=patch('service.editorial.vision_settings',return_value=('test-key',['gemini-test'],None))
        settings.start();self.addCleanup(settings.stop)

    def encode(self, args, **kwargs):
        Path(args[-1]).write_bytes(b'proxy-video-with-audio')

    def test_video_bytes_are_sent_and_relative_times_are_bound_to_real_excerpt(self):
        response={'events':[{'start':10,'end':30,'observation':'A visible demonstration.'},
                            {'start':-1,'end':50,'observation':'invalid'},
                            {'start':1,'end':float('nan'),'observation':'invalid'}]}
        with patch('engine.run_media',side_effect=self.encode) as encode, patch.object(gemini,'generate',return_value=(response,2,3)) as generate:
            result=editorial.inspect_video(self.source,900,'Demo',start=300,end=600)
        self.assertEqual(result['status'],'complete')
        self.assertEqual(result['ranges'],[{'start':300,'end':600}])
        self.assertEqual([(e['start'],e['end']) for e in result['events']],[(310,330)])
        data=generate.call_args.kwargs['media_parts'][0]['inlineData']
        self.assertEqual(base64.b64decode(data['data']),b'proxy-video-with-audio')
        self.assertEqual(data['mimeType'],'video/mp4')
        self.assertIn('0:a:0?',encode.call_args.args[0])
        self.assertEqual(result['tokens'],5)

    def test_review_cap_reports_gaps_and_reaches_the_end(self):
        with patch.dict(os.environ,SHORTLIST_VIDEO_REVIEW_WINDOWS='2'), patch('engine.run_media',side_effect=self.encode), patch.object(gemini,'generate',return_value=({'events':[]},0,0)):
            result=editorial.inspect_video(self.source,1500)
        self.assertEqual(result['status'],'partial')
        self.assertEqual(result['ranges'],[{'start':0,'end':300},{'start':1200,'end':1500}])
        self.assertIn('gaps',str(result['warnings']))

    def test_provider_failure_preserves_only_completed_coverage(self):
        with patch('engine.run_media',side_effect=self.encode), patch.object(gemini,'generate',side_effect=[({'events':[]},0,0),gemini.GeminiError('timeout','Unavailable')]):
            result=editorial.inspect_video(self.source,900)
        self.assertEqual(result['status'],'partial')
        self.assertEqual(result['ranges'],[{'start':0,'end':300}])

    def test_no_key_never_claims_video_was_watched(self):
        with patch('service.editorial.vision_settings',return_value=('',[],None)),patch.object(gemini,'generate') as generate:
            result=editorial.inspect_video(self.source,20)
        self.assertEqual(result['status'],'unavailable')
        self.assertFalse(result['ranges'])
        generate.assert_not_called()

    def test_cancellation_is_not_swallowed_as_unavailable_analysis(self):
        with patch('engine.run_media',side_effect=JobCancelled()):
            with self.assertRaises(JobCancelled):
                editorial.inspect_video(self.source,30)

    def test_transport_keeps_video_and_prompt_in_same_request(self):
        gemini.reset()
        response=httpx.Response(200,json={'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':'{"events":[]}'}]}}]})
        media={'inlineData':{'mimeType':'video/mp4','data':'YQ=='}}
        with patch.object(gemini.httpx,'post',return_value=response) as post:
            gemini.generate('test-key','gemini-test','Inspect video',media_parts=[media])
        self.assertEqual(post.call_args.kwargs['json']['contents'][0]['parts'],[media,{'text':'Inspect video'}])


class PublishingReviewTests(unittest.TestCase):
    def clip(self):
        import engine
        return {'start':10,'end':30,'text':'Here is a practical demonstration of the first useful step.',
                'metadata':engine.draft_metadata('A practical demonstration.','Demo'),
                'analysis':{'reason':'A complete demonstration.','review_notes':[]}}

    def test_publishing_updates_metadata_and_keeps_server_evidence_and_boundaries(self):
        clip=self.clip()
        package={'metadata':{'title':'Try this first step','caption':'A first step.','description':'A practical demonstration.', 'tags':['demo'],'hashtags':['#Shorts']},
                 'title_options':['Try this first step','A practical first step','Start here'], 'suggestions':['Start on the demonstration.'],
                 'cover_text':'The first step','platform_captions':{'youtube':'A first step'},'experiment':'Compare two openings.',
                 'evidence':{'sources':[{'url':'https://invented.example'}]},'start':999}
        context={'video_review':{'status':'complete','ranges':[{'start':0,'end':60}],'events':[],'warnings':[]},
                 'web_research':{'status':'available','sources':[{'id':'source-1','url':'https://example.com','title':'Source'}]}}
        with patch('service.llm.complete',return_value=package):
            editorial.improve([clip],'Demo',context)
        self.assertEqual(clip['start'],10)
        self.assertEqual(clip['metadata']['title'],'Try this first step')
        self.assertEqual(clip['analysis']['evidence']['sources'],context['web_research']['sources'])
        self.assertEqual(len(clip['analysis']['title_options']),3)

    def test_incomplete_metadata_retains_draft_with_explicit_warning(self):
        clip=self.clip();original=dict(clip['metadata'])
        with patch('service.llm.complete',return_value={'metadata':{'title':'Incomplete'}}):
            editorial.improve([clip],'Demo')
        self.assertEqual(clip['metadata'],original)
        self.assertIn('retained',str(clip['analysis']['review_notes']))


class ResearchEvidenceTests(unittest.TestCase):
    def test_international_sources_have_server_ids_and_failed_market_is_visible(self):
        def feed(kind,query,market,language):
            if language=='hi':
                raise requests.RequestException()
            return [{'title':f'Demonstration {market} source','url':f'https://example.com/{market}/{kind}','source':'Example','date':None}]
        with patch('service.research.fetch_feed',side_effect=feed):
            result=research.clip_evidence('Demonstration')
        self.assertEqual(result['status'],'partial')
        self.assertGreater(len(result['sources']),3)
        self.assertEqual(len({s['id'] for s in result['sources']}),len(result['sources']))
        self.assertIn('IN/hi',str(result['warnings']))

    def test_empty_research_cannot_be_reported_as_a_trend(self):
        with patch('service.research.fetch_feed',return_value=[]):
            result=research.clip_evidence('Demonstration')
        self.assertEqual(result['status'],'unavailable')
        self.assertFalse(result['sources'])

    def test_unrelated_feed_fallback_is_not_evidence_for_the_video_topic(self):
        self.assertFalse(research.clip_source_relevant({'title':'National Scholarship Registration Portal'},'how to learn a new skill with repeated practice'))
        self.assertTrue(research.clip_source_relevant({'title':'12 skills you can learn at home'},'how to learn a new skill with repeated practice'))


class AnalyticsTests(unittest.TestCase):
    def test_missing_optional_permission_skips_request(self):
        with patch('service.analytics.requests.get') as get:
            result=analytics.snapshot('private-token')
        self.assertEqual(result['status'],'unavailable')
        get.assert_not_called()

    def test_actual_metrics_and_retention_are_validated(self):
        class Response:
            def __init__(self,data):self.data=data
            def raise_for_status(self):pass
            def json(self):return self.data
        names=['video','views','estimatedMinutesWatched','averageViewDuration','averageViewPercentage','likes','comments','shares']
        report={'columnHeaders':[{'name':name} for name in names],
                'rows':[['abcdefghijk',100,50,30,90,5,2,3],['lmnopqrstuv',999,1,1,1,1,1,1]]}
        curve={'columnHeaders':[{'name':'elapsedVideoTimeRatio'},{'name':'audienceWatchRatio'}],
               'rows':[[0,1],[.5,.8],[2,1],[.2,float('nan')]]}
        with patch('service.analytics.requests.get',side_effect=[Response(report),Response(curve)]) as get:
            result=analytics.snapshot('private-token',True,['abcdefghijk'])
        self.assertEqual(result['status'],'available')
        self.assertEqual(len(result['videos']),1)
        self.assertEqual(result['retention'][0]['points'],[[0,1],[.5,.8]])
        self.assertEqual(get.call_args.kwargs['params']['filters'],'video==abcdefghijk')
        self.assertNotIn('private-token',str(result))


class StudioReviewTests(unittest.TestCase):
    def test_only_current_user_and_creator_results_enter_review(self):
        from studio import editorial as bridge, posting
        posts=[{'user':'owner','creator':'creator-a','status':'posted','title':'Own result','views':10},
               {'user':'another','creator':'creator-a','status':'posted','title':'Private other user','views':999},
               {'user':'owner','creator':'creator-b','status':'posted','title':'Other creator','views':100}]
        with patch.object(posting,'_posts',posts),patch.object(posting.ctx,'uid',return_value='owner'),\
             patch.object(bridge.accounts,'list_accounts',return_value=[]),\
             patch('service.editorial.prepare',side_effect=lambda source,duration,title,context,*args,**kwargs:context):
            context=bridge.prepare(None,60,'Source','creator-a',lambda message:None)
        recent=context['performance']['recent_posts']
        self.assertEqual([p['title'] for p in recent],['Own result'])

    def test_studio_maps_evidence_selection_into_renderable_clips(self):
        from studio import editorial as bridge
        metadata={'title':'Grounded title','description':'A source description.','caption':'Caption','tags':['demo'],'hashtags':['#Shorts']}
        moment={'start':0,'end':20,'metadata':metadata,'moment_score':{'total':80},
                'analysis':{'reason':'A visual payoff.','hook':'Watch the demonstration','cover_text':'Try this first','evidence':{'video':{'status':'complete'}}}}
        options={'min_len':15,'max_len':30,'style':'clean','layout':'blur','captions':True}
        with patch('service.llm.research_clips',return_value=[moment]):
            clips=bridge.select([],[],1,'Source','Creator',{'video_review':{}},options)
        self.assertEqual(clips[0]['status'],'queued')
        self.assertEqual(clips[0]['style'],'clean')
        self.assertEqual(clips[0]['analysis'],moment['analysis'])
        self.assertEqual(clips[0]['title'],'Grounded title')
        self.assertEqual(clips[0]['hook'],'Try this first')

    def test_zero_remaining_quota_does_not_select_extra_clips(self):
        from studio import editorial as bridge
        with patch('service.llm.research_clips') as discover:
            self.assertEqual(bridge.select([],[],0,'Source','Creator',{},{}),[])
        discover.assert_not_called()


if __name__=='__main__':
    unittest.main()
