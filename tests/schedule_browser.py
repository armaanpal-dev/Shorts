"""Browser check of Make + Schedule (steps 4 and 5). Jobs and YouTube are patched; the schedule model is real.

Run: $env:PYTHONPATH='.'; .venv\\Scripts\\python.exe tests\\schedule_browser.py
"""
import json
import os
import sys
import tempfile
import threading
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch
from wsgiref.simple_server import make_server, WSGIRequestHandler

from playwright.sync_api import sync_playwright, expect
from service import youtube
from service.api import API

SHOTS = Path(__file__).resolve().parents[1] / '.superpowers' / 'sdd' / '2026-11-27-pick-make-schedule'
TASK = 'c' * 32
CONN = 'A' * 43
CHANNELS = {'UCaaa': {'connection_id': CONN, 'title': 'Chess Steps', 'handle': '@chesssteps', 'thumbnail': 'https://yt3.example.com/a.jpg'}}
TIP = 'YouTube lets this app upload about 5 videos a day; the rest upload on the following days.'
RIGHTS = ['yours', 'creative_commons', 'standard_license', 'unknown']
SHIFT = (date.today() + timedelta(days=10)).isoformat()
JOBS = ['1' * 32, '2' * 32]


def item(n):
    vid = ('vid%08d' % n)[:11]
    return {'id': vid, 'kind': 'short' if n % 3 == 0 else 'source', 'title': f'Video <i>{n}</i>', 'url': f'https://www.youtube.com/watch?v={vid}',
            'channel': 'Maker', 'views': 1000, 'views_per_day': 50, 'duration': 600, 'upload_date': '20261101', 'score': 80,
            'fit_reason': 'Fits.', 'viral_reason': 'Rising.', 'short_angle': 'Open fast.', 'rights': RIGHTS[n % 4], 'deep_review': None, 'evidence': []}


PROFILE = {'channel': {'id': 'UCaaa', 'title': 'Chess Steps', 'handle': '@chesssteps', 'subscribers': 1520}, 'is_new': False, 'niche': 'Chess',
           'audience': 'New players', 'what_works': [], 'package_id': None, 'best_hours': ['18:00', '20:00'],
           'best_hours_basis': 'similar channels', 'best_hours_tz': 'local', 'checked_at': 0}


def job_result(job):
    return {'id': job, 'status': 'complete', 'message': 'Done', 'progress': {'current': 6, 'total': 6},
            'result': {'source': {'title': 'Src', 'url': 'https://www.youtube.com/watch?v=vid00000000'},
                       'clips': [{'start': 0, 'end': 30, 'metadata': {'title': f'Clip <b>{job[0]}-{i}</b>', 'caption': 'Cap', 'description': 'Desc',
                                                                      'tags': ['chess'], 'hashtags': ['#Shorts']},
                                  'analysis': {'title_options': [f'Alt title {job[0]}-{i}', '<img src=x onerror=1>']}} for i in range(3)]}}


class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


def fake_get(key):
    if key == CONN:
        return {'connection_id': key, 'access_token': 't', 'channel': {'id': 'UCaaa', 'title': 'Chess Steps'}}
    raise youtube.ConnectionExpired('expired')


