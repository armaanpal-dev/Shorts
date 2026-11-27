"""Browser publishing flow with mocked Google consent/API; never uploads a real video."""
import json
import os
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch
from wsgiref.simple_server import make_server, WSGIRequestHandler

from playwright.sync_api import sync_playwright, expect

import engine
from service.api import API
from service import youtube
from tests.test_youtube import response


class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'YOUTUBE_CLIENT_ID':'test.apps.googleusercontent.com'}):
    app = API(tmp)
    job, token = app.store.submit({}, 'browser-test')
    app.store.claim('browser-test')
    text = 'Here is a useful example for testing a short video.'
    metadata = engine.draft_metadata(text, 'A useful example')
    clip = {'start':0, 'end':15, 'text':text, 'metadata':metadata, 'score':engine.score(text, metadata, 15)}
    app.store.finish(job, 'browser-test', {'source':{'title':'Synthetic video'}, 'clips':[clip]})
    folder = Path(tmp) / job / 'short-1'
    folder.mkdir(parents=True)
    (folder / 'short.mp4').write_bytes(b'x' * (4 * 1024 * 1024 + 1))
    server = make_server('127.0.0.1', 0, app, handler_class=Quiet)
    origin = f'http://127.0.0.1:{server.server_port}'
    app.store.beat('browser-test')
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with patch.dict(os.environ, {'ALLOWED_ORIGINS':origin}), sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={'width':1440, 'height':1050},timezone_id='Asia/Kolkata')
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.add_init_script('localStorage.setItem("shortlist-projects", ' + json.dumps(json.dumps([{'id':job, 'token':token}])) + ');')
            page.route('https://accounts.google.com/gsi/client', lambda route: route.fulfill(content_type='application/javascript', body='''
                window.google = {accounts:{oauth2:{
                    initTokenClient(options) {return {requestAccessToken() {options.callback({access_token:'mock-google-token', expires_in:3600});}};},
                    hasGrantedAllScopes() {return true;}, revoke(token, callback) {callback();}
                }}};
            '''))
            with patch('service.youtube.requests.get') as get, patch('service.youtube.requests.post') as post, patch('service.youtube.requests.put') as put:
                get.side_effect = lambda url, **kwargs: response({'aud':youtube.client_id(), 'scope':' '.join(youtube.SCOPES)}) if url.endswith('/tokeninfo') else response({'items':[{'id':'UCtest', 'snippet':{'title':'Test Creator', 'customUrl':'@testcreator', 'thumbnails':{'medium':{'url':'https://yt3.ggpht.com/test-avatar.jpg'}}}}]})
                page.route('https://yt3.ggpht.com/test-avatar.jpg', lambda route: route.fulfill(content_type='image/svg+xml', body='<svg xmlns="http://www.w3.org/2000/svg" width="56" height="56"><rect width="56" height="56" fill="green"/></svg>'))
                post.return_value = response(headers={'Location':'https://www.googleapis.com/upload/youtube/v3/videos?upload_id=test'})
                finish_upload = threading.Event()
                def upload_chunk(url, **kwargs):
                    if kwargs['headers']['Content-Range'].startswith('bytes 0-'):
                        return response(status=308, headers={'Range':'bytes=0-4194303'})
                    finish_upload.wait(15)
                    return response({'id':'abcdefghijk','status':post.call_args.kwargs['json']['status']})
                put.side_effect = upload_chunk
                page.goto(origin)
                expect(page.locator('.youtube-publish')).to_be_visible()
                expect(page.locator('.youtube-upload')).to_be_disabled()
                expect(page.locator('.youtube-privacy')).to_have_value('private')
                expect(page.locator('#youtube-channel-details')).to_be_hidden()
                page.locator('#youtube-connect').click()
                expect(page.locator('#youtube-channel')).to_contain_text('Test Creator')
                expect(page.locator('#youtube-channel-details')).to_contain_text('@testcreator')
                expect(page.locator('#youtube-channel-details')).to_contain_text('Channel ID: UCtest')
                expect(page.locator('#youtube-channel-details a')).to_have_attribute('href', 'https://www.youtube.com/channel/UCtest')
                expect(page.locator('#youtube-channel-details img')).to_be_visible()
                page.set_viewport_size({'width':390, 'height':844})
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                page.screenshot(path='artifacts/youtube-channel-mobile.png', full_page=True)
                page.set_viewport_size({'width':1440, 'height':1050})
                page.reload()
                expect(page.locator('#youtube-channel-details')).to_contain_text('Test Creator')
                expect(page.locator('.youtube-upload')).to_be_enabled()
                assert 'mock-google-token' not in page.evaluate('JSON.stringify(localStorage)')
                assert page.evaluate('localStorage.getItem("shortlist-youtube-connection")')
                saved_key = page.evaluate('localStorage.getItem("shortlist-youtube-connection")')
                page.route('**/api/youtube/session', lambda route: route.fulfill(status=503, json={'error':'Temporary test outage'}))
                page.reload()
                expect(page.locator('#youtube-channel-details')).to_contain_text('Test Creator')
                expect(page.locator('.youtube-channel-status')).to_have_text('Restoring connection')
                expect(page.locator('.youtube-upload')).to_be_disabled()
                assert page.evaluate('localStorage.getItem("shortlist-youtube-connection")') == saved_key
                page.unroute('**/api/youtube/session')
                page.locator('#youtube-connect').click()
                expect(page.locator('.youtube-channel-status')).to_have_text('Connected channel')
                expect(page.locator('.youtube-upload')).to_be_enabled()
                page.locator('.youtube-upload').click()
                expect(page.locator('.youtube-upload-message')).to_contain_text('Choose an audience')
                post.assert_not_called()
                page.locator('.youtube-audience').select_option('no')
                page.locator('.youtube-rights').check()
                page.locator('.youtube-upload').click()
                expect(page.locator('#app-dialog')).to_be_visible()
                expect(page.locator('#app-dialog-description')).to_contain_text('Test Creator')
                expect(page.locator('#app-dialog-cancel')).to_be_focused()
                page.keyboard.press('Escape')
                expect(page.locator('#app-dialog')).not_to_be_visible()
                post.assert_not_called()
                page.locator('input[name="title"]').fill('Reviewed title for YouTube')
                page.locator('.youtube-privacy').select_option('scheduled')
                expect(page.locator('.youtube-publish .youtube-schedule')).to_be_visible()
                zone=page.evaluate('Intl.DateTimeFormat().resolvedOptions().timeZone')
                assert zone in ('Asia/Kolkata','Asia/Calcutta')
                expect(page.locator('.youtube-timezone')).to_contain_text(zone)
                page.locator('.youtube-upload').click()
                expect(page.locator('.youtube-upload-message')).to_contain_text('at least 10 minutes')
                post.assert_not_called()
                schedule=page.evaluate('''() => {const d=new Date(Date.now()+86400000);d.setSeconds(0,0);return {utc:d.toISOString(),local:new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,16)};}''')
                page.locator('.youtube-publish-at').fill(schedule['local'])
                page.locator('.youtube-upload').click()
                expect(page.locator('#app-dialog-title')).to_have_text('Schedule this Short?')
                expect(page.locator('#app-dialog-description')).to_contain_text(zone)
                page.locator('#app-dialog-confirm').click()
                expect(page.locator('.youtube-upload-progress')).to_be_visible()
                expect(page.locator('.youtube-upload-progress progress')).to_have_attribute('value', '99', timeout=10000)
                page.locator('.youtube-publish').screenshot(path='artifacts/youtube-upload-progress.png')
                finish_upload.set()
                expect(page.locator('.youtube-upload-message')).to_contain_text('Uploaded', timeout=15000)
                expect(page.locator('.youtube-upload-progress progress')).to_have_attribute('value', '100')
                expect(page.locator('.youtube-upload-message a').first).to_have_attribute('href', 'https://www.youtube.com/watch?v=abcdefghijk')
                expect(page.locator('.youtube-upload-message a').last).to_have_attribute('href', 'https://studio.youtube.com/video/abcdefghijk/edit')
                self_body = post.call_args.kwargs['json']
                assert self_body['snippet']['title'] == 'Reviewed title for YouTube'
                assert self_body['status'] == {'privacyStatus':'private', 'selfDeclaredMadeForKids':False,'publishAt':schedule['utc'].replace('.000Z','Z')}
                expect(page.locator('.youtube-upload-message')).to_contain_text('Publication time confirmed by YouTube')
                assert 'mock-google-token' not in page.evaluate('JSON.stringify(localStorage)')
                get.side_effect = lambda url, **kwargs: response({'aud':youtube.client_id(), 'scope':' '.join(youtube.SCOPES)}) if url.endswith('/tokeninfo') else response({'items':[{'id':'UCother', 'snippet':{'title':'Another Creator', 'customUrl':'@anothercreator'}}]})
                page.locator('#youtube-connect').click()
                expect(page.locator('#youtube-channel-details')).to_contain_text('Another Creator')
                expect(page.locator('#youtube-channel-details')).to_contain_text('@anothercreator')
                expect(page.locator('#youtube-channel-details')).not_to_contain_text('Test Creator')
                expect(page.locator('#youtube-channel-details a')).to_have_attribute('href', 'https://www.youtube.com/channel/UCother')
                expect(page.locator('.youtube-channel-avatar span')).to_have_text('A')
                page.locator('#youtube-disconnect').click()
                expect(page.locator('#youtube-channel-details')).to_be_hidden()
                expect(page.locator('#youtube-channel-details')).to_be_empty()
                expect(page.locator('.youtube-upload')).to_be_disabled()
                expect(page.locator('#youtube-account-message')).to_contain_text('Disconnected. Your saved')
                assert page.evaluate('localStorage.getItem("shortlist-youtube-connection")') is None
                page.reload()
                expect(page.locator('.youtube-upload-message')).to_contain_text('Uploaded')
                expect(page.locator('.youtube-upload-message')).to_contain_text('Publication time confirmed by YouTube')
                expect(page.locator('#youtube-channel-details')).to_be_hidden()
                assert post.call_count == 2  # One upload and one revocation; no duplicate upload on reload.
                page.set_viewport_size({'width':390, 'height':844})
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                Path('artifacts').mkdir(exist_ok=True)
                page.screenshot(path='artifacts/youtube-mobile.png', full_page=True)
                page.evaluate('google.accounts.oauth2.hasGrantedAllScopes = () => false')
                page.locator('#youtube-connect').click()
                expect(page.locator('#youtube-account-message')).to_contain_text('Both YouTube permissions are required')
                expect(page.locator('#youtube-account-message')).to_have_attribute('role', 'alert')
                expect(page.locator('#app-dialog')).to_be_visible()
                expect(page.locator('#app-dialog-title')).to_have_text('YouTube connection needs attention')
                expect(page.locator('#app-dialog-cancel')).to_be_hidden()
                page.locator('#app-dialog-confirm').click()
                expect(page.locator('#youtube-connect')).to_be_enabled()
                assert not errors, errors
            browser.close()
            print('YouTube browser flow passed: connection, audience/rights, cancellation, private upload, status recovery and mobile layout.')
    finally:
        server.shutdown()
        server.server_close()
