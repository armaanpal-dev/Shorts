"""Exercise research UI with synthetic evidence; no live inference or upload."""
import json
import os
import tempfile
import threading
from unittest.mock import patch
from wsgiref.simple_server import make_server, WSGIRequestHandler
from playwright.sync_api import sync_playwright, expect
from service.api import API
class Quiet(WSGIRequestHandler):
    def log_message(self,*args): pass


with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'YOUTUBE_CLIENT_ID':'test.apps.googleusercontent.com'}):
    app=API(tmp)
    app.store.beat('ai-browser')
    with patch('service.youtube.channel',return_value={'id':'UCtest','title':'Test Creator'}):
        connection=app.youtube_connections.create('mock-token',3600)
    server=make_server('127.0.0.1',0,app,handler_class=Quiet)
    origin=f'http://127.0.0.1:{server.server_port}'
    threading.Thread(target=server.serve_forever,daemon=True).start()
    strategy={'audience':'Beginners','positioning':'Clear practical steps','pillars':['A','B','C'],'formats':['Explain'],
              'weekly_plan':[f'Experiment {i+1}' for i in range(7)],'limitations':['Small sample']}
    video={'video_id':'abcdefghijk','title':'<img src=x onerror=alert(1)>','channel':'Test Creator','views':12000,
           'published':'2026-11-01','duration_seconds':370,'views_per_day':2000,'license':'youtube',
           'own_channel':True,'fit':'test','reason':'A complete explanation','short_angle':'A first step'}
    result={'channel':connection['channel'],'checked_at':1700000000,'strategy':strategy,'recommendations':[video],
            'method':'Public statistics and editorial hypotheses.','recent_uploads':[video]}
    try:
        with patch.dict(os.environ,{'ALLOWED_ORIGINS':origin,'YOUTUBE_CLIENT_ID':'test.apps.googleusercontent.com','GROQ_API_KEY':''}),sync_playwright() as p:
            browser=p.chromium.launch(headless=True)
            page=browser.new_page(viewport={'width':1440,'height':1000})
            errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
            page.route('https://accounts.google.com/gsi/client',lambda route:route.fulfill(body='window.google={accounts:{oauth2:{initTokenClient(){return {};}}}};'))
            page.add_init_script('localStorage.setItem("shortlist-youtube-connection",'+json.dumps(connection['connection_id'])+');')
            page.goto(origin)
            expect(page.locator('#ai-research')).to_be_disabled()
            expect(page.locator('#youtube-channel')).to_contain_text('Test Creator')
            page.locator('#channel-research-open').click()
            page.locator('#personal-research-start').click()
            expect(page.locator('#personal-research-error')).to_contain_text('not enabled')
            starts=[]
            def start(route):
                starts.append(route.request.post_data_json)
                route.fulfill(json={'task_id':'a'*32,'status':'processing'})
            page.route('**/api/ai/research',start)
            page.route('**/api/ai/research/status',lambda route:route.fulfill(json={'status':'complete','result':result}))
            page.locator('#personal-research-start').click()
            expect(page.locator('#channel-research-results')).to_contain_text('12,000')
            expect(page.locator('.channel-plan-grid ol li')).to_have_count(7)
            expect(page.locator('.video-title')).to_have_text(video['title']+' ↗')
            expect(page.locator('.video-title img')).to_have_count(0)
            page.locator('[data-action="start-video"]').click()
            expect(page.locator('.video-message')).to_contain_text('Confirm')
            page.locator('#personal-research-more').click()
            expect(page.locator('#personal-research-progress')).to_be_hidden()
            assert starts[-1]['refresh'] is True
            page.set_viewport_size({'width':390,'height':844})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            page.screenshot(path='artifacts/ai-research-mobile.png',full_page=True)
            assert not errors,errors
            browser.close()
    finally:
        server.shutdown()
print('AI research browser checks passed.')
