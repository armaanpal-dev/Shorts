"""Exercise progress stages and reload recovery without processing a real video."""
import json
import os
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch
from wsgiref.simple_server import make_server, WSGIRequestHandler

from playwright.sync_api import sync_playwright, expect
from service.api import API


class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


def main():
    with tempfile.TemporaryDirectory() as tmp:
        app = API(tmp)
        server = make_server('127.0.0.1', 0, app, handler_class=Quiet)
        origin = f'http://127.0.0.1:{server.server_port}'
        threading.Thread(target=server.serve_forever, daemon=True).start()
        project = {'id':'a' * 32, 'token':'progress-test'}
        job = {**project, 'status':'queued', 'message':'Waiting for a processing slot',
               'queue_ahead':1, 'created':time.time()-120}
        try:
            with patch.dict(os.environ, {'ALLOWED_ORIGINS':origin}), sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(viewport={'width':1440, 'height':1050})
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.route('**/api/youtube/config', lambda route: route.fulfill(json={'client_id':''}))
                page.route('**/api/jobs/' + project['id'], lambda route: route.fulfill(json=job))
                page.add_init_script('if (localStorage.getItem("shortlist-projects") === null) localStorage.setItem("shortlist-projects", ' + json.dumps(json.dumps([project])) + ')')
                page.goto(origin)
                expect(page.locator('#job-panel')).to_contain_text('1 project is ahead')
                expect(page.locator('#overall-progress')).to_have_attribute('value', '0')
                for message, stage in [('Downloading the source video…', 0),
                                       ('Extracting speech audio…', 1),
                                       ('Transcribed through 2.5 minutes…', 1),
                                       ('Selecting standalone spoken moments…', 2),
                                       ('Writing titles and captions for Short 1/3…', 3),
                                       ('Rendering Short 2/3 in vertical format…', 4)]:
                    job.update(status='processing', message=message)
                    page.evaluate('poll(active)')
                    expect(page.locator('#overall-progress')).to_have_attribute('value', str(stage*20))
                    expect(page.locator('.job-stage-list [aria-current="step"]')).to_have_count(1)
                    expect(page.locator('.job-live-message')).to_contain_text(message)
                expect(page.locator('.job-tip')).to_contain_text('Clips render one at a time')
                page.reload()
                expect(page.locator('#job-panel')).to_contain_text('Rendering Short 2/3')
                expect(page.locator('#overall-progress')).to_have_attribute('value', '80')
                Path('artifacts').mkdir(exist_ok=True)
                page.locator('#job-panel').screenshot(path='artifacts/progress-desktop.png')
                page.set_viewport_size({'width':390, 'height':844})
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                page.locator('#job-panel').screenshot(path='artifacts/progress-mobile.png')
                job.update(status='failed', message='Cancelled at your request: duplicate video submission.')
                page.evaluate('poll(active)')
                expect(page.locator('#job-panel')).to_contain_text('Request cancelled')
                expect(page.locator('#stop-processing')).to_have_count(0)
                job.update(status='complete', message='Your Shorts are ready',
                           result={'source':{'title':'Progress test'}, 'clips':[], 'warnings':[]})
                page.evaluate('poll(active)')
                expect(page.locator('#overall-progress')).to_have_attribute('value', '100')
                expect(page.locator('.job-stage-list .done')).to_have_count(5)
                expect(page.locator('#results')).to_be_visible()
                page.evaluate("health.storage_backend = 'supabase'")
                job.update(status='processing',message='Saving Short 1 to cloud storage: short.mp4…')
                page.evaluate('poll(active)')
                expect(page.locator('#overall-progress')).to_have_attribute('max','100')
                expect(page.locator('#overall-progress')).to_have_attribute('value','83')
                expect(page.locator('#job-panel')).to_contain_text('Saving your finished Shorts')
                job.update(status='processing',progress={'current':5,'percentages':[100,100,100,100,100,40],'estimated':[False]*6})
                page.evaluate('poll(active)')
                expect(page.get_by_role('progressbar',name='Save progress',exact=True)).to_have_attribute('value','40')
                expect(page.locator('.stage-meter')).to_have_count(6)
                expect(page.locator('.stage-meter').last).to_contain_text('40%')
                expect(page.locator('#overall-progress')).to_have_attribute('value','90')
                page.reload()
                expect(page.get_by_role('progressbar',name='Save progress',exact=True)).to_have_attribute('value','40')
                def stop(route):
                    job.update(status='cancelling',message='Stopping at the next safe checkpoint…')
                    route.fulfill(json=job)
                page.route('**/api/jobs/'+project['id']+'/cancel',stop)
                page.locator('#stop-processing').click()
                expect(page.locator('#job-panel')).to_contain_text('Stopping your project')
                expect(page.locator('#stop-processing')).to_be_disabled()
                job.update(status='cancelled',message='Stopped at your request.')
                page.evaluate('poll(active)')
                expect(page.locator('#job-panel')).to_contain_text('Processing stopped')
                expect(page.locator('#stop-processing')).to_have_count(0)
                expect(page.get_by_role('progressbar',name='Save progress',exact=True)).to_have_attribute('value','40')
                job.update(status='complete',message='Your Shorts are ready')
                job['result']['storage']='supabase'
                page.evaluate('poll(active)')
                expect(page.locator('#overall-progress')).to_have_attribute('value','100')
                searches = []
                def suggestions(route):
                    payload = route.request.post_data_json
                    searches.append(payload)
                    available = [video for video in sample_videos if video['video_id'] not in payload['exclude']]
                    route.fulfill(json={'videos':available[:1], 'method':'Test public search.'})
                sample_videos = [{'video_id':video_id, 'title':f'Test video {i}',
                                  'url':f'https://www.youtube.com/watch?v={video_id}', 'thumbnail':'',
                                  'channel':'Creator', 'views':5000, 'duration_seconds':180, 'published':'1 day ago'}
                                 for i, video_id in enumerate(['abcdefghijk','lmnopqrstuv'])]
                page.route('**/api/video-suggestions', suggestions)
                research = {'checked_at':'2026-11-07T10:00:00Z','method':'Test search.', 'alternatives':[],
                            'recommendation':{'niche':'gardening', 'channel_title':'Garden ideas', 'description':'Gardening tips',
                                              'recent_articles':1, 'web_results':1, 'sources':[]}}
                page.evaluate('data => renderResearch(data)', research)
                expect(page.locator('.video-choice')).to_contain_text('Test video 0')
                page.locator('[data-action="load-videos"]').first.click()
                expect(page.locator('.video-choice')).to_contain_text('Test video 1')
                assert 'abcdefghijk' in searches[1]['exclude']
                assert searches[1]['page'] == 1
                page.locator('[data-action="load-videos"]').first.click()
                expect(page.locator('.video-status')).to_contain_text('No more unseen videos')
                expect(page.locator('.video-choice')).to_contain_text('Test video 1')
                page.reload()
                page.evaluate('data => renderResearch(data)', research)
                expect(page.locator('.video-status')).to_contain_text('No unseen')
                assert {'abcdefghijk','lmnopqrstuv'}.issubset(searches[-1]['exclude'])
                page.locator('.history-remove').click()
                expect(page.locator('#app-dialog')).to_be_visible()
                expect(page.locator('#app-dialog-title')).to_have_text('Delete from Recent projects?')
                expect(page.locator('#app-dialog-cancel')).to_be_focused()
                page.locator('#app-dialog').screenshot(path='artifacts/delete-popup-mobile.png')
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                page.locator('#app-dialog-cancel').click()
                expect(page.locator('.history-row')).to_have_count(1)
                page.locator('.history-remove').click()
                page.locator('#app-dialog-confirm').click()
                expect(page.locator('#history-wrap')).to_be_hidden()
                expect(page.locator('#results')).to_be_hidden()
                assert json.loads(page.evaluate('localStorage.getItem("shortlist-projects")')) == []
                page.reload()
                expect(page.locator('#history-wrap')).to_be_hidden()
                expect(page.locator('#job-panel')).to_be_hidden()
                assert not errors, errors
                browser.close()
                print('Progress UI passed: queue, all stages, live details, reload recovery, mobile layout, cancellation and completion.')
        finally:
            server.shutdown()
            server.server_close()


if __name__ == '__main__':
    main()
