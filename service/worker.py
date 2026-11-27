import json
import logging
import os
import secrets
import shutil
import signal
import threading
import time

import engine
from service.store import Store, JobCancelled
from service.job_progress import Progress
from service import cloud_storage
from service import llm
from service.recommendations import analyze
from service.editorial import public_evidence

log = logging.getLogger('shortlist.worker')


def cleanup(store):
    cutoff = time.time() - max(1, int(os.getenv('RETENTION_HOURS', '24'))) * 3600
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        rows = db.execute("SELECT id FROM jobs WHERE status IN ('complete','failed','cancelled') AND updated<?", (cutoff,)).fetchall()
        remove_local=[]
        for row in rows:
            cloud=db.execute('SELECT local_cleaned,updated FROM project_storage WHERE job=?',(row['id'],)).fetchone()
            if cloud:
                if not cloud['local_cleaned'] and cloud['updated'] < cutoff:
                    remove_local.append(row)
                    db.execute('UPDATE project_storage SET local_cleaned=1 WHERE job=?',(row['id'],))
                continue
            remove_local.append(row)
            db.execute("UPDATE jobs SET status='expired',message='This project has expired',result=NULL WHERE id=?", (row['id'],))
        # Keep admission records for at least 48h so retention never resets daily quotas.
        db.execute("DELETE FROM jobs WHERE status='expired' AND created<?", (time.time()-max(172800,int(os.getenv('RETENTION_HOURS','24'))*3600),))
        db.execute('DELETE FROM heartbeat WHERE updated<?', (time.time()-3600,))
    for row in remove_local:
        target=(store.root/row['id']).resolve()
        if target!=store.root and target.is_relative_to(store.root):
            shutil.rmtree(target,ignore_errors=True)


def process(store, job, owner):
    tracker=Progress(store,job['id'],owner)
    tracker.total=3 if json.loads(job['options']).get('mode')=='recommend' else 6 if cloud_storage.configured() else 5
    tracker.check(force=True)
    with engine.processing_control(tracker):
        return _process(store,job,owner,tracker)


