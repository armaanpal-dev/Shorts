"""Upload a synthetic spoken source to an isolated guest workspace on the local service.

Uses configured providers and their normal quota. Run studio_media_smoke.py first
to prepare artifacts/studio-speaking.mp4. No social publishing is requested.
"""
import json
from pathlib import Path
import sys
import time

import httpx

ROOT=Path(__file__).resolve().parents[1]
connection=ROOT/'.local-services'/'connection.json'
base=sys.argv[1] if len(sys.argv)>1 else json.loads(connection.read_text())['api_url'] if connection.is_file() else 'http://127.0.0.1:8080'
source=ROOT/'artifacts'/'studio-speaking.mp4'
assert source.is_file(), 'Prepare the synthetic speaking video first.'
with httpx.Client(base_url=base,headers={'Origin':base},timeout=30) as client:
    status=client.get('/studio/api/status')
    status.raise_for_status()
    assert status.json()['user']['guest'], 'Use a fresh guest workspace for this check.'
    with source.open('rb') as file:
        response=client.post('/studio/api/upload',files={'file':('Editorial integration test.mp4',file,'video/mp4')},
            data={'options':json.dumps({'max_clips':1,'min_len':10,'max_len':25,'style':'clean','layout':'blur','deep_review':True})})
    response.raise_for_status()
    job=response.json()
    assert job['options']['deep_review'] is True
    print(json.dumps({'job':job['id'],'status':job['status']}),flush=True)
    deadline=time.monotonic()+300
    previous=None
    while time.monotonic()<deadline:
        response=client.get('/studio/api/jobs/'+job['id'])
        response.raise_for_status();job=response.json()
        stage=job.get('stage')
        if stage!=previous:
            print(json.dumps({'stage':stage,'status':job['status']}),flush=True);previous=stage
        if job['status'] in ('done','error'):
            break
        time.sleep(3)
    assert job['status']=='done', {'status':job['status'],'error':job.get('error')}
    assert job['clips'], 'No clip was produced from the synthetic speech.'
    assert job.get('review_evidence'), 'The real job did not execute the evidence review stage.'
    clip=job['clips'][0]
    assert clip['status']=='done', clip.get('error')
    assert clip.get('analysis',{}).get('evidence'), 'No source evidence was attached to the clip.'
    package=client.get('/studio/api/jobs/'+job['id']+'/clips/'+clip['id']+'/package')
    package.raise_for_status()
    import io,zipfile
    with zipfile.ZipFile(io.BytesIO(package.content)) as archive:
        metadata=json.loads(archive.read('metadata.json'))
        assert metadata.get('analysis',{}).get('evidence')
    report={'passed':True,'job':job['id'],'clips':len(job['clips']),
            'video_status':clip['analysis']['evidence']['video']['status'],
            'research_status':clip['analysis']['evidence']['research_status'],
            'title_alternatives':len(clip['analysis'].get('title_options',[])),
            'publishing_kit_evidence':True}
    (ROOT/'artifacts'/'editorial-pipeline-smoke.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report),flush=True)
    cleanup=client.delete('/studio/api/jobs/'+job['id'])
    cleanup.raise_for_status()
