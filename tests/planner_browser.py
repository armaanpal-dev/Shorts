"""Browser check of the researched channel planner (step 1). Planner is patched; no live AI.

Run: .venv\\Scripts\\python.exe tests\\planner_browser.py
"""
import os
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch
from wsgiref.simple_server import make_server, WSGIRequestHandler

from playwright.sync_api import sync_playwright, expect
from service.api import API

SHOTS = Path(__file__).resolve().parents[1] / '.superpowers' / 'sdd' / '2026-11-27-channel-planner'
TASK = 'b' * 32
PACKAGE = {
    'interest': 'chess', 'checked_at': '2026-11-27T10:00:00Z', 'status': 'complete', 'warnings': [],
    'niche': {'name': 'Chess for total beginners', 'why': 'Short <b>puzzle</b> videos are growing fast.',
              'evidence': [{'title': 'Chess boom', 'url': 'https://example.com/chess'},
                           {'title': 'Bad link', 'url': 'javascript:alert(1)'}]},
    'formula': {'topics': ['Opening traps', 'Puzzles'], 'title_patterns': ['I tried X for 30 days'],
                'video_length': '8-12 minutes', 'posting_rhythm': '3 per week', 'thumbnail_style': 'Big board, one arrow',
                'evidence': []},
    'names': [{'name': 'Pawn Steps', 'handle': 'pawnsteps', 'handle_status': 'appears_free', 'reason': 'Friendly and short'},
              {'name': 'Check Mate Kid', 'handle': 'checkmatekid', 'handle_status': 'taken', 'reason': ''},
              {'name': 'Board Basics', 'handle': 'boardbasics', 'handle_status': 'unknown', 'reason': ''}],
    'description': 'Learn chess one small step at a time.', 'keywords': ['chess', 'beginner chess', 'chess puzzles'],
    'links': [{'label': 'Instagram', 'suggestion': 'Post daily puzzles'}],
    'banner_idea': 'A chessboard fading into a sunrise', 'avatar_idea': 'A smiling pawn',
    'posting_plan': {'shorts_per_day': 1, 'long_per_week': 2, 'best_times_hint': 'Evenings', 'basis': 'similar channels'},
    'example_videos': [{'video_id': 'abcdefghijk', 'title': 'Win in 4 moves', 'url': 'https://www.youtube.com/watch?v=abcdefghijk',
                        'views': 1200000, 'views_per_day': 40000}],
    'alternatives': [{'niche': 'Chess history', 'why': 'Story-driven videos'}],
}
HEADINGS = ['Niche + why', 'The formula', 'Name & handle', 'Description', 'Keywords', 'Links',
            'Banner & profile picture ideas', 'Posting plan', 'Example viral videos', 'Other niches to consider']


class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


state = {'done': False, 'status_calls': 0, 'starts': []}


def fake_start(interest, confirm=False, owner=''):
    state['starts'].append((interest, confirm))
    return {'status': 'processing', 'task_id': TASK}


def fake_status(task_id, owner=None):
    state['status_calls'] += 1
    if not state['done']:
        return {'status': 'processing', 'message': 'Scanning YouTube…', 'result': None}
    return {'status': 'complete', 'message': 'Done', 'result': PACKAGE}


