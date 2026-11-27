"""Supervise a Windows-friendly API, local worker, HTTPS tunnel and Vercel update."""
import argparse
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / '.local-services'
DOWNLOAD = 'https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe'
ENV_KEYS = set('ALLOWED_ORIGINS PORT DATA_DIR SPEECH_PROVIDER WRITING_PROVIDER WHISPER_MODEL GROQ_API_KEY GEMINI_API_KEY GEMINI_MODEL RESEARCH_PROVIDER TEXT_MODEL MAX_QUEUE DAILY_JOB_LIMIT PER_IP_DAILY_LIMIT MAX_VIDEO_MINUTES MAX_DOWNLOAD_MB RETENTION_HOURS MIN_FREE_DISK_MB TRUST_CLOUDFLARE TRUST_PROXY PUBLIC_API_URL YOUTUBE_CLIENT_ID DATABASE_URL DATABASE_URL_FILE DATABASE_SCHEMA SUPABASE_URL SUPABASE_SECRET_KEY SUPABASE_SECRET_KEY_FILE SUPABASE_SERVICE_ROLE_KEY SUPABASE_STORAGE_BUCKET RESEARCH_MODEL AI_RESEARCH_DAILY_LIMIT AI_RESEARCH_CHANNEL_LIMIT'.split())
ENV_KEYS.update(('SHORTLIST_STUDIO_GUESTS','SHORTLIST_GUEST_DAILY_JOBS','SHORTLIST_GUEST_DAILY_JOBS_TOTAL'))
ENV_KEYS.update(('GEMINI_VIDEO_MODEL','SHORTLIST_VIDEO_REVIEW_WINDOWS'))


def load_config(path=None):
    path = Path(path or ROOT / '.env.local')
    if not path.exists():
        shutil.copyfile(ROOT / '.env.local.example', path)
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        name, separator, value = line.partition('=')
        name = name.strip()
        if not separator or (name not in ENV_KEYS and not name.startswith('PEAKCUT_') and name not in ('GOOGLE_CLIENT_ID','GOOGLE_CLIENT_SECRET','SHORTLIST_WEB_URL')):
            raise ValueError(f'Unsupported configuration key in {path.name}: {name}')
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        os.environ[name] = value
    data = Path(os.environ.get('DATA_DIR', 'data'))
    if not data.is_absolute():
        os.environ['DATA_DIR'] = str(ROOT / data)
    port = int(os.environ.get('PORT', '8080'))
    if os.getenv('SHORTLIST_TUNNEL_ORIGIN'):
        os.environ['PUBLIC_API_URL'] = os.environ['SHORTLIST_TUNNEL_ORIGIN']
    if not 1024 <= port <= 65535:
        raise ValueError('PORT must be between 1024 and 65535.')
    return port


def check_dependencies():
    missing = []
    for name in ('uvicorn', 'fastapi', 'sqlalchemy', 'sherpa_onnx', 'httpx', 'multipart', 'yt_dlp', 'yt_dlp_ejs', 'imageio_ffmpeg', 'requests', 'faster_whisper'):
        try:
            importlib.import_module(name)
        except ImportError:
            missing.append(name)
    if missing:
        raise RuntimeError('Missing local dependencies: ' + ', '.join(missing) + '. Run start-local-web.bat to install them.')


def public_url(value):
    from urllib.parse import urlsplit
    url = urlsplit(value)
    if url.scheme != 'https' or not url.hostname or url.username or url.password or url.path not in ('','/') or url.query or url.fragment:
        raise ValueError('PUBLIC_API_URL must be an HTTPS origin without a path, credentials or query string.')
    return value.rstrip('/')


def tunnel_url(text):
    match = re.search(r'https://[a-z0-9]+(?:-[a-z0-9]+)*\.trycloudflare\.com\b', text)
    return match.group(0) if match else None


