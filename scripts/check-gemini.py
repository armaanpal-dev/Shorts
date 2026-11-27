"""Compare Gemini models without logging keys, prompts or response text."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    import httpx
    from service.local import load_config
    from service.studio_runtime import configure
    load_config(); configure()
    from studio import ai
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', default='artifacts/gemini-local-check.json')
    args = parser.parse_args()
    models = list(dict.fromkeys([ai.models()[0], 'gemini-3.5-flash-lite']))
    def check(model):
        start = time.monotonic()
        body = {'contents':[{'parts':[{'text':'Return JSON {"ok":true}.'}]}],
                'generationConfig':{'responseMimeType':'application/json','maxOutputTokens':512,
                                    'thinkingConfig':{'thinkingLevel':'low'}}}
        try:
            response = httpx.post(ai.base_url()+'/'+model+':generateContent',
                headers={'x-goog-api-key':ai.key()}, json=body, timeout=httpx.Timeout(30,connect=10))
            data = response.json()
            candidate = (data.get('candidates') or [{}])[0]
            result = {'model':model,'http_status':response.status_code,
                      'provider_status':data.get('error',{}).get('status'),
                      'finish_reason':candidate.get('finishReason'),
                      'has_output':bool(candidate.get('content',{}).get('parts'))}
        except (httpx.HTTPError, ValueError) as error:
            result = {'model':model,'error':type(error).__name__}
        result['seconds'] = round(time.monotonic()-start,2)
        return result
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(check, models))
    output = {'network':'processing PC','checks':results}
    (ROOT/args.output).write_text(json.dumps(output,indent=2),encoding='utf-8')
    print(json.dumps(output,indent=2))


if __name__ == '__main__':
    main()