with tempfile.TemporaryDirectory() as tmp:
    app = API(Path(tmp) / 'data')
    app.youtube_connections.get = fake_get
    app.profiles.get = lambda connection, owner, refresh=False: PROFILE
    app.suggestions.status = lambda task_id, owner: {'status': 'complete', 'result': {'status': 'complete', 'warnings': [], 'items': [item(i) for i in range(7)]}}
    app.suggestions.latest = lambda channel_id, owner: {'status': 'complete', 'warnings': [], 'items': [item(i) for i in range(7)]}
    app.suggestions.estimate = lambda size: {'tokens': 1000, 'percent_of_daily': 8}
    app.store.authorized = lambda job, token: {'status': 'complete'} if token == 'tok-' + job else None
    app.runner.register = lambda *a, **k: None
    server = make_server('127.0.0.1', 0, app, handler_class=Quiet)
    origin = f'http://127.0.0.1:{server.server_port}'
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with patch.dict(os.environ, {'ALLOWED_ORIGINS': origin}), patch('service.api.llm.available', return_value=True), sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 1280, 'height': 900})
        page.add_init_script(f"try{{localStorage.setItem('yt-connections', {json.dumps(json.dumps(CHANNELS))})}}catch(e){{}}")
        errors, posts, saves = [], [], []
        page.on('pageerror', lambda err: errors.append(str(err)))
        page.on('dialog', lambda d: errors.append('native dialog: ' + d.message))

        def jobs_post(route):
            posts.append(json.loads(route.request.post_data))
            if len(posts) <= 2:
                job = JOBS[len(posts) - 1]
                route.fulfill(status=202, json={'id': job, 'token': 'tok-' + job, 'status': 'queued'})
            else:
                route.fulfill(status=429, json={'error': 'The daily limit for new projects has been reached.'})
        page.route('**/api/jobs', jobs_post)
        pending = {'n': 0}

        def job_get(route):
            job = route.request.url.rsplit('/', 1)[1]
            if pending['n'] > 0:
                pending['n'] -= 1
                return route.fulfill(json={'id': job, 'status': 'processing', 'message': 'Making', 'progress': {'current': 2, 'total': 6}})
            route.fulfill(json=job_result(job))
        page.route('**/api/jobs/*', job_get)
        page.route('**/clips/*/video*', lambda route: route.fulfill(status=200, body=b'', content_type='video/mp4'))
        page.on('request', lambda r: saves.append(json.loads(r.post_data)) if r.url.endswith('/api/schedule/save') else None)
        page.goto(origin + '/#channel-planner')

        expect(page.locator('.pl-pick-card')).to_have_count(7)
        expect(page.locator('[data-pl-step="schedule"]')).to_be_disabled()
        expect(page.locator('#pl-schedule-panel')).to_be_hidden()
        for n in (0, 1, 4):
            page.locator('.pl-pick-card').nth(n).locator('.pl-select').check()
        page.locator('#pl-make').click()
        expect(page.locator('#pl-make-panel')).to_be_visible()
        expect(page.locator('.mk-job')).to_have_count(3)
        assert [page.locator('[data-mk-count]').nth(i).input_value() for i in range(3)] == ['1', '2', '2']
        page.locator('#mk-start').click()

        # Two jobs start; the third hits the daily limit and stays queued.
        expect(page.locator('.mk-tomorrow')).to_contain_text('Try again tomorrow')
        expect(page.locator('#mk-error')).to_contain_text('daily limit')
        assert len(posts) == 3 and posts[0]['count'] == 1 and posts[1]['count'] == 2, posts
        assert all(b['mode'] == 'create' and b['burn'] is True and b['ai_research'] is True and b['connection_id'] == CONN for b in posts), posts
        expect(page.locator('.mk-clip')).to_have_count(6)
        expect(page.locator('#mk-clips b')).to_have_count(0)
        expect(page.locator('#mk-clips img')).to_have_count(0)
        assert page.locator('.mk-clip video').first.get_attribute('src').endswith(f'/api/jobs/{JOBS[0]}/clips/0/video?token=tok-{JOBS[0]}')
        page.locator('.mk-clip').first.locator('.mk-option', has_text='Alt title 1-0').click()
        expect(page.locator('.mk-clip').first.locator('[data-f="title"]')).to_have_value('Alt title 1-0')
        expect(page.locator('[data-pl-step="schedule"]')).to_be_enabled()

        # Schedule: 2 days x 3 per day = 6 rows.
        expect(page.locator('#sc-tip')).to_have_text(TIP)
        page.locator('#sc-tz').fill('UTC')
        page.locator('#sc-days').fill('2')
        page.locator('#sc-per-day').fill('3')
        page.locator('#sc-fill').click()
        expect(page.locator('#sc-table tbody tr')).to_have_count(6)
        expect(page.locator('#sc-save')).to_have_text('Schedule 6 Shorts')
        expect(page.locator('#sc-table tbody tr').first).to_contain_text('Alt title 1-0')
        filled = [page.locator('#sc-table tbody tr').nth(i).locator('.sc-time').input_value() for i in range(6)]
        assert filled[:3] == ['18:00', '20:00', '22:00'] and filled[3:] == filled[:3], filled
        chips = [page.locator('#sc-table tbody tr').nth(i).locator('.sc-rec').inner_text() for i in range(3)]
        assert chips == ['Use recommended (6:00 PM)', 'Use recommended (8:00 PM)', 'Use recommended (10:00 PM)'], chips
        rec = page.locator('#sc-table tbody tr').nth(1).locator('.sc-rec')
        expect(rec).to_have_text('Use recommended (8:00 PM)')
        expect(rec).to_have_attribute('title', 'Based on similar channels')
        page.locator('#sc-table tbody tr').nth(1).locator('.sc-time').fill('07:05')
        rec.click()
        expect(page.locator('#sc-table tbody tr').nth(1).locator('.sc-time')).to_have_value('20:00')

        # Real validate (no fake): a past date on row 3 makes exactly that row unreachable.
        row3 = page.locator('#sc-table tbody tr').nth(3).locator('.sc-date')
        kept = row3.input_value()
        row3.fill((date.today() - timedelta(days=1)).isoformat())
        page.locator('#sc-check').click()
        expect(page.locator('#sc-table tr.sc-bad')).to_have_count(1)
        expect(page.locator('#sc-table tbody tr').nth(3)).to_have_class('sc-bad')
        page.locator('#sc-table tbody tr').nth(3).locator('.sc-date').fill(kept)
        page.route('**/api/schedule/validate', lambda route: route.fulfill(json={'ok': False, 'unreachable': [1, 2], 'shift_to': SHIFT, 'warnings': ['late']}))

        # Validate: red rows and the shift banner, which re-proposes from the new date.
        page.locator('#sc-check').click()
        expect(page.locator('#sc-table tr.sc-bad')).to_have_count(2)
        shift = page.locator('#sc-shift')
        expect(shift).to_have_text(f'Shift start date to {SHIFT}')

        # Screenshots with the table in view.
        page.locator('#sc-table').scroll_into_view_if_needed()
        page.screenshot(path=str(SHOTS / 'task-7-schedule-1280.png'))
        page.set_viewport_size({'width': 360, 'height': 780})
        page.wait_for_timeout(300)
        width = page.locator('#workspaceHost').evaluate('h => Math.max(document.documentElement.scrollWidth, h.shadowRoot.querySelector("#pl-flow").scrollWidth, h.shadowRoot.querySelector("#channel-planner").scrollWidth, h.shadowRoot.querySelector("#sc-table").scrollWidth)')
        assert width <= 360, width
        page.locator('#sc-table tbody tr').nth(1).scroll_into_view_if_needed()
        page.screenshot(path=str(SHOTS / 'task-7-schedule-360.png'))
        page.set_viewport_size({'width': 1280, 'height': 900})

        shift.click()
        expect(page.locator('#sc-start')).to_have_value(SHIFT)
        expect(page.locator('#sc-table tr.sc-bad')).to_have_count(0)
        expect(page.locator('#sc-table tbody tr')).to_have_count(6)
        page.locator('#sc-table tbody tr').first.locator('.sc-time').fill('09:15')

        # Save needs the made-for-kids choice; the edited time is in the payload.
        page.locator('#sc-rights').check()
        page.locator('#sc-save').click()
        expect(page.locator('#sc-error')).to_contain_text('made for kids')
        page.locator('input[name="sc-kids"][value="no"]').check()
        page.locator('#sc-save').click()
        expect(page.locator('#sc-status tbody tr')).to_have_count(6)
        expect(page.locator('#sc-status')).to_contain_text('Planned')
        body = saves[-1]
        assert body['slots'][0]['publish_at'] == f'{SHIFT}T09:15:00Z', body['slots'][0]
        assert body['slots'][1]['publish_at'] == f'{SHIFT}T20:00:00Z', body['slots'][1]
        assert body['made_for_kids'] is False and body['confirmed'] is True and body['connection_id'] == CONN
        assert body['jobs'] == {j: 'tok-' + j for j in JOBS}, body['jobs']
        assert body['metadata'][f'{JOBS[0]}:0']['title'] == 'Alt title 1-0', body['metadata']
        assert len(body['slots']) == 6
        # Reload: jobs and tokens come back from localStorage, unfinished ones resume polling, Schedule still saves.
        stored = json.loads(page.evaluate("localStorage.getItem('make-jobs')"))
        assert [j['id'] for j in stored] == JOBS and stored[0]['token'] == 'tok-' + JOBS[0], stored
        pending['n'] = 2
        page.reload()
        expect(page.locator('.mk-job')).to_have_count(2)
        expect(page.locator('.mk-clip')).to_have_count(6)
        expect(page.locator('[data-pl-step="schedule"]')).to_be_enabled()
        page.locator('#sc-tz').fill('UTC')
        page.locator('#sc-start').fill(SHIFT)
        page.locator('#sc-days').fill('2')
        page.locator('#sc-per-day').fill('3')
        page.locator('#sc-fill').click()
        expect(page.locator('#sc-table tbody tr')).to_have_count(6)
        page.locator('#sc-rights').check()
        page.locator('input[name="sc-kids"][value="yes"]').check()
        before = len(saves)
        page.locator('#sc-save').click()
        expect(page.locator('#sc-msg')).to_contain_text('Scheduled')
        assert len(saves) == before + 1 and saves[-1]['jobs'] == {j: 'tok-' + j for j in JOBS} and saves[-1]['made_for_kids'] is True, saves[-1]
        assert not errors, errors
        browser.close()
print('schedule browser OK')
sys.exit(0)
