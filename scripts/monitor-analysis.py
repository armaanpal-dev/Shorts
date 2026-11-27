"""Read a single analysis job's measured progress without exposing media grants."""
import json
import os
from pathlib import Path
import re
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from service.local import load_config
from service.store import Store

job = sys.argv[1]
if not re.fullmatch(r'[a-f0-9]{32}', job):
    raise SystemExit('Invalid project identifier.')
load_config()
store = Store(os.environ['DATA_DIR'])
last = None
for _ in range(60):
    with store.connect() as db:
        row = db.execute('''SELECT j.status,j.message,j.result,p.data FROM jobs j
            LEFT JOIN job_progress p ON p.job=j.id WHERE j.id=?''', (job,)).fetchone()
    if not row:
        raise SystemExit('Project not found.')
    state = {'status':row['status'], 'message':row['message'], 'progress':json.loads(row['data']) if row['data'] else None}
    if row['status'] == 'complete':
        result = json.loads(row['result'])
        state.update(recommended_count=result.get('recommended_count'), transcript_end=result.get('transcript_end_seconds'))
    encoded = json.dumps(state)
    if encoded != last:
        print(encoded, flush=True)
        last = encoded
    if row['status'] in ('complete', 'failed', 'cancelled', 'expired'):
        break
    time.sleep(5)