with tempfile.TemporaryDirectory() as tmp:
    app = API(Path(tmp) / 'data')
    app.planner.start = fake_start
    app.planner.status = fake_status
    app.planner.estimate = lambda interest: {'tokens': 1000, 'percent_of_daily': 12}
    server = make_server('127.0.0.1', 0, app, handler_class=Quiet)
    origin = f'http://127.0.0.1:{server.server_port}'
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with patch.dict(os.environ, {'ALLOWED_ORIGINS': origin}), patch('service.api.llm.available', return_value=True), sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 1280, 'height': 900})
        errors = []
        page.on('pageerror', lambda err: errors.append(str(err)))
        page.on('dialog', lambda d: errors.append('native dialog: ' + d.message))
        page.goto(origin + '/#channel-planner')
        expect(page.locator('.pl-stepper')).to_contain_text('Schedule')
        expect(page.locator('#planner-estimate')).to_contain_text("Uses about 12% of today's free AI limit")
        expect(page.locator('#planner-quick')).to_be_hidden()
        stepper_y = page.locator('.pl-stepper').bounding_box()['y']
        connect_y = page.locator('.youtube-account').bounding_box()['y']
        assert stepper_y < page.locator('#planner-connect').bounding_box()['y'] < connect_y, (stepper_y, connect_y)
        page.locator('[data-pl-step="connect"]').click()
        expect(page.locator('#planner-connect')).to_be_focused()

        # planner-resume: reload mid-run, polling picks the saved task back up.
        page.locator('#planner-interest').fill('chess')
        page.locator('#planner-find').click()
        expect(page.locator('#planner-steps li.now')).to_contain_text('Scanning YouTube')
        token = page.evaluate("localStorage.getItem('planner-token')")
        assert token and len(token) == 48, token
        assert page.evaluate("localStorage.getItem('planner-task')") == TASK
        page.route('**/api/planner/status', lambda route: route.abort())
        expect(page.locator('#planner-lost')).to_contain_text('Lost connection, retrying', timeout=20000)
        page.unroute('**/api/planner/status')
        page.reload()
        before = state['status_calls']
        expect(page.locator('#planner-steps li.now')).to_contain_text('Scanning YouTube')
        state['done'] = True
        for heading in HEADINGS:
            expect(page.locator('.pl-card h3', has_text=heading).first).to_be_visible(timeout=10000)
        assert state['status_calls'] > before
        assert page.evaluate("localStorage.getItem('planner-task')") is None
        assert page.evaluate("localStorage.getItem('planner-token')") == token
        expect(page.locator('.pl-name').first).to_contain_text('@pawnsteps')
        expect(page.locator('.pl-badge').first).to_have_text('appears free')
        expect(page.locator('.pl-badge.taken')).to_have_text('taken')
        expect(page.locator('.pl-badge.unknown')).to_have_text("couldn't check")
        expect(page.locator('#planner-results b')).to_have_count(0)
        expect(page.locator('#planner-results a[href^="javascript"]')).to_have_count(0)
        for a in page.locator('#planner-results a').all():
            assert a.get_attribute('href').startswith('https://') and 'noopener' in a.get_attribute('rel')
        page.locator('.pl-card').first.scroll_into_view_if_needed()
        page.screenshot(path=str(SHOTS / 'task-6-planner-1280.png'), full_page=True)

        # Save inline, reload, open from Saved packages.
        page.locator('.pl-name').nth(1).click()
        page.locator('[data-pl="save"]').click()
        page.locator('#planner-save-name').fill('My chess channel')
        page.locator('#planner-save-form button[type="submit"]').click()
        expect(page.locator('#planner-save-msg')).to_contain_text('Saved')
        page.reload()
        page.locator('#planner-saved-toggle').click()
        expect(page.locator('#planner-saved')).to_contain_text('My chess channel')
        page.locator('#planner-saved [data-pl="open"]').click()
        expect(page.locator('.pl-card h3', has_text='Niche + why')).to_be_visible()
        assert page.locator('input[name="planner-name"]').nth(1).is_checked()

        # Phone width: no horizontal scroll.
        page.set_viewport_size({'width': 360, 'height': 780})
        page.wait_for_timeout(200)
        width = page.locator('#workspaceHost').evaluate('h => Math.max(document.documentElement.scrollWidth, h.shadowRoot.querySelector("#channel-planner").scrollWidth)')
        assert width <= 360, width
        page.screenshot(path=str(SHOTS / 'task-6-planner-360.png'), full_page=True)

        # Delete uses the in-page dialog.
        page.locator('#planner-saved [data-pl="delete"]').click()
        page.locator('#app-dialog-confirm').click()
        expect(page.locator('#planner-saved')).to_contain_text('Nothing saved yet')

        # Over-50% estimate asks inside the page; 429 shows a friendly message.
        app.planner.estimate = lambda interest: {'tokens': 9000, 'percent_of_daily': 70}
        page.locator('#planner-interest').fill('chess openings')
        expect(page.locator('#planner-estimate')).to_contain_text('70%')
        page.route('**/api/planner/start', lambda route: route.fulfill(status=429, json={'error': 'limit'}))
        page.locator('#planner-find').click()
        expect(page.locator('#app-dialog')).to_be_visible()
        page.locator('#app-dialog-confirm').click()
        expect(page.locator('#planner-error')).to_contain_text('come back tomorrow')
        assert not errors, errors
        browser.close()
print('planner browser OK')
sys.exit(0)
