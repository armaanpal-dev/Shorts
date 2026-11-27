"""Account views, database-backed cross-browser history and private access."""
import json
import os
import tempfile
import threading
import time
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
    app=API(tmp)
    options={'url':'https://www.youtube.com/watch?v=abcdefghijk','count':2}
    job, token=app.store.submit(options,'account-browser')
    app.accounts.link(job,token,'UCcreator')
    app.store.claim('test')
    metadata=engine.draft_metadata('Why does a small first step help? Start with one useful task today.','A useful example')
    clips=[{'start':0,'end':20,'metadata':{**metadata,'title':f'Your useful Short {i+1}'},'text':'Test transcript','score':engine.score('Test transcript',metadata,20)} for i in range(2)]
    app.store.finish(job,'test',{'source':{'title':'The original source','url':options['url']},'clips':clips})
    for i in range(2):
        folder=Path(tmp)/job/f'short-{i+1}'
        folder.mkdir(parents=True)
        (folder/'short.mp4').write_bytes(b'test-video')
    with app.store.connect() as db:
        db.execute('''INSERT INTO youtube_uploads(job,clip,channel,status,message,video_id,updated,metadata,privacy,actual_privacy,made_for_kids,created)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',(job,1,'UCcreator','complete','Uploaded as private.','abcdefghijk',time.time(),json.dumps(clips[1]['metadata']),'private','private',0,time.time()))
        db.execute('UPDATE youtube_uploads SET publish_at=?,actual_publish_at=? WHERE job=?',('2030-01-01T12:00:00Z','2030-01-01T12:00:00Z',job))
    server=make_server('127.0.0.1',0,app,handler_class=Quiet)
    origin=f'http://127.0.0.1:{server.server_port}'
    threading.Thread(target=server.serve_forever,daemon=True).start()
    profile={'id':'UCcreator','snippet':{'title':'Test Creator','customUrl':'@testcreator','description':'Practical ideas, one Short at a time.','publishedAt':'2020-01-01T00:00:00Z'},'statistics':{'subscriberCount':'1250','videoCount':'24','viewCount':'92000'}}
    try:
        with patch.dict(os.environ, {'ALLOWED_ORIGINS':origin}), patch('service.youtube.requests.get') as get, patch('service.youtube.requests.post',return_value=response()), sync_playwright() as p:
            get.side_effect=lambda url,**kwargs: response({'aud':youtube.client_id(),'scope':' '.join(youtube.SCOPES)}) if url.endswith('/tokeninfo') else response({'items':[profile]})
            browser=p.chromium.launch(headless=True)
            for attempt in range(2):
                context=browser.new_context(viewport={'width':1440,'height':1050})
                page=context.new_page()
                errors=[]
                failed_requests=[]
                page.on('pageerror',lambda error:errors.append(str(error)))
                page.on('requestfailed',lambda request:failed_requests.append(request.url) if request.url.startswith(origin) else None)
                page.route('https://accounts.google.com/gsi/client',lambda route:route.fulfill(content_type='application/javascript',body='''window.google={accounts:{oauth2:{initTokenClient(options){return {requestAccessToken(){options.callback({access_token:'mock-account-token',expires_in:3600});}};},hasGrantedAllScopes(){return true;}}}};'''))
                page.goto(origin+'/account')
                expect(page.locator('#account-content')).to_be_hidden()
                page.locator('#youtube-connect').click()
                expect(page.locator('#account-content')).to_be_visible()
                expect(page.locator('#account-profile')).to_contain_text('Test Creator')
                expect(page.locator('#account-profile')).to_contain_text('1,250')
                expect(page.locator('.account-short-card')).to_have_count(2)
                expect(page.locator('#account-stats')).to_contain_text('Uploaded to YouTube')
                assert page.evaluate('localStorage.getItem("shortlist-projects")') is None
                page.locator('#tab-uploads').click()
                expect(page.locator('.account-upload-card')).to_have_count(1)
                expect(page.locator('.account-upload-card')).to_contain_text('Your useful Short 2')
                expect(page.locator('.account-upload-card')).to_contain_text('private')
                expect(page.locator('.account-schedule')).to_contain_text('Publication time confirmed by YouTube')
                expect(page.locator('.account-upload-card a').first).to_have_attribute('href','https://studio.youtube.com/video/abcdefghijk/edit')
                page.locator('#account-search').fill('no such title')
                expect(page.locator('.account-empty')).to_contain_text('No matches')
                page.locator('#account-search').fill('')
                page.locator('#tab-shorts').click()
                Path('artifacts').mkdir(exist_ok=True)
                if attempt==0:
                    page.screenshot(path='artifacts/account-desktop.png',full_page=True)
                    page.set_viewport_size({'width':390,'height':844})
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                    page.screenshot(path='artifacts/account-mobile.png',full_page=True)
                page.reload()
                expect(page.locator('.account-short-card')).to_have_count(2)
                assert 'mock-account-token' not in page.evaluate('JSON.stringify(localStorage)')
                page.locator('#tab-projects').click()
                expect(page.locator('.account-project-card')).to_have_count(1)
                page.locator('#account-library [data-project]').click()
                expect(page.locator('.clip-card')).to_have_count(2)
                expect(page.locator('input[name="title"]').first).to_have_value('Your useful Short 1')
                page.goto(origin+'/account')
                try:
                    expect(page.locator('.account-short-card')).to_have_count(2)
                except AssertionError:
                    print('Account reload diagnostic:',page.locator('#account-status').inner_text(),errors,failed_requests)
                    raise
                page.locator('#youtube-disconnect').click()
                expect(page.locator('#account-content')).to_be_hidden()
                assert not errors,errors
                context.close()
            browser.close()
            print('Account browser passed: two fresh browsers retrieve the same database history, Shorts/uploads/project tabs, search, reload, private project access, mobile layout and disconnect.')
    finally:
        server.shutdown()
        server.server_close()
