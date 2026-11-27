"""Shared Gemini JSON transport: bounded retries, safe errors and per-model backoff.

Used by studio selection, Shortlist research and metadata writing. Credentials,
prompts and provider response bodies are never included in logs or exceptions.
"""
import hashlib
import json
import logging
import random
import re
import threading
import time

import httpx

BASE_URL = 'https://generativelanguage.googleapis.com/v1beta/models'
log = logging.getLogger('shortlist.gemini')
_lock = threading.Lock()
_failures = {}
COOLDOWN = 60
TOTAL_TIMEOUT = 45
ATTEMPTS = 2


class GeminiError(RuntimeError):
    def __init__(self, kind, message, *, status=None, retryable=False):
        super().__init__(message)
        self.kind, self.status, self.retryable = kind, status, retryable


def reset():
    """Explicit connection tests may try again before the cooldown expires."""
    with _lock:
        _failures.clear()


def generation_config(model, max_tokens=4096, schema=None, temperature=0.35):
    config = {'responseMimeType':'application/json', 'maxOutputTokens':max_tokens}
    # Bare OBJECT is JSON mode, not a complete response schema.
    if schema and (schema.get('properties') or schema.get('items')):
        config['responseSchema'] = schema
    if model.startswith(('gemini-3', 'gemini-4')):
        config['thinkingConfig'] = {'thinkingLevel':'low'}
    else:
        config['temperature'] = temperature
        if model.startswith('gemini-2.5-flash'):
            config['thinkingConfig'] = {'thinkingBudget':0}
    return config


def _http_error(status):
    if status in (401, 403):
        return GeminiError('authentication', 'Gemini refused this key or its permissions. Check the owner AI settings.', status=status)
    if status == 404:
        return GeminiError('model', 'The configured Gemini model is unavailable. Choose an available model in the owner AI settings.', status=status)
    if status == 429:
        return GeminiError('rate_limit', 'Gemini is rate limited or its quota is exhausted. Local clip selection remains available.', status=status, retryable=True)
    if status in (408, 500, 502, 503, 504):
        return GeminiError('unavailable', 'Gemini is temporarily unavailable. Local clip selection remains available.', status=status, retryable=True)
    return GeminiError('request', 'Gemini rejected the request configuration. Local clip selection remains available.', status=status)


def generate(key, model, prompt, *, system=None, schema=None, max_tokens=4096,
             base_url=BASE_URL, temperature=0.35, media_parts=None):
    if not isinstance(key, str) or not key.strip():
        raise GeminiError('authentication', 'Gemini is not configured by the studio owner yet.')
    if not re.fullmatch(r'[A-Za-z0-9._-]+', model):
        raise GeminiError('model', 'Invalid Gemini model name.')
    fingerprint = hashlib.sha256((base_url+'\0'+key+'\0'+model).encode()).digest()
    with _lock:
        previous = _failures.get(fingerprint)
        if previous and time.monotonic() < previous[0]:
            raise GeminiError('cooldown', 'Gemini is temporarily paused after a failed request. '+str(previous[1]), status=previous[1].status)
        _failures.pop(fingerprint, None)
    body = {'contents':[{'role':'user','parts':list(media_parts or []) + [{'text':prompt}]}],
            'generationConfig':generation_config(model, max_tokens, schema, temperature)}
    if system:
        body['systemInstruction'] = {'parts':[{'text':system}]}
    started = time.monotonic()
    error = None
    for attempt in range(ATTEMPTS):
        remaining = TOTAL_TIMEOUT - (time.monotonic()-started)
        if remaining <= 1:
            break
        retry_after = 0
        try:
            response = httpx.post(base_url.rstrip('/')+'/'+model+':generateContent',
                headers={'x-goog-api-key':key}, json=body,
                timeout=httpx.Timeout(min(20,remaining), connect=min(8,remaining)))
            if response.status_code != 200:
                error = _http_error(response.status_code)
                try:
                    retry_after = min(3, max(0, float(getattr(response,'headers',{}).get('Retry-After',0))))
                except (ValueError, TypeError):
                    pass
            else:
                if len(response.content) > 2_000_000:
                    raise ValueError('Oversized response')
                data = response.json()
                candidate = data['candidates'][0]
                if candidate.get('finishReason') != 'STOP':
                    raise ValueError('Incomplete or blocked response')
                value = json.loads(''.join(part.get('text','') for part in candidate['content']['parts'] if not part.get('thought')))
                expected = (schema or {}).get('type','').upper()
                if not isinstance(value, (dict,list)) or expected == 'OBJECT' and not isinstance(value,dict) or expected == 'ARRAY' and not isinstance(value,list):
                    raise ValueError('Wrong response type')
                usage = data.get('usageMetadata') or {}
                sent = int(usage.get('promptTokenCount') or 0)
                wrote = max(0,int(usage.get('totalTokenCount') or 0)-sent)
                with _lock:
                    _failures.pop(fingerprint,None)
                return value, sent, wrote
        except httpx.TimeoutException:
            error = GeminiError('timeout', 'Gemini did not respond before the timeout. Local clip selection remains available.', retryable=True)
        except httpx.RequestError:
            error = GeminiError('connection', 'The processing server could not reach Gemini. Local clip selection remains available.', retryable=True)
        except (ValueError, KeyError, IndexError, TypeError):
            error = GeminiError('response', 'Gemini returned an incomplete or invalid JSON answer. Local clip selection remains available.')
        log.warning('Gemini failed model=%s kind=%s http=%s attempt=%s elapsed=%.2fs',
                    model,error.kind,error.status,attempt+1,time.monotonic()-started)
        if not error.retryable or attempt+1 == ATTEMPTS:
            break
        delay = max(retry_after, 0.5*2**attempt+random.uniform(0,0.25))
        if time.monotonic()-started+delay+1 >= TOTAL_TIMEOUT:
            break
        time.sleep(delay)
    error = error or GeminiError('timeout','Gemini did not respond before the timeout. Local clip selection remains available.',retryable=True)
    with _lock:
        # Bound memory even when a caller changes model names repeatedly.
        now=time.monotonic()
        for item in list(_failures):
            if _failures[item][0] <= now:
                del _failures[item]
        if len(_failures) >= 256:
            _failures.pop(next(iter(_failures)))
        _failures[fingerprint] = (now+COOLDOWN,error)
    raise error from None