def health(url):
    request = urllib.request.Request(url.rstrip('/') + '/api/health', headers={'Cache-Control': 'no-cache'})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.load(response)
    except OSError:
        # A newly allocated quick-tunnel name can remain in a local resolver's
        # negative cache. Verify the same HTTPS hostname through public DNS;
        # curl still performs normal TLS certificate verification.
        from urllib.parse import urlsplit
        host = urlsplit(url).hostname or ''
        if not host.endswith('.trycloudflare.com'):
            raise
        cli = shutil.which('curl.exe') or shutil.which('curl')
        if not cli:
            raise
        result = subprocess.run([cli,'--silent','--show-error','--fail','--doh-url',
            'https://dns.google/dns-query','--connect-timeout','5','--max-time','10',
            url.rstrip('/')+'/api/health'],capture_output=True,timeout=12,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
        if result.returncode:
            raise OSError('The public tunnel is not ready yet.')
        return json.loads(result.stdout)


def wait_ready(url, processes, seconds=90):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        for process in processes:
            if process.poll() is not None:
                raise RuntimeError('A local service exited during startup. See .local-services/*.log.')
        try:
            if health(url).get('worker_online'):
                return
        except (OSError, ValueError):
            pass
        time.sleep(1)
    raise RuntimeError(f'The processing service did not become ready at {url}. See .local-services/*.log.')


def get_cloudflared():
    installed = shutil.which('cloudflared')
    if installed:
        return installed
    binary = RUNTIME / 'cloudflared.exe'
    if binary.exists() and binary.stat().st_size > 1000000:
        return str(binary)
    if sys.platform != 'win32':
        raise RuntimeError('Install cloudflared for this operating system, then start again.')
    print('Downloading the official Cloudflare tunnel client…', flush=True)
    temporary = RUNTIME / 'cloudflared.download'
    try:
        with urllib.request.urlopen(DOWNLOAD, timeout=60) as response, temporary.open('wb') as output:
            shutil.copyfileobj(response, output)
        if temporary.stat().st_size < 1000000:
            raise RuntimeError('The tunnel client download was incomplete.')
        temporary.replace(binary)
    except OSError as exc:
        raise RuntimeError('Could not download cloudflared. Check internet access and try again.') from exc
    return str(binary)


def deploy(url):
    if not (ROOT / '.vercel' / 'project.json').exists():
        raise RuntimeError('No linked Vercel project. Run vercel link from this folder first.')
    cli = shutil.which('vercel.cmd') or shutil.which('vercel')
    if not cli:
        raise RuntimeError('Vercel CLI is missing. Install it with npm install -g vercel, then run vercel login.')
    print('Updating the linked Vercel website with this processing address…', flush=True)
    subprocess.run(['node', 'scripts/set-studio-origin.mjs', public_url(url)], cwd=ROOT, check=True)
    result = subprocess.run([cli, 'deploy', '--prod', '--yes', '--build-env', 'SHORTLIST_API_URL=' + public_url(url),
                             '--build-env', 'SHORTLIST_ALLOW_UNCONNECTED=0'], cwd=ROOT)
    if result.returncode:
        raise RuntimeError('Vercel deployment failed. Check the CLI output above and retry the launcher.')


def stop_process(process):
    """Windows virtualenv launchers have a child interpreter that also must stop."""
    if process.poll() is not None:
        return
    if sys.platform == 'win32':
        script = f'''$allProcesses = @(Get-CimInstance Win32_Process)
$taskIds = [System.Collections.Generic.List[int]]::new()
$taskIds.Add({int(process.pid)})
for ($index=0; $index -lt $taskIds.Count; $index++) {{
  foreach ($child in $allProcesses) {{
    if ($child.ParentProcessId -eq $taskIds[$index] -and -not $taskIds.Contains([int]$child.ProcessId)) {{ $taskIds.Add([int]$child.ProcessId) }}
  }}
}}
for ($index=$taskIds.Count-1; $index -ge 0; $index--) {{ Stop-Process -Id $taskIds[$index] -Force -ErrorAction SilentlyContinue }}'''
        subprocess.run(['powershell', '-NoProfile', '-Command', script], capture_output=True, timeout=20)
    else:
        process.terminate()
    process.wait(timeout=15)


def supervise(no_publish=False):
    port = load_config()
    check_dependencies()
    RUNTIME.mkdir(exist_ok=True)
    processes, files = [], []
    # Only this launcher's own process handles are stopped; unrelated Python/tunnel processes are untouched.
    def spawn(name, args):
        output = (RUNTIME / (name + '.log')).open('w', encoding='utf-8')
        files.append(output)
        process = subprocess.Popen(args, cwd=ROOT, env=os.environ.copy(), stdin=subprocess.DEVNULL,
            stdout=output, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
        processes.append(process)
        return process
    try:
        local = f'http://127.0.0.1:{port}'
        # Refuse to take over a port belonging to another app or an older launcher.
        import socket
        with socket.socket() as check:
            check.bind(('127.0.0.1',port))
        print('Starting the local API and video worker…', flush=True)
        api_process = spawn('api', [sys.executable, '-m', 'service.local', 'api'])
        spawn('worker', [sys.executable, '-m', 'service.local', 'worker'])
        wait_ready(local, processes)
        url = os.getenv('PUBLIC_API_URL', '').strip()
        if url:
            url = public_url(url)
            print('Using your configured stable tunnel: ' + url, flush=True)
        else:
            client = get_cloudflared()
            spawn('tunnel', [client, 'tunnel', '--no-autoupdate', '--url', local, '--protocol', 'http2'])
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                if any(p.poll() is not None for p in processes):
                    raise RuntimeError('A service stopped. See .local-services/*.log.')
                url = tunnel_url((RUNTIME / 'tunnel.log').read_text(encoding='utf-8', errors='replace'))
                if url:
                    break
                time.sleep(1)
            if not url:
                raise RuntimeError('Cloudflare did not provide a tunnel URL. See .local-services/tunnel.log.')
        # OAuth callback URLs must match the actual tunnel, not localhost.
        if os.environ.get('PUBLIC_API_URL') != url:
            os.environ['PUBLIC_API_URL'] = url
            os.environ['SHORTLIST_TUNNEL_ORIGIN'] = url
            stop_process(api_process)
            processes.remove(api_process)
            spawn('api', [sys.executable, '-m', 'service.local', 'api'])
        print('Verifying the public HTTPS connection…', flush=True)
        wait_ready(url, processes)
        (RUNTIME / 'connection.json').write_text(json.dumps({'api_url':url, 'local_url':local}, indent=2), encoding='utf-8')
        if not no_publish:
            deploy(url)
        print('\nLocal processing is online: ' + url, flush=True)
        print('Website: https://shortlist-shorts.vercel.app', flush=True)
        print('Keep this window open and your PC awake. Press Ctrl+C here to stop.', flush=True)
        print('Temporary tunnel addresses change on restart; this launcher redeploys the website each time.', flush=True)
        while True:
            if any(p.poll() is not None for p in processes):
                raise RuntimeError('A processing service stopped. Restart this launcher; see .local-services/*.log.')
            time.sleep(2)
    except KeyboardInterrupt:
        print('\nStopping local processing…', flush=True)
    finally:
        for process in reversed(processes):
            if process.poll() is None:
                stop_process(process)
        for process in processes:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        for output in files:
            output.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('command', nargs='?', choices=['run','api','worker','check'], default='run')
    parser.add_argument('--no-publish', action='store_true', help='Run the services without updating Vercel.')
    args = parser.parse_args()
    if args.command == 'run':
        supervise(args.no_publish)
    elif args.command == 'check':
        load_config();check_dependencies();print('Local processing dependencies are ready.')
    elif args.command == 'api':
        port = load_config()
        import uvicorn
        uvicorn.run('service.gateway:create_app', factory=True, host='127.0.0.1', port=port,
                    workers=1, access_log=False, proxy_headers=False)
    else:
        load_config()
        from service.worker import main as worker_main
        worker_main()


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print('Startup failed: ' + str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
