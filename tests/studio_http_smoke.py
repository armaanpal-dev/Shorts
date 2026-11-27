"""Exercise the actual mounted studio with two separate HTTP account sessions."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
BASE = 'http://127.0.0.1:8901'
with tempfile.TemporaryDirectory(prefix='shortlist-gateway-') as temp:
    env = {**os.environ, 'DATA_DIR':temp, 'PEAKCUT_DATA':str(Path(temp)/'creator-studio'),
        'PEAKCUT_DATABASE_URL':'sqlite:///'+(Path(temp)/'studio.db').as_posix(),
        'PEAKCUT_ACCOUNTS':'1', 'PEAKCUT_VERIFY_EMAIL':'0', 'PEAKCUT_FETCH_MODEL':'0',
        'SHORTLIST_STUDIO_GUESTS':os.getenv('TEST_STUDIO_GUESTS','0'),
        'PEAKCUT_UPDATE_CHECK':'0', 'PEAKCUT_PUBLIC_URL':BASE+'/studio', 'PEAKCUT_SMTP_HOST':'',
        'DATABASE_URL':'', 'SHORTLIST_WEB_URL':BASE, 'ALLOWED_ORIGINS':BASE,
        'PEAKCUT_AI_KEY':'', 'GEMINI_API_KEY':'', 'GROQ_API_KEY':'', 'GOOGLE_CLIENT_ID':''}
    log = (Path(temp)/'server.log').open('w', encoding='utf-8')
    server = subprocess.Popen([sys.executable,'-m','uvicorn','service.gateway:create_app','--factory',
        '--host','127.0.0.1','--port','8901','--no-access-log'], cwd=ROOT, env=env, stdout=log, stderr=log)
    try:
        for _ in range(60):
            try:
                if httpx.get(BASE+'/studio/healthz').status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            if server.poll() is not None:
                raise AssertionError('Gateway failed to start')
            time.sleep(.25)
        else:
            raise AssertionError('Gateway did not start')
        with httpx.Client(base_url=BASE, headers={'Origin':BASE}) as a, httpx.Client(base_url=BASE, headers={'Origin':BASE}) as b:
            entry = a.get('/studio/app')
            assert entry.status_code == 307 and entry.headers['location'] == '/#create'
            entry = a.get('/')
            assert entry.status_code == 200 and 'workspaceHost' in entry.text
            if env['SHORTLIST_STUDIO_GUESTS']=='1':
                assert entry.status_code == 200, entry.text
                guest = a.get('/studio/api/status').json()['user']
                assert guest['guest'] is True and guest['is_admin'] is False and guest['email']=='', guest
                private = a.post('/studio/api/creators',json={'name':'Private guest workspace'})
                assert private.status_code == 200, private.text
                first_id = private.json()['id']
                boot = b.get('/studio/api/status')
                assert boot.status_code == 200 and boot.json()['user']['id'] != guest['id']
                assert not any(c['id']==first_id for c in b.get('/studio/api/creators').json())
                assert a.get('/studio/api/admin/overview').status_code == 404
                assert a.post('/studio/api/ai',json={}).status_code in (403,405)
                a.cookies.clear();b.cookies.clear()
            else:
                assert a.get('/studio/api/status').status_code == 401
            for client, email in ((a,'owner@example.com'),(b,'other@example.com')):
                signup = client.post('/studio/api/auth/signup',json={'email':email,'password':'A-good-test-password-827','name':'Test creator'})
                assert signup.status_code == 200, signup.text
                assert 'Path=/studio/' in signup.headers['set-cookie']
                assert signup.json()['user']['is_admin'] is False
            css = a.get('/studio/assets/shortlist.css')
            assert css.status_code == 200 and css.headers['content-type'].startswith('text/css')
            deep = a.get('/studio/app/settings/apps')
            assert deep.status_code == 307 and deep.headers['location'] == '/#settings/apps'
            html = a.get('/').text
            assert '/studio/api/status' in html and 'href="/studio/assets/shortlist.css"' in html
            scripts = '\n'.join(re.findall(r'<script(?:\s[^>]*)?>(.*?)</script>', html, re.S))
            script = Path(temp)/'browser.js';script.write_text(scripts,encoding='utf-8')
            subprocess.run(['node','--check',str(script)],check=True,capture_output=True)
            creator = a.post('/studio/api/creators',json={'name':'Private workspace'})
            assert creator.status_code == 200, creator.text
            cid = creator.json()['id']
            assert any(c['id']==cid for c in a.get('/studio/api/creators').json())
            assert not any(c['id']==cid for c in b.get('/studio/api/creators').json())
            assert b.get('/studio/api/admin/overview').status_code == 404
            assert a.post('/studio/api/creators',json={'name':'Blocked'},headers={'Origin':'https://other.example'}).status_code == 403
            assert a.get('/api/health').status_code == 200
            from service.store import Store
            original = Store(temp)
            jid, token = original.submit({'url':'https://youtu.be/abcdefghijk'}, 'workspace-test')
            imported = a.post('/studio/api/shortlist/projects', json={'projects':[{'id':jid,'token':token}]})
            assert imported.status_code == 200, imported.text
            recovered = a.get('/studio/api/shortlist/projects').json()['projects']
            assert len(recovered) == 1 and recovered[0]['id'] == jid
            assert b.get('/studio/api/shortlist/projects').json()['projects'] == []
            assert b.post('/studio/api/shortlist/projects', json={'projects':[{'id':jid,'token':'wrong'}]}).status_code == 200
            assert b.get('/studio/api/shortlist/projects').json()['projects'] == []
            assert a.get('/api/jobs/'+jid, headers={'Authorization':'Bearer '+recovered[0]['token']}).status_code == 200
            assert a.get('/workspace.js').headers['content-type'].startswith(('text/javascript','application/javascript'))
            assert a.get('/studio.css').headers['content-type'].startswith('text/css')
            logout = a.post('/studio/api/auth/logout',json={})
            assert logout.status_code == 200 and 'Path=/studio/' in logout.headers['set-cookie']
            assert a.get('/studio/api/jobs').status_code == 401
        print('Mounted HTTP smoke passed: sign-in, scoped cookies, deep links, JS syntax, styles, account isolation, cross-origin rejection, logout and original API.')
    finally:
        if sys.platform == 'win32' and server.poll() is None:
            subprocess.run(['powershell','-NoProfile','-Command',
                f'Get-CimInstance Win32_Process | Where-Object ParentProcessId -eq {server.pid} | ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }}; Stop-Process -Id {server.pid} -Force -ErrorAction SilentlyContinue'],capture_output=True)
        elif server.poll() is None:
            server.terminate()
        server.wait(timeout=15);log.close()
