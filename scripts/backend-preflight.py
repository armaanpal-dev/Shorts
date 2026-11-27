"""Check the configured backend before replacing any running service."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from service.local import load_config
    load_config()
    import os
    from service.store import Store
    store = Store(os.environ['DATA_DIR'])
    print('BACKEND_DATABASE_READY', store.worker_online(), flush=True)
    import json
    with store.connect() as db:
        rows = db.execute('SELECT id,status,message,attempts,options FROM jobs ORDER BY created DESC LIMIT 5').fetchall()
    for row in rows:
        print('RECENT_JOB', json.dumps({'id':row['id'],'status':row['status'],'message':row['message'],
            'attempts':row['attempts'],'mode':json.loads(row['options']).get('mode')}), flush=True)
except Exception as exc:
    # Connection exceptions can contain credentials; log only the exception type.
    print('BACKEND_PREFLIGHT_FAILED', type(exc).__name__, flush=True)
    sys.exit(1)
