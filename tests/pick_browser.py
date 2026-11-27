"""Browser check of Connect + Pick (steps 2 and 3). Profiles and Suggestions are patched; no live AI or YouTube.

Run: $env:PYTHONPATH='.'; .venv\\Scripts\\python.exe tests\\pick_browser.py
"""
import json
import os
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch
from wsgiref.simple_server import make_server, WSGIRequestHandler

from playwright.sync_api import sync_playwright, expect
from service import youtube
from service.api import API

SHOTS = Path(__file__).resolve().parents[1] / '.superpowers' / 'sdd' / '2026-11-27-pick-make-schedule'
TASK = 'c' * 32
CONN_A, CONN_B = 'A' * 43, 'B' * 43
CHANNELS = {
    'UCaaa': {'connection_id': CONN_A, 'title': 'Chess Steps', 'handle': '@chesssteps', 'thumbnail': 'https://yt3.example.com/a.jpg'},
    'UCbbb': {'connection_id': CONN_B, 'title': 'Cooking <b>Fast</b>', 'handle': '@cookfast', 'thumbnail': 'javascript:alert(1)'},
}
RIGHTS = ['yours', 'creative_commons', 'standard_license', 'unknown']


def item(n):
    vid = ('vid%08d' % n)[:11]
    return {'id': vid, 'kind': 'short' if n % 3 == 0 else 'source', 'title': f'Video <i>{n}</i>', 'url': f'https://www.youtube.com/watch?v={vid}',
            'channel': f'Maker {n}', 'views': 10000 * n, 'views_per_day': 500 * n, 'duration': 600, 'upload_date': '20261101',
            'score': 95 - n * 3, 'fit_reason': 'Fits your chess audience.', 'viral_reason': 'Fast rising views.',
            'short_angle': 'Open on the blunder.', 'rights': RIGHTS[n % 4],
            'deep_review': {'status': 'complete', 'moments': [{'start': 65, 'end': 80, 'observation': 'Big reaction'}]} if n < 3 else None,
            'evidence': [{'title': 'On YouTube', 'url': f'https://www.youtube.com/watch?v={vid}'}, {'title': 'Bad', 'url': 'javascript:alert(1)'}]}


PROFILE = {'channel': {'id': 'UCaaa', 'title': 'Chess Steps', 'handle': '@chesssteps', 'subscribers': 1520, 'views': 90000, 'videos': 40},
           'is_new': False, 'niche': 'Beginner chess', 'audience': 'New players', 'tone': 'Friendly',
           'what_works': ['Short puzzles', 'Opening traps'], 'what_to_avoid': [], 'search_queries': ['chess'],
           'top_videos': [], 'package_id': None, 'analytics': {'enabled': False, 'status': 'unavailable', 'basis': ''},
           'best_hours': ['18:00', '20:00'], 'best_hours_basis': 'similar channels', 'best_hours_tz': 'local', 'checked_at': 0}


class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


state = {'size': 7, 'profile_calls': [], 'starts': []}


def fake_get(key):
    for cid, c in CHANNELS.items():
        if c['connection_id'] == key:
            return {'connection_id': key, 'access_token': 't', 'channel': {'id': cid, 'title': c['title']}}
    raise youtube.ConnectionExpired('expired')


def fake_profile(connection, owner, refresh=False):
    state['profile_calls'].append((connection['channel']['id'], refresh))
    return dict(PROFILE, channel=dict(PROFILE['channel'], id=connection['channel']['id'], title=connection['channel']['title']))


def fake_start(connection, owner, size, confirm=False):
    state['starts'].append((size, confirm))
    state['size'] = size
    return {'status': 'processing', 'task_id': TASK}


def fake_status(task_id, owner):
    n = state['size']
    return {'status': 'complete', 'message': 'Your suggestions are ready.',
            'result': {'channel_id': 'UCaaa', 'status': 'complete', 'warnings': [], 'size': n, 'items': [item(i) for i in range(n)]}}


