"""Grounded Gemini web research (google_search tool). Free text plus sources."""
import httpx

BASE_URL = 'https://generativelanguage.googleapis.com/v1beta/models'
TOKENS_PER_CALL = 6000
MAX_SOURCES = 20


class GroundedError(RuntimeError):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


def estimate_tokens(calls):
    return int(calls) * TOKENS_PER_CALL


def search(prompt, *, key, model, base_url=None):
    url = (base_url or BASE_URL).rstrip('/') + '/' + model + ':generateContent'
    body = {'contents': [{'role': 'user', 'parts': [{'text': prompt}]}],
            'tools': [{'google_search': {}}]}
    try:
        response = httpx.post(url, headers={'x-goog-api-key': key}, json=body, timeout=60)
    except httpx.HTTPError:
        raise GroundedError('network', 'Could not reach Gemini for web research.') from None
    status = response.status_code
    if status in (401, 403):
        raise GroundedError('auth', 'Gemini refused this key or its permissions.')
    if status == 429:
        raise GroundedError('quota', 'Gemini is rate limited or its quota is exhausted.')
    if status != 200:
        raise GroundedError('network', 'Gemini web research failed (HTTP %s).' % status)
    try:
        data = response.json()
        candidate = data['candidates'][0]
        text = ''.join(p.get('text', '') for p in candidate['content']['parts']
                       if not p.get('thought')).strip()
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise GroundedError('empty', 'Gemini returned no research text.') from None
    if not text:
        raise GroundedError('empty', 'Gemini returned no research text.')
    sources, seen = [], set()
    chunks = (candidate.get('groundingMetadata') or {}).get('groundingChunks') or []
    for chunk in chunks:
        web = chunk.get('web') or {}
        uri = web.get('uri')
        if not isinstance(uri, str) or not uri.startswith('https://') or uri in seen:
            continue
        seen.add(uri)
        sources.append({'title': str(web.get('title') or '')[:180], 'url': uri})
        if len(sources) >= MAX_SOURCES:
            break
    try:
        tokens = int((data.get('usageMetadata') or {}).get('totalTokenCount') or 0)
    except (ValueError, TypeError):
        tokens = 0
    return {'text': text, 'sources': sources, 'tokens': tokens}
