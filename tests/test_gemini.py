import json
import os
import unittest
from unittest.mock import patch

import httpx

import engine
from service import llm
from service.studio_runtime import configure
configure()
from studio import gemini, ai


class GeminiTests(unittest.TestCase):
    def setUp(self):
        gemini.reset()
        saved=patch('service.llm.studio_settings',return_value=None)
        saved.start();self.addCleanup(saved.stop)
        self.addCleanup(gemini.reset)

    def response(self, content, finish='STOP'):
        def run(url, **kwargs):
            self.assertEqual(kwargs['headers']['x-goog-api-key'],'test-key')
            self.assertIn('generativelanguage.googleapis.com',url)
            self.assertNotIn('test-key',url)
            self.assertNotIn('temperature',kwargs['json']['generationConfig'])
            return httpx.Response(200,json={
                'candidates': [{'finishReason': finish, 'content': {'parts': [{'text': content}]}}]
            })
        return run

    def test_gemini_request_and_json_response(self):
        with patch.dict(os.environ, {'RESEARCH_PROVIDER': 'Gemini', 'GEMINI_API_KEY': 'test-key', 'RESEARCH_MODEL': 'gemini-3.8-flash'}), patch.object(gemini.httpx,'post',side_effect=self.response('{"ok":true}')):
            self.assertTrue(llm.available())
            self.assertEqual(llm.complete('Return JSON.', {}), {'ok': True})

    def test_truncated_or_invalid_output_is_rejected(self):
        for content, finish in [('{"ok":true}', 'MAX_TOKENS'), ('not json', 'STOP'), ('[]', 'STOP')]:
            gemini.reset()
            with self.subTest(content=content, finish=finish), patch.object(gemini.httpx,'post',side_effect=self.response(content, finish)), self.assertRaises(llm.AIError):
                llm.complete('Return JSON.', {}, provider='Gemini', model='gemini-3.8-flash', key='test-key')

    def test_transient_timeout_recovers_after_one_bounded_retry(self):
        success=httpx.Response(200,json={'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':'{"ok":true}'}]}}]})
        with patch.object(gemini.httpx,'post',side_effect=[httpx.ReadTimeout('secret-provider-body'),success]) as post, patch.object(gemini.time,'sleep') as sleep:
            self.assertEqual(gemini.generate('test-key','gemini-3.8-flash','hello')[0],{'ok':True})
            self.assertEqual(post.call_count,2)
            self.assertEqual(sleep.call_count,1)
            self.assertLessEqual(post.call_args.kwargs['timeout'].read,20)

    def test_rate_limit_retries_then_pauses_without_leaking_provider_body(self):
        with patch.object(gemini.httpx,'post',return_value=httpx.Response(429,text='test-key secret transcript',headers={'Retry-After':'2'})) as post, patch.object(gemini.time,'sleep') as sleep, self.assertLogs('shortlist.gemini') as logs:
            with self.assertRaises(gemini.GeminiError) as error:
                gemini.generate('test-key','gemini-3.8-flash','private transcript')
            self.assertEqual(error.exception.kind,'rate_limit')
            self.assertEqual(post.call_count,2)
            self.assertEqual(sleep.call_args.args[0],2)
            with self.assertRaises(gemini.GeminiError) as paused:
                gemini.generate('test-key','gemini-3.8-flash','another prompt')
            self.assertEqual(paused.exception.kind,'cooldown')
            self.assertEqual(post.call_count,2)
            self.assertNotIn('test-key',str(error.exception)+str(logs.output))
            self.assertNotIn('transcript',str(error.exception)+str(logs.output))

    def test_auth_and_bad_parameters_are_not_retried(self):
        for status,kind in [(400,'request'),(403,'authentication'),(404,'model')]:
            gemini.reset()
            with self.subTest(status=status), patch.object(gemini.httpx,'post',return_value=httpx.Response(status)) as post, patch.object(gemini.time,'sleep') as sleep:
                with self.assertRaises(gemini.GeminiError) as error:
                    gemini.generate('test-key','gemini-3.8-flash','hello')
                self.assertEqual(error.exception.kind,kind)
                post.assert_called_once();sleep.assert_not_called()

    def test_other_model_and_changed_key_are_not_blocked_by_failed_model(self):
        with patch.object(gemini.httpx,'post',return_value=httpx.Response(403)):
            with self.assertRaises(gemini.GeminiError):
                gemini.generate('test-key','gemini-3.8-flash','hello')
        with patch.object(gemini.httpx,'post',side_effect=self.response('{"ok":true}')) as post:
            gemini.generate('test-key','gemini-3.5-flash-lite','hello')
            post.assert_called_once()
        with patch.object(gemini.httpx,'post',return_value=httpx.Response(403)) as post:
            with self.assertRaises(gemini.GeminiError):
                gemini.generate('changed-key','gemini-3.8-flash','hello')
            post.assert_called_once()

    def test_explicit_reset_allows_recovery(self):
        with patch.object(gemini.httpx,'post',return_value=httpx.Response(403)):
            with self.assertRaises(gemini.GeminiError):
                gemini.generate('test-key','gemini-3.8-flash','hello')
        gemini.reset()
        with patch.object(gemini.httpx,'post',side_effect=self.response('{"ok":true}')):
            self.assertEqual(gemini.generate('test-key','gemini-3.8-flash','hello')[0],{'ok':True})

    def test_studio_and_research_share_failure_backoff(self):
        with patch.object(ai,'key',return_value='test-key'), patch.object(ai,'base_url',return_value=gemini.BASE_URL), patch.object(gemini.httpx,'post',return_value=httpx.Response(403)) as post:
            with self.assertRaises(gemini.GeminiError):
                ai._gemini('gemini-3.8-flash','hello',{'type':'OBJECT'})
            with self.assertRaises(llm.AIError) as error:
                llm.complete('Return JSON',{},provider='Gemini',model='gemini-3.8-flash',key='test-key')
            self.assertIn('temporarily paused',str(error.exception))
            post.assert_called_once()

    def test_thoughts_are_excluded_and_usage_is_preserved(self):
        data={'candidates':[{'finishReason':'STOP','content':{'parts':[{'thought':True,'text':'not JSON'},{'text':'["ok"]'}]}}],
              'usageMetadata':{'promptTokenCount':10,'totalTokenCount':30}}
        with patch.object(gemini.httpx,'post',return_value=httpx.Response(200,json=data)):
            self.assertEqual(gemini.generate('test-key','gemini-3.8-flash','hello',schema={'type':'ARRAY'}),(['ok'],10,20))

    def test_model_specific_options_use_supported_thinking_controls(self):
        self.assertEqual(gemini.generation_config('gemini-3.8-flash')['thinkingConfig'],{'thinkingLevel':'low'})
        self.assertNotIn('temperature',gemini.generation_config('gemini-3.8-flash'))
        self.assertEqual(gemini.generation_config('gemini-2.5-flash')['thinkingConfig'],{'thinkingBudget':0})

    def test_metadata_uses_gemini_and_validates_fields(self):
        metadata = dict(title='Title', caption='Caption', description='Description', tags=['tag'], hashtags=['#Shorts'])
        with patch('service.llm.complete', return_value=metadata) as complete:
            result = engine.improve_metadata({'text': 'Transcript'}, 'Source', 'Gemini', 'test-key', 'gemini-3.8-flash')
            self.assertEqual(complete.call_args.kwargs['provider'], 'Gemini')
            self.assertEqual(result['metadata_method'], 'Gemini AI draft — verify against the clip')
