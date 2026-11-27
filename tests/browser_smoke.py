"""Browser integration with a synthetic source and mocked speech/download only.

Requires Playwright + Chromium. Uses real HTTP, queue, FFmpeg rendering, edits and downloads.
"""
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
from service.worker import process


class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


with tempfile.TemporaryDirectory() as tmp:
    app=API(Path(tmp)/'data')
    server=make_server('127.0.0.1',0,app,handler_class=Quiet)
    origin=f'http://127.0.0.1:{server.server_port}'
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    artifacts=Path('artifacts');artifacts.mkdir(exist_ok=True)
    with patch.dict(os.environ,{'ALLOWED_ORIGINS':origin,'SPEECH_PROVIDER':'Local','WRITING_PROVIDER':'Local draft','MIN_FREE_DISK_MB':'0'}):
        app.store.beat('browser-test')
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True)
            page=browser.new_page(viewport={'width':1440,'height':1050})
            errors=[];page.on('pageerror',lambda err:errors.append(str(err)))
            page.goto(origin)
            expect(page.locator('#service-status')).to_contain_text('Studio online')
            sample = {'checked_at':'2026-10-28T10:00:00+00:00',
                      'method':'Sampled public search feeds.',
                      'recommendation':{'niche':'gardening for beginners','channel_title':'gardening Made Simple',
                                        'description':'Beginner-friendly gardening guides.', 'recent_articles':1,
                                        'web_results':1,'sources':[{'title':'Garden guide','url':'https://example.com/guide','source':'Example','date':None}]},
                      'alternatives':[]}
            with patch('service.api.research', return_value=sample):
                page.locator('#research-interest').fill('gardening')
                page.locator('#research-submit').click()
                expect(page.locator('#research-results')).to_contain_text('gardening Made Simple')
                expect(page.locator('#research-results a')).to_have_attribute('href','https://example.com/guide')
            page.screenshot(path=str(artifacts/'web-desktop.png'),full_page=True)
            page.locator('#url').fill('https://youtu.be/abcdefghijk')
            page.locator('#min-seconds').select_option('45')
            page.locator('#max-seconds').select_option('30')
            page.locator('#submit').click()
            expect(page.locator('#error')).to_contain_text('Minimum length')
            page.locator('#min-seconds').select_option('10')
            page.locator('#count').select_option('1')
            page.locator('#submit').click()
            expect(page.locator('#job-panel')).to_contain_text('Waiting',timeout=10000)
            saved=json.loads(page.evaluate("localStorage.getItem('shortlist-projects')"))[0]
            job=app.store.claim('browser-test')
            source=Path(tmp)/'synthetic.mp4'
            engine.run_media(['-f','lavfi','-i','color=c=0x223f26:s=320x180:r=15:d=10',
                '-f','lavfi','-i','sine=frequency=440:duration=10','-c:v','libx264','-c:a','aac','-shortest',source])
            segments=[{'start':0,'end':5,'text':'Why should you test your next idea with a simple first step?'},
                      {'start':5,'end':10,'text':'Write down one task and set aside time to finish it today.'}]
            with patch('engine.download',return_value=(source,{'title':'Synthetic browser test','url':'https://youtu.be/abcdefghijk'})),patch('engine.transcribe',return_value=segments):
                result=process(app.store,job,'browser-test')
            app.store.finish(job['id'],'browser-test',result=result)
            expect(page.locator('.clip-card')).to_have_count(1,timeout=12000)
            page.locator('video').evaluate('(v) => { v.muted = true; return v.play(); }')
            page.wait_for_function('document.querySelector("video").readyState >= 2')
            assert page.locator('video').evaluate('v => v.videoWidth === 1080 && v.videoHeight === 1920')
            page.locator('video').evaluate('v => v.pause()')
            page.locator('input[name="title"]').fill('A practical first step for your next idea')
            page.get_by_role('button',name='Save edits & update score').click()
            expect(page.locator('.clip-message')).to_contain_text('Saved.')
            with page.expect_download() as download:
                page.get_by_role('link',name='Download MP4').click()
            item=download.value
            assert item.failure() is None
            assert Path(item.path()).stat().st_size > 1000
            with page.expect_download() as download:
                page.get_by_role('link',name='Publishing kit').click()
            assert download.value.failure() is None
            page.reload()
            expect(page.locator('.clip-card')).to_have_count(1,timeout=12000)
            expect(page.locator('input[name="title"]')).to_have_value('A practical first step for your next idea')
            page.screenshot(path=str(artifacts/'web-results.png'),full_page=True)
            page.set_viewport_size({'width':390,'height':844})
            page.screenshot(path=str(artifacts/'web-mobile.png'),full_page=True)
            assert not page.evaluate('document.documentElement.scrollWidth > innerWidth'), 'Mobile horizontal overflow'
            assert not errors, errors
            browser.close()
            print('PASS: form validation, queued submission, real render, results, metadata editing, MP4/ZIP downloads, reload recovery, mobile layout, and zero page errors')
    server.shutdown();server.server_close();thread.join(timeout=5)
