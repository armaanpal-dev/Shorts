"""Recover a specific interrupted analysis after the local worker has stopped."""
import json
from pathlib import Path
import re
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from service.local import load_config
from service.store import Store
import engine
import os

job_id, video_id = sys.argv[1:3]
if not re.fullmatch(r'[a-f0-9]{32}', job_id) or not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id):
    raise SystemExit('Invalid analysis recovery identifiers.')
load_config()
store = Store(os.environ['DATA_DIR'])
with store.connect() as db:
    row = db.execute('SELECT options,status FROM jobs WHERE id=?', (job_id,)).fetchone()
    if not row:
        raise SystemExit('The analysis project was not found.')
    options = json.loads(row['options'])
    if options.get('mode') != 'recommend' or engine.youtube_url(options['url']) != 'https://www.youtube.com/watch?v=' + video_id:
        raise SystemExit('The project does not match the requested video analysis.')
    if row['status'] in ('processing', 'failed'):
        db.execute("UPDATE jobs SET status='queued',owner=NULL,lease=NULL,attempts=0,updated=?,message=? WHERE id=? AND status IN ('processing','failed') AND result IS NULL",
                   (time.time(), 'Retrying analysis with the updated audio downloader', job_id))
        print('ANALYSIS_RECOVERY_QUEUED', job_id, flush=True)
    else:
        print('ANALYSIS_RECOVERY_UNCHANGED', row['status'], flush=True)
