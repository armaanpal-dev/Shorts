import io
import json
import os
import tempfile
import time
from datetime import datetime, timezone
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from service.api import API
from service import youtube


def response(data=None, status=200, headers=None):
    result = Mock(ok=200 <= status < 300, status_code=status, headers=headers or {})
    result.json.return_value = data or {}
    return result


class YouTubeTests(unittest.TestCase):
    def future(self):
        return datetime.fromtimestamp(time.time()+86400,timezone.utc).isoformat(timespec='seconds').replace('+00:00','Z')

    @patch('service.youtube.channel',return_value={'id':'UCtest','title':'Test'})
    @patch('service.youtube.threading.Thread')
    def test_schedule_uses_private_upload_and_persists_utc(self, thread, channel):
        scheduled=self.future()
        result=self.request(self.route,'POST',{**self.raw,'publish_at':scheduled},self.token)
        try:
            self.assertEqual(result['code'],202)
            body=thread.call_args.kwargs['args'][-1]
            self.assertEqual(body['status']['publishAt'],scheduled)
            self.assertEqual(body['status']['privacyStatus'],'private')
            self.assertEqual(self.app.youtube.status(self.job,0)['uploads'][0]['publish_at'],scheduled)
        finally: youtube.SLOTS.release()

    @patch('service.youtube.channel')
    @patch('service.youtube.threading.Thread')
    def test_bad_or_past_schedules_never_upload(self, thread, channel):
        for value in ('','2020-01-01T12:00:00Z','2030-01-01T12:00',123,'invalid'):
            self.assertEqual(self.request(self.route,'POST',{**self.raw,'publish_at':value},self.token)['code'],400)
        self.assertEqual(self.request(self.route,'POST',{**self.raw,'publish_at':self.future(),'privacy':'public'},self.token)['code'],400)
        channel.assert_not_called();thread.assert_not_called()

    @patch('service.youtube.requests.put')
    @patch('service.youtube.requests.post')
    def test_only_confirmed_youtube_schedules_are_recorded_as_confirmed(self,post,put):
        self.seed();scheduled=self.future()
        post.return_value=response(headers={'Location':'https://www.googleapis.com/upload/youtube/v3/videos?upload_id=test'})
        body={'snippet':{'title':'Test'},'status':{'privacyStatus':'private','publishAt':scheduled}}
        for confirmed in (None,scheduled):
            put.return_value=response({'id':'abcdefghijk','status':{'privacyStatus':'private',**({'publishAt':confirmed} if confirmed else {})}})
            youtube.SLOTS.acquire()
            self.app.youtube.run(self.job,0,'UCtest',self.raw['access_token'],self.file,body)
            result=self.app.youtube.status(self.job,0)['uploads'][0]
            self.assertEqual(result['actual_publish_at'],confirmed)
            if not confirmed: self.assertIn('not confirmed',result['message'])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = patch.dict(os.environ, {'YOUTUBE_CLIENT_ID': 'test.apps.googleusercontent.com'})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.app = API(self.tmp.name)
        self.job, self.token = self.app.store.submit({}, 'youtube-tests')
        self.app.store.claim('test')
        self.meta = {'title':'Test Short', 'caption':'Test caption', 'description':'A test video', 'tags':['test'], 'hashtags':['#Shorts']}
        self.app.store.finish(self.job, 'test', {'clips':[{'metadata':self.meta}]})
        self.file = Path(self.tmp.name) / self.job / 'short-1' / 'short.mp4'
        self.file.parent.mkdir(parents=True)
        self.file.write_bytes(b'mp4-test-bytes')
        self.route = f'/api/jobs/{self.job}/clips/0/youtube'
        self.raw = {'access_token':'google-access-token', 'channel_id':'UCtest', 'privacy':'private',
                    'made_for_kids':False, 'confirmed':True, 'metadata':self.meta}

    def request(self, path, method='GET', body=None, token=None):
        data = json.dumps(body).encode() if body is not None else b''
        env = {'REQUEST_METHOD':method, 'PATH_INFO':path, 'CONTENT_TYPE':'application/json',
               'CONTENT_LENGTH':str(len(data)), 'wsgi.input':io.BytesIO(data)}
        if token:
            env['HTTP_AUTHORIZATION'] = 'Bearer ' + token
        result = {}
        def start(code, headers):
            result['code'] = int(code[:3])
        result['body'] = json.loads(b''.join(self.app(env, start)))
        return result

    @patch('service.youtube.requests.get')
    def test_channel_checks_app_audience_and_scopes(self, get):
        get.side_effect = [response({'aud':youtube.client_id(), 'scope':' '.join(youtube.SCOPES)}),
                           response({'items':[{'id':'UCtest', 'snippet':{'title':'My Channel'}}]})]
        self.assertEqual(youtube.channel('google-access-token'),
                     {'id':'UCtest', 'title':'My Channel', 'analytics_enabled':False, 'handle':'', 'thumbnail':'',
                          'description':'', 'created_at':None, 'statistics':{'subscribers':None,'videos':None,'views':None}})
        self.assertEqual(get.call_args.kwargs['headers']['Authorization'], 'Bearer google-access-token')
        get.side_effect = [response({'aud':'another-app', 'scope':' '.join(youtube.SCOPES)})]
        with self.assertRaises(youtube.YouTubeError):
            youtube.channel('google-access-token')
        get.side_effect = [response({'aud':youtube.client_id(), 'scope':youtube.SCOPES[0]})]
        with self.assertRaises(youtube.YouTubeError):
            youtube.channel('google-access-token')

    @patch('service.youtube.requests.get')
    def test_channel_returns_display_identity(self, get):
        get.side_effect = [response({'aud':youtube.client_id(), 'scope':' '.join(youtube.SCOPES)}),
                           response({'items':[{'id':'UCtest', 'snippet':{'title':'My Channel',
                               'customUrl':'@mychannel', 'thumbnails':{
                                   'medium':{'url':'https://yt3.ggpht.com/example.jpg'}}}}]})]
        connected = youtube.channel('google-access-token')
        self.assertEqual(connected['handle'], '@mychannel')
        self.assertEqual(connected['thumbnail'], 'https://yt3.ggpht.com/example.jpg')
        self.assertEqual(get.call_args.kwargs['params'], {'part':'snippet,statistics', 'mine':'true'})

    def test_uploads_require_project_bearer_token(self):
        for method in ('GET', 'POST'):
            self.assertEqual(self.request(self.route, method, self.raw, 'wrong')['code'], 404)
        self.assertEqual(self.request(self.route + '?token=' + self.token)['code'], 404)

    @patch('service.youtube.channel', return_value={'id':'UCtest', 'title':'My Channel', 'handle':'', 'thumbnail':''})
    def test_saved_connection_restores_without_returning_google_token(self, channel):
        saved = self.request('/api/youtube/connection', 'POST', {'access_token':'google-access-token', 'expires_in':3600})
        self.assertEqual(saved['code'], 200)
        key = saved['body']['connection_id']
        self.assertNotIn('google-access-token', json.dumps(saved))
        restored = self.request('/api/youtube/session', 'POST', {'connection_id':key})
        self.assertEqual(restored['body']['channel']['id'], 'UCtest')
        self.assertEqual(restored['body']['expires_at'], saved['body']['expires_at'])
        self.assertNotIn('access_token', restored['body'])
        self.assertEqual(channel.call_count, 1)
        self.assertEqual(self.request('/api/youtube/session', 'POST', {'connection_id':'wrong'})['code'], 410)
        self.assertEqual(API(self.tmp.name).youtube_connections.rows, {})
        self.app.youtube_connections.rows[key]['expires_at'] = 0
        self.assertEqual(self.request('/api/youtube/session', 'POST', {'connection_id':key})['code'], 410)
        self.assertNotIn(key, self.app.youtube_connections.rows)

    @patch('service.youtube.requests.post', return_value=response())
    @patch('service.youtube.channel', return_value={'id':'UCtest', 'title':'My Channel'})
    def test_disconnect_invalidates_connections_and_revokes_google(self, channel, post):
        connections = self.app.youtube_connections
        saved = connections.create('google-access-token', 3600)
        another = connections.create('google-access-token', 3600)
        result = connections.disconnect(saved['connection_id'])
        self.assertTrue(result['revoked'])
        post.assert_called_once_with('https://oauth2.googleapis.com/revoke', data={'token':'google-access-token'}, timeout=15)
        with self.assertRaises(youtube.YouTubeError):
            connections.get(another['connection_id'])

    @patch('service.youtube.channel', return_value={'id':'UCtest', 'title':'My Channel'})
    @patch('service.youtube.threading.Thread')
    def test_saved_connection_can_authorize_upload_without_browser_google_token(self, thread, channel):
        saved = self.app.youtube_connections.create('google-access-token', 3600)
        raw = {k:v for k,v in self.raw.items() if k != 'access_token'}
        raw['connection_id'] = saved['connection_id']
        result = self.request(self.route, 'POST', raw, self.token)
        try:
            self.assertEqual(result['code'], 202)
            self.assertEqual(thread.call_args.kwargs['args'][3], 'google-access-token')
        finally:
            youtube.SLOTS.release()

    @patch('service.youtube.channel', return_value={'id':'UCtest', 'title':'My Channel'})
    @patch('service.youtube.threading.Thread')
    def test_confirmation_audience_channel_and_metadata_are_required(self, thread, channel):
        for change in ({'confirmed':False}, {'made_for_kids':None}, {'privacy':'surprise'},
                       {'channel_id':'another-channel'}, {'metadata':{**self.meta, 'title':'<invalid>'}},
                       {'metadata':{**self.meta, 'description':'文'*2000}}):
            result = self.request(self.route, 'POST', {**self.raw, **change}, self.token)
            self.assertEqual(result['code'], 400, result)
        thread.assert_not_called()

    @patch('service.youtube.channel', return_value={'id':'UCtest', 'title':'My Channel'})
    def test_duplicate_request_does_not_start_second_upload(self, channel):
        # Thread mock leaves one slot reserved, so release explicitly after this test.
        with patch('service.youtube.threading.Thread') as thread:
            first = self.request(self.route, 'POST', self.raw, self.token)
            try:
                second = self.request(self.route, 'POST', self.raw, self.token)
                self.assertEqual(first['code'], 202)
                self.assertEqual(second['body']['uploads'][0]['status'], 'uploading')
                self.assertEqual(thread.call_count, 1)
                with self.app.store.connect() as db:
                    saved = dict(db.execute('SELECT * FROM youtube_uploads').fetchone())
                self.assertNotIn(self.raw['access_token'], json.dumps(saved))
            finally:
                youtube.SLOTS.release()

    def seed(self):
        with self.app.store.connect() as db:
            db.execute('INSERT INTO youtube_uploads(job,clip,channel,status,message,video_id,updated) VALUES(?,?,?,?,?,?,?)',
                       (self.job, 0, 'UCtest', 'uploading', 'Uploading', None, 1))

    def run_upload(self):
        youtube.SLOTS.acquire()
        self.app.youtube.run(self.job, 0, 'UCtest', self.raw['access_token'], self.file,
                            {'snippet':{'title':'Test Short'}, 'status':{'privacyStatus':'private'}})
        return self.app.youtube.status(self.job, 0)['uploads'][0]

    @patch('service.youtube.requests.put')
    @patch('service.youtube.requests.post')
    def test_video_bytes_sent_only_to_valid_google_session_and_result_persisted(self, post, put):
        self.seed()
        post.return_value = response(headers={'Location':'https://www.googleapis.com/upload/youtube/v3/videos?upload_id=test'})
        put.return_value = response({'id':'abcdefghijk'})
        result = self.run_upload()
        self.assertEqual(result['status'], 'complete')
        self.assertEqual(result['video_id'], 'abcdefghijk')
        self.assertEqual(put.call_args.kwargs['data'], b'mp4-test-bytes')
        self.assertEqual(post.call_args.kwargs['json']['status']['privacyStatus'], 'private')
        self.assertFalse(put.call_args.kwargs['allow_redirects'])

    @patch('service.youtube.requests.put')
    @patch('service.youtube.requests.post')
    def test_unsafe_session_rejected_without_leaking_token(self, post, put):
        self.seed()
        post.return_value = response(headers={'Location':'https://attacker.example/upload'})
        self.assertEqual(self.run_upload()['status'], 'failed')
        put.assert_not_called()

    @patch('service.youtube.requests.put', side_effect=requests.Timeout('private-upload-url'))
    @patch('service.youtube.requests.post')
    def test_lost_upload_confirmation_is_unknown_not_automatically_retried(self, post, put):
        self.seed()
        post.return_value = response(headers={'Location':'https://www.googleapis.com/upload/youtube/v3/videos?upload_id=test'})
        result = self.run_upload()
        self.assertEqual(result['status'], 'unknown')
        self.assertNotIn('private-upload-url', result['message'])
        self.assertEqual(put.call_count, 1)

    @patch('service.youtube.requests.put')
    @patch('service.youtube.requests.post')
    def test_multiple_chunks_require_contiguous_acknowledgements(self, post, put):
        self.seed()
        self.file.write_bytes(b'x' * (4 * 1024 * 1024 + 1))
        post.return_value = response(headers={'Location':'https://www.googleapis.com/upload/youtube/v3/videos?upload_id=test'})
        put.side_effect = [response(status=308, headers={'Range':'bytes=0-4194303'}), response({'id':'abcdefghijk'})]
        self.assertEqual(self.run_upload()['status'], 'complete')
        self.assertEqual(put.call_args.kwargs['headers']['Content-Range'], 'bytes 4194304-4194304/4194305')


if __name__ == '__main__':
    unittest.main()