with tempfile.TemporaryDirectory() as tmp:
    app = API(Path(tmp) / 'data')
    app.youtube_connections.get = fake_get
    app.profiles.get = fake_profile
    app.suggestions.start = fake_start
    app.suggestions.status = fake_status
    app.suggestions.latest = lambda channel_id, owner: None
    app.suggestions.estimate = lambda size: {'tokens': 1000, 'percent_of_daily': 8 if size == 7 else 60}
    server = make_server('127.0.0.1', 0, app, handler_class=Quiet)
    origin = f'http://127.0.0.1:{server.server_port}'
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with patch.dict(os.environ, {'ALLOWED_ORIGINS': origin}), patch('service.api.llm.available', return_value=True), sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 1280, 'height': 900})
        page.add_init_script(f"try{{if(!localStorage.getItem('yt-connections'))localStorage.setItem('yt-connections', {json.dumps(json.dumps(CHANNELS))})}}catch(e){{}}")
        errors = []
        page.on('pageerror', lambda err: errors.append(str(err)))
        page.on('dialog', lambda d: errors.append('native dialog: ' + d.message))
        page.goto(origin + '/#channel-planner')

        # Stepper: all steps are buttons; Pick unlocks with a channel, Make waits for a selection.
        expect(page.locator('.pl-stepper')).not_to_contain_text('coming soon')
        expect(page.locator('[data-pl-step="pick"]')).to_be_enabled()
        expect(page.locator('[data-pl-step="make"]')).to_be_disabled()
        expect(page.locator('[data-pl-step="schedule"]')).to_be_disabled()

        # Switcher lists 2 channels, escaped; the profile renders.
        expect(page.locator('#pl-channel option')).to_have_count(2)
        expect(page.locator('#pl-channel option').nth(1)).to_have_text('Cooking <b>Fast</b> (@cookfast)')
        expect(page.locator('#pl-profile')).to_contain_text('Beginner chess')
        expect(page.locator('#pl-profile')).to_contain_text('Short puzzles')
        expect(page.locator('#pl-hours-basis')).to_contain_text('Based on similar channels')
        expect(page.locator('#pl-channel-card')).to_contain_text('1,520 subscribers')
        expect(page.locator('#pl-channel-card')).to_contain_text('@chesssteps')
        expect(page.locator('#pl-estimate')).to_contain_text("8% of today's free AI limit")
        page.locator('#pl-profile [data-pl-flow="refresh"]').click()
        expect(page.locator('#pl-profile')).to_contain_text('Beginner chess')
        assert ('UCaaa', True) in state['profile_calls'], state['profile_calls']

        # Batch of 7.
        page.locator('#pl-find').click()
        expect(page.locator('.pl-pick-card')).to_have_count(7)
        assert state['starts'][-1] == (7, False), state['starts']
        expect(page.locator('#pl-results h3 i')).to_have_count(0)
        expect(page.locator('#pl-results a[href^="javascript"]')).to_have_count(0)
        for a in page.locator('#pl-results a').all():
            assert a.get_attribute('href').startswith('https://') and 'noopener' in a.get_attribute('rel')
        first = page.locator('.pl-pick-card').nth(0)
        expect(first.locator('img.pl-thumb')).to_have_attribute('src', 'https://i.ytimg.com/vi/vid00000000/hqdefault.jpg')
        expect(first).to_contain_text('Viral potential')
        expect(first).to_contain_text('1:05–1:20')
        expect(first.locator('.pl-badge.free')).to_be_visible()
        expect(page.locator('.pl-pick-card').nth(1)).to_contain_text('Long video')
        expect(page.locator('.pl-pick-card').nth(0)).to_contain_text('Short')

        # Green selects directly; red needs the rights tick first.
        first.locator('.pl-select').check()
        expect(page.locator('#pl-count')).to_have_text('1 selected')
        expect(page.locator('[data-pl-step="make"]')).to_be_enabled()
        red = page.locator('.pl-pick-card').nth(2)
        expect(red.locator('.pl-badge.taken')).to_have_text('Check reuse rights')
        expect(red.locator('.pl-select')).to_be_disabled()
        red.locator('.pl-rights-tick').check()
        red.locator('.pl-select').check()
        expect(page.locator('#pl-make')).to_have_text('Make Shorts from 2 selected')
        flow = page.evaluate('window.ShortlistFlow')
        assert len(flow['selected']) == 2 and flow['activeChannel']['channel_id'] == 'UCaaa', flow
        assert [s['rights_confirmed'] for s in flow['selected']] == [False, True], flow
        red.locator('.pl-rights-tick').uncheck()
        expect(page.locator('#pl-count')).to_have_text('1 selected')
        expect(red.locator('.pl-select')).not_to_be_checked()

        # Screenshots of 7 cards.
        page.locator('#pl-pick').scroll_into_view_if_needed()
        page.screenshot(path=str(SHOTS / 'task-6-pick-1280.png'), full_page=True)
        page.set_viewport_size({'width': 360, 'height': 780})
        page.wait_for_timeout(300)
        width = page.locator('#workspaceHost').evaluate('h => Math.max(document.documentElement.scrollWidth, h.shadowRoot.querySelector("#pl-flow").scrollWidth, h.shadowRoot.querySelector("#channel-planner").scrollWidth)')
        assert width <= 360, width
        page.screenshot(path=str(SHOTS / 'task-6-pick-360.png'), full_page=True)
        page.set_viewport_size({'width': 1280, 'height': 900})

        # Batch of 14 asks in-page because it is over 50%.
        page.locator('.pl-size span', has_text='14').click()
        expect(page.locator('#pl-estimate')).to_contain_text('60%')
        page.locator('#pl-find').click()
        expect(page.locator('#app-dialog')).to_be_visible()
        page.locator('#app-dialog-confirm').click()
        expect(page.locator('.pl-pick-card')).to_have_count(14)
        assert state['starts'][-1] == (14, True), state['starts']
        expect(page.locator('#pl-count')).to_have_text('0 selected')

        # Switching channels reloads the profile for that channel.
        page.locator('#pl-channel').select_option('UCbbb')
        expect(page.locator('#pl-channel-card')).to_contain_text('Cooking <b>Fast</b>')
        expect(page.locator('#pl-channel-card img')).to_have_count(0)
        assert page.evaluate("localStorage.getItem('yt-active')") == 'UCbbb'

        # Expired login: the reconnect message.
        page.route('**/api/suggestions/start', lambda route: route.fulfill(status=401, json={'error': 'Reconnect your channel.', 'reconnect': True}))
        page.locator('.pl-size span', has_text='7').click()
        expect(page.locator('#pl-estimate')).to_contain_text('8%')
        page.locator('#pl-find').click()
        expect(page.locator('#pl-reconnect')).to_contain_text('Your YouTube login expired. Reconnect your channel.')
        expect(page.locator('#pl-reconnect button')).to_be_visible()
        assert not errors, errors
        browser.close()
print('pick browser OK')
sys.exit(0)
