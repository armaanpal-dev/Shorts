"""One ASGI origin for Shortlist research and the full creator studio.

Namespace adaptation is applied to browser assets and local response URLs only;
videos, uploads, OAuth payloads and third-party URLs pass through unchanged.
"""
from contextlib import asynccontextmanager
import os
import re

from starlette.applications import Starlette
from starlette.middleware.wsgi import WSGIMiddleware
from starlette.responses import RedirectResponse
from starlette.routing import Mount, Route

from service.studio_runtime import configure

PREFIX = '/studio'
ROOTS = r'app|api|media|oauth|auth|login|signup|reset|brand|assets|pub|admin|privacy|terms|acceptable-use|healthz|favicon\.ico|robots\.txt|sitemap\.xml'
LOCAL = re.compile(r'([\x22\x27\x60=\(])/(?=(?:' + ROOTS + r')(?:[/\x22\x27\x60?\s\)\x3c]|$))')
ESCAPED = re.compile(r'\\/(?=(?:app|api|media|oauth|auth|admin)\\/)')


def namespace(text, html=False):
    if html:
        research_url = os.getenv('SHORTLIST_WEB_URL', 'https://shortlist-shorts.vercel.app').rstrip('/') + '/#channel-planner'
        # This is an operator-controlled URL, still escape HTML delimiters.
        import html as html_module
        text = text.replace('{{SHORTLIST_RESEARCH_URL}}', html_module.escape(research_url, quote=True))
    text = LOCAL.sub(lambda m: m[1] + PREFIX + '/', text)
    text = ESCAPED.sub(r'\\/studio\\/', text)
    if html:
        text = text.replace('href="/"', 'href="/studio/"')
        text = text.replace('location.href = "/"', 'location.href = "/studio/"')
    return text


class StudioNamespace:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        scope = dict(scope)
        # Mount passes the full path in modern Starlette. The upstream gate needs
        # the unprefixed path, while PUBLIC_URL retains /studio for OAuth callbacks.
        if scope['path'].startswith(PREFIX + '/') or scope['path'] == PREFIX:
            scope['path'] = scope['path'][len(PREFIX):] or '/'
        scope['root_path'] = ''
        scope['raw_path'] = scope['path'].encode('utf-8')
        scope['headers'] = [(k, v) for k, v in scope['headers'] if k.lower() != b'accept-encoding']
        start, chunks, rewrite, html = None, [], False, False

        async def forward(message):
            nonlocal start, rewrite, html
            if message['type'] == 'http.response.start':
                start = dict(message)
                headers = []
                content_type = ''
                for key, value in message.get('headers', []):
                    if key.lower() == b'content-type':
                        content_type = value.decode('latin-1')
                    if key.lower() == b'location' and value.startswith(b'/') and not value.startswith((b'//', PREFIX.encode()+b'/')):
                        value = PREFIX.encode() + value
                    if key.lower() == b'set-cookie':
                        value = re.sub(rb'(?i)(path=)/', rb'\1/studio/', value)
                    headers.append((key, value))
                start['headers'] = headers
                html = 'text/html' in content_type
                rewrite = html or any(t in content_type for t in ('application/json', 'javascript', 'text/css'))
                if not rewrite:
                    await send(start)
            elif message['type'] == 'http.response.body' and rewrite:
                chunks.append(message.get('body', b''))
                if not message.get('more_body', False):
                    body = namespace(b''.join(chunks).decode('utf-8'), html).encode('utf-8')
                    start['headers'] = [(k, v) for k, v in start['headers'] if k.lower() not in (b'content-length', b'etag')]
                    start['headers'].append((b'content-length', str(len(body)).encode()))
                    await send(start)
                    await send({'type': 'http.response.body', 'body': body})
            else:
                await send(message)
        await self.app(scope, receive, forward)


def create_app():
    configure()
    from studio.server import app as studio
    from service.api import create_app as shortlist
    from service.workspace import install
    original = shortlist()
    install(studio, original.store)

    async def shortlist_theme():
        from starlette.responses import FileResponse
        from studio import config
        return FileResponse(config.ROOT / 'web' / 'shortlist.css', media_type='text/css')
    async def theme_route(request):
        return await shortlist_theme()
    # Before upstream's /assets/{name} catch-all.
    studio.router.routes.insert(0, Route('/assets/shortlist.css', theme_route))
    async def policy_route(request):
        page = 'privacy' if request.url.path.endswith('/privacy') else 'terms'
        return RedirectResponse(os.getenv('SHORTLIST_WEB_URL', 'https://shortlist-shorts.vercel.app').rstrip('/')+'/'+page, status_code=307)
    for path in ('/privacy','/terms','/acceptable-use'):
        studio.router.routes.insert(0, Route(path, policy_route))

    @asynccontextmanager
    async def lifespan(app):
        async with studio.router.lifespan_context(studio):
            yield

    async def studio_home(request):
        suffix = request.path_params.get('path', '').strip('/')
        route = 'projects' if suffix == 'videos' else suffix or 'create'
        query = '?' + request.url.query if request.url.query else ''
        return RedirectResponse('/' + query + '#' + route, status_code=307)

    return Starlette(routes=[Route('/studio', studio_home), Route('/studio/app', studio_home), Route('/studio/app/{path:path}', studio_home),
        Mount('/studio', app=StudioNamespace(studio)), Mount('/', app=WSGIMiddleware(original))], lifespan=lifespan)
