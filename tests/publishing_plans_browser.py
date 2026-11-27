"""Full recommendation-to-set flow with saved automatic-upload controls."""
import json
import os
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch
from wsgiref.simple_server import make_server,WSGIRequestHandler
from playwright.sync_api import sync_playwright,expect
from service.api import API
from service.recommendations import analyze


class Quiet(WSGIRequestHandler):
    def log_message(self,*args): pass


with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'YOUTUBE_CLIENT_ID':'test.apps.googleusercontent.com','PER_IP_DAILY_LIMIT':'10'}):
    app=API(tmp);app.store.beat('browser-test')
    with patch('service.youtube.channel',return_value={'id':'UCtest','title':'Test Creator'}):
        connection=app.youtube_connections.create('mock-access-token',3600)
    server=make_server('127.0.0.1',0,app,handler_class=Quiet);origin=f'http://127.0.0.1:{server.server_port}'
    threading.Thread(target=server.serve_forever,daemon=True).start()
    try:
        with patch.dict(os.environ,{'ALLOWED_ORIGINS':origin}),patch.object(app.automatic,'resume'),sync_playwright() as p:
            browser=p.chromium.launch(headless=True)
            page=browser.new_page(viewport={'width':1440,'height':1050},timezone_id='Asia/Kolkata')
            errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
            page.add_init_script('localStorage.setItem("shortlist-youtube-connection",'+json.dumps(connection['connection_id'])+');')
            page.route('https://accounts.google.com/gsi/client',lambda route:route.fulfill(body='window.google={accounts:{oauth2:{initTokenClient(){return {};}}}};'))
            page.goto(origin)
            expect(page.locator('#automatic-upload')).not_to_be_checked()
            page.locator('#url').fill('https://www.youtube.com/watch?v=abcdefghijk')
            page.locator('#recommend').click()
            expect(page.locator('#job-panel')).to_contain_text('queue')
            job=app.store.claim('test')
            assert json.loads(job['options'])['mode']=='recommend'
            text='Why should you start with one useful practical step today? Here are three clear steps that solve this common beginner problem.'
            segments=[{'start':0,'end':20,'text':text},{'start':580,'end':600,'text':text}]
            result={'kind':'recommendations','source':{'title':'Full source test','url':'https://www.youtube.com/watch?v=abcdefghijk'},'clips':[],
                    'selection_settings':{'min_seconds':20,'max_seconds':60},**analyze(segments,'Full source test',20,60)}
            app.store.finish(job['id'],'test',result)
            expect(page.locator('#results')).to_contain_text('2 moments worth testing.',timeout=10000)
            expect(page.locator('.recommended-moment')).to_have_count(2)
            expect(page.locator('#results')).to_contain_text('10:00')
            page.locator('#automatic-upload').check()
            page.locator('#automatic-privacy').select_option('scheduled')
            date=page.evaluate('''() => {const d=new Date(Date.now()+86400000);d.setSeconds(0,0);return new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,16);}''')
            page.locator('#automatic-first-date').fill(date)
            page.locator('#automatic-audience').select_option('no');page.locator('#automatic-rights').check()
            page.locator('#create-recommended').click()
            expect(page.locator('#app-dialog-title')).to_have_text('Enable automatic uploads for this set?')
            expect(page.locator('#app-dialog-description')).to_contain_text('Test Creator')
            page.locator('#app-dialog-confirm').click()
            expect(page.locator('#automatic-project')).to_contain_text('Automatic uploads for this set',timeout=10000)
            page.locator('.automatic-project-toggle').uncheck()
            expect(page.locator('#automatic-project')).to_contain_text('Automatic uploads are off')
            queued=app.store.claim('test');options=json.loads(queued['options'])
            assert len(options['recommended_moments'])==2
            assert app.automatic.status(queued['id'])['enabled'] is False
            page.reload()
            expect(page.locator('.automatic-project-toggle')).not_to_be_checked()
            manual,manual_token=app.store.submit({'url':'https://www.youtube.com/watch?v=abcdefghijk','count':1},'manual-existing')
            app.store.claim('manual-test')
            app.store.finish(manual,'manual-test',{'source':{'title':'Existing manual project','url':'https://www.youtube.com/watch?v=abcdefghijk'},'clips':[result['recommendations'][0]]})
            folder=Path(tmp)/manual/'short-1';folder.mkdir(parents=True);(folder/'short.mp4').write_bytes(b'synthetic')
            page.evaluate('p=>localStorage.setItem("shortlist-projects",JSON.stringify([p,...JSON.parse(localStorage.getItem("shortlist-projects")||"[]")]))',{'id':manual,'token':manual_token})
            page.goto(origin+'/?project='+manual)
            expect(page.locator('.youtube-publish')).to_have_count(1)
            expect(page.locator('.youtube-schedule-toggle')).to_be_visible()
            page.locator('.youtube-schedule-toggle').check()
            expect(page.locator('.youtube-publish-at')).to_be_visible()
            page.locator('#automatic-project .automatic-configure').click()
            page.locator('.existing-privacy').select_option('scheduled')
            page.locator('.existing-date').fill(date)
            page.locator('.existing-audience').select_option('no');page.locator('.existing-rights').check()
            page.locator('.automatic-existing-form button').click()
            expect(page.locator('#app-dialog-title')).to_have_text('Enable uploads for this created set?')
            page.locator('#app-dialog-confirm').click()
            expect(page.locator('.automatic-project-toggle')).to_be_checked()
            assert app.automatic.status(manual)['enabled']
            page.reload()
            expect(page.locator('.automatic-project-toggle')).to_be_checked()
            expect(page.locator('.youtube-publish')).to_have_count(1)
            page.locator('.history-button').first.click()
            expect(page.locator('.youtube-schedule-toggle')).to_be_visible()
            expect(page.locator('.youtube-publish')).to_have_count(1)
            page.set_viewport_size({'width':390,'height':844})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            page.screenshot(path='artifacts/publishing-plan-mobile.png',full_page=True)
            page.locator('.youtube-publish').screenshot(path='artifacts/existing-short-schedule.png')
            assert not errors,errors
            browser.close()
    finally:
        server.shutdown();server.server_close()
print('Publishing plan browser passed: full-source recommendations, selected moments, scheduled set consent, persisted off switch and mobile layout.')