def _process(store,job,owner,tracker):
    options = json.loads(job['options'])
    folder = store.root / job['id']
    folder.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(store.root).free < int(os.getenv('MIN_FREE_DISK_MB','2048'))*1024*1024:
        raise ValueError('The processing service is low on disk space. Please try again later.')
    def progress(message):
        tracker.message_update(message)
    analysis_only = options.get('mode') == 'recommend'
    deep_review = bool(options.get('ai_research') and not options.get('recommended_moments'))
    tracker.set(0,0,'Downloading audio for analysis…' if analysis_only and not deep_review else 'Downloading the source video…',force=True)
    speech = os.getenv('SPEECH_PROVIDER', 'Local')
    writing = os.getenv('WRITING_PROVIDER', 'Local draft')
    key = os.getenv('GROQ_API_KEY', '')
    source, info = engine.download(options['url'], folder, progress,
        max_duration=int(os.getenv('MAX_VIDEO_MINUTES', '30'))*60,
        max_bytes=int(os.getenv('MAX_DOWNLOAD_MB','500'))*1024*1024,
        audio_only=analysis_only and not deep_review)
    tracker.set(0,100,force=True);tracker.duration=info.get('duration') or 0
    tracker.set(1,0,'Extracting speech audio…',force=True)
    segments = engine.transcribe(source, folder, speech, key, os.getenv('WHISPER_MODEL','base'), progress)
    tracker.set(1,100,force=True)
    tracker.set(2,0,'Selecting standalone spoken moments…',force=True)
    context = {}
    if deep_review:
        if options.get('channel_id'):
            with store.connect() as db:
                account=db.execute('SELECT profile FROM channel_accounts WHERE channel=?',(options['channel_id'],)).fetchone()
                research=db.execute('SELECT result FROM channel_research_cache WHERE channel=? ORDER BY created DESC LIMIT 1',(options['channel_id'],)).fetchone()
            context['channel']=json.loads(account[0]) if account else {}
            if research:
                data=json.loads(research[0]);context['strategy']=data.get('strategy',{})
                context['source_recommendation']=next((v for v in data.get('recommendations',[]) if v.get('url')==options['url']),None)
                context['performance']={'status':'available', 'checked_at':data.get('checked_at'),
                    'basis':'Observed channel results; comparisons are descriptive, not causal predictions.',
                    'recent_uploads':data.get('recent_uploads',[])[:12], 'analytics':data.get('analytics',{'status':'unavailable'})}
        from service.editorial import prepare
        context=prepare(source,info.get('duration') or max((s['end'] for s in segments),default=0),info['title'],context,progress,transcript=segments)
    if options.get('mode')=='recommend':
        progress('Reviewing the full transcript for recommended Shorts…')
        recommendation=analyze(segments,info['title'],options['min_seconds'],options['max_seconds'],deep_review,context)
        tracker.set(2,100,force=True)
        source.unlink(missing_ok=True)
        (folder/'audio.wav').unlink(missing_ok=True)
        shutil.rmtree(folder/'audio_chunks',ignore_errors=True)
        return {'kind':'recommendations','source':info,'clips':[],'selection_settings':{'min_seconds':options['min_seconds'],'max_seconds':options['max_seconds']},**recommendation}
    clips = engine.select_clips(segments, info['title'], options['count'], options['min_seconds'], options['max_seconds'])
    if options.get('recommended_moments'):
        from difflib import SequenceMatcher
        clips=options['recommended_moments']
        for clip in clips:
            current=' '.join(s['text'] for s in segments if min(s['end'],clip['end'])>max(s['start'],clip['start']))
            if clip['end']>max(s['end'] for s in segments)+1 or SequenceMatcher(None,current.lower(),clip['text'].lower()).ratio()<0.6:
                raise ValueError('The source transcript changed since analysis. Analyze the video again before creating these recommendations.')
    warnings = []
    if options.get('ai_research') and not options.get('recommended_moments'):
        progress('Researching transcript moments and channel fit with AI…')
        try:
            clips=llm.research_clips(segments,info['title'],options['count'],options['min_seconds'],options['max_seconds'],context)
        except llm.AIError:
            warnings.append('AI editorial analysis was unavailable. These clips use transcript-based selection and local drafts; review them before publishing.')
    tracker.set(2,100,force=True)
    tracker.set(3,0,'Preparing titles and captions…',force=True)
    for i, clip in enumerate(clips):
        if writing != 'Local draft' and not clip.get('analysis',{}).get('title_options'):
            progress(f'Writing titles and captions for Short {i+1}/{len(clips)}…')
            try:
                clip['metadata'] = engine.improve_metadata(clip, info['title'], writing, os.getenv('GEMINI_API_KEY', '') if writing == 'Gemini' else key,
                    os.getenv('GEMINI_MODEL', 'gemini-3.8-flash') if writing == 'Gemini' else os.getenv('TEXT_MODEL', 'llama-3.3-70b-versatile' if writing == 'Groq' else 'qwen3:8b'))
            except Exception:
                log.exception('AI writing unavailable for %s clip %s',job['id'],i)
                warnings.append(f'Short {i+1} uses an extractive draft because AI writing was unavailable.')
        clip['score'] = engine.score(clip['text'], clip['metadata'], clip['end']-clip['start'])
        tracker.set(3,100*(i+1)/len(clips),force=True)
    tracker.clip_count=len(clips);tracker.media_kind='render'
    for i,clip in enumerate(clips):
        tracker.clip_index=i;tracker.clip_duration=clip['end']-clip['start']
        tracker.set(4,100*i/len(clips),f'Rendering Short {i+1}/{len(clips)} in vertical format…',force=True)
        clip_dir = folder / f'short-{i+1}'
        engine.render(source, clip_dir, clip, segments, options['layout'], options['burn'])
        engine.save_package(clip_dir, clip, info)
        tracker.set(4,100*(i+1)/len(clips),force=True)
    cloud=cloud_storage.configured()
    if cloud:
        tracker.set(5,0,'Preparing cloud storage…',force=True)
        cloud_storage.Storage().ensure_bucket()
        completed_files=[0]
        total_files=sum((folder/f'short-{i+1}'/name).is_file() for i in range(len(clips)) for name in cloud_storage.FILES)
        def saved_file():
            completed_files[0]+=1
            tracker.set(5,min(99,100*completed_files[0]/max(1,total_files)),force=True)
        for i in range(len(clips)):
            cloud_storage.upload_clip(store,job['id'],i,progress,completed=saved_file)
        tracker.set(5,100,force=True)
    tracker.check(force=True)
    # Hosted jobs cannot re-render the source. Keep only the downloadable outputs.
    source.unlink(missing_ok=True)
    (folder / 'audio.wav').unlink(missing_ok=True)
    shutil.rmtree(folder / 'audio_chunks', ignore_errors=True)
    return {'source': info, 'clips': clips, 'warnings': warnings, 'storage':'supabase' if cloud else 'local',
            'evidence':public_evidence(context,0,info.get('duration') or max((s['end'] for s in segments),default=0)) if deep_review else None,
            'expires_after_hours': None if cloud else int(os.getenv('RETENTION_HOURS','24'))}


def main():
    logging.basicConfig(level=logging.INFO)
    speech = os.getenv('SPEECH_PROVIDER','Local')
    writing = os.getenv('WRITING_PROVIDER','Local draft')
    if speech not in ('Local','Groq') or writing not in ('Local draft','Groq','Gemini','Ollama'):
        raise SystemExit('Invalid SPEECH_PROVIDER or WRITING_PROVIDER.')
    if (speech == 'Groq' or writing == 'Groq') and not os.getenv('GROQ_API_KEY'):
        raise SystemExit('GROQ_API_KEY is required for the configured provider.')
    if writing == 'Gemini' and not os.getenv('GEMINI_API_KEY', '').strip():
        raise SystemExit('GEMINI_API_KEY is required for Gemini writing.')
    store = Store(os.getenv('DATA_DIR','data'))
    owner = secrets.token_hex(16)
    stop = threading.Event()
    current = {'id': None}
    def heartbeat():
        while not stop.is_set():
            try:
                store.beat(owner, current['id'])
            except Exception:
                log.exception('Heartbeat failed')
            stop.wait(20)
    def shutdown(*_):
        stop.set()
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    store.beat(owner)
    threading.Thread(target=heartbeat, daemon=True).start()
    log.info('Worker ready')
    try:
        while not stop.is_set():
            try:
                cleanup(store)
                job = store.claim(owner)
            except Exception:
                log.exception('Queue temporarily unavailable; retrying in 10 seconds')
                stop.wait(10)
                continue
            if not job:
                stop.wait(3)
                continue
            current['id'] = job['id']
            store.beat(owner, job['id'])
            try:
                result = process(store, job, owner)
                store.finish(job['id'], owner, result=result)
            except JobCancelled:
                store.finish(job['id'],owner,error='Stopped at your request.')
            except Exception as exc:
                log.exception('Job %s failed', job['id'])
                message = (str(exc) if isinstance(exc, ValueError) else
                    'Processing failed. The video may be unavailable, too large, or blocked by YouTube. Try another public spoken video.')
                if 'free API quota' in str(exc):
                    message = 'The AI service quota was reached. Please try again later.'
                store.finish(job['id'], owner, error=message)
            finally:
                current['id'] = None
    finally:
        stop.set()
        with store.connect() as db:
            db.execute('DELETE FROM heartbeat WHERE name=?', (owner,))


if __name__ == '__main__':
    main()
