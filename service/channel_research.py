"""Channel-specific research from verified YouTube records and bounded LLM analysis."""
import json
import os
import re
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone,timedelta

import requests
from service import llm
from service.store import LimitError

SLOTS=threading.BoundedSemaphore(2)


def number(value):
    try:
        n=int(value)
        return n if 0<=n<2**63 else None
    except (ValueError,TypeError): return None


def seconds(value):
    match=re.fullmatch(r'PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?',value or '')
    return int(float(match[1] or 0)*3600+float(match[2] or 0)*60+float(match[3] or 0)) if match else 0


def video_data(item, owner):
    video_id=item.get('id','')
    snippet=item.get('snippet',{})
    if not re.fullmatch(r'[A-Za-z0-9_-]{11}',video_id) or item.get('status',{}).get('privacyStatus')!='public' or snippet.get('liveBroadcastContent','none')!='none': return None
    published=snippet.get('publishedAt')
    try: age=max(0,(time.time()-datetime.fromisoformat(published.replace('Z','+00:00')).timestamp())/86400)
    except (AttributeError,ValueError,TypeError): age=None
    stats=item.get('statistics',{})
    views=number(stats.get('viewCount'))
    return {'video_id':video_id,'url':'https://www.youtube.com/watch?v='+video_id,'title':snippet.get('title','')[:180],
        'channel':snippet.get('channelTitle','')[:100],'channel_id':snippet.get('channelId'),
        'description':snippet.get('description','')[:500],'published':published,'views':views,'likes':number(stats.get('likeCount')),
        'comments':number(stats.get('commentCount')),'duration_seconds':seconds(item.get('contentDetails',{}).get('duration')),
        'views_per_day':round(views/max(age,1)) if views is not None and age is not None else None,
        'thumbnail':'https://i.ytimg.com/vi/'+video_id+'/hqdefault.jpg','license':item.get('status',{}).get('license','unknown'),
        'own_channel':snippet.get('channelId')==owner,'observed_at':time.time()}


class Research:
    def __init__(self, store):
        self.store=store

    def start(self, connection, focus='', refresh=False):
        channel=connection['channel']['id'];focus=focus.strip()
        if not isinstance(refresh,bool): raise ValueError('Invalid research refresh request.')
        with self.store.connect() as db:
            cached=db.execute('SELECT created,result FROM channel_research_cache WHERE channel=? AND focus=?',(channel,focus)).fetchone()
        if cached and cached['created']>time.time()-21600 and not refresh:
            return {'status':'complete','result':json.loads(cached['result']),'cached':True}
        if not llm.available(): raise llm.AIError('AI research is not enabled by the studio owner yet. You can still research niches and create Shorts without it.')
        if not SLOTS.acquire(blocking=False): raise LimitError('Two channel analyses are already running. Try again shortly.')
        started=False
        try:
            now=time.time()
            with self.store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                pending=db.execute("SELECT id FROM channel_research_tasks WHERE channel=? AND status='processing' AND updated>? ORDER BY created DESC LIMIT 1",(channel,now-600)).fetchone()
                if pending: return {'status':'processing','task_id':pending['id']}
                global_count=db.execute('SELECT COUNT(*) FROM channel_research_tasks WHERE created>?',(now-86400,)).fetchone()[0]+db.execute('SELECT COUNT(*) FROM niche_ai_requests WHERE created>?',(now-86400,)).fetchone()[0]
                own_count=db.execute('SELECT COUNT(*) FROM channel_research_tasks WHERE channel=? AND created>?',(channel,now-86400)).fetchone()[0]
                if global_count>=int(os.getenv('AI_RESEARCH_DAILY_LIMIT','20')) or own_count>=int(os.getenv('AI_RESEARCH_CHANNEL_LIMIT','8')):
                    raise LimitError('The daily AI research limit has been reached. Saved research remains available.')
                task=secrets.token_hex(16)
                db.execute('INSERT INTO channel_research_tasks VALUES(?,?,?,?,?,?,?,?)',(task,channel,focus,now,now,'processing','Reading your public channel history…',None))
            threading.Thread(target=self.run,args=(task,connection,focus,refresh),daemon=True).start()
            started=True
            return {'status':'processing','task_id':task}
        finally:
            if not started: SLOTS.release()

    def status(self, channel, task):
        with self.store.connect() as db:
            row=db.execute('SELECT * FROM channel_research_tasks WHERE id=? AND channel=?',(task,channel)).fetchone()
        if not row: return None
        if row['status']=='processing' and row['updated']<time.time()-600:
            return {'status':'failed','message':'This analysis was interrupted. Retry to start a new one.'}
        return {'status':row['status'],'message':row['message'],'result':json.loads(row['result']) if row['result'] else None}

    def progress(self, task, message):
        with self.store.connect() as db:
            db.execute('UPDATE channel_research_tasks SET message=?,updated=? WHERE id=?',(message,time.time(),task))

    def youtube(self, connection, endpoint, **params):
        try:
            response=requests.get('https://www.googleapis.com/youtube/v3/'+endpoint,params=params,headers={'Authorization':'Bearer '+connection['access_token']},timeout=15)
            if response.status_code==401: raise llm.AIError('Your Google authorization expired. Reconnect your channel to research it.')
            if response.status_code==403: raise llm.AIError('YouTube denied research access. Check API permissions or the project’s daily quota.')
            if not response.ok: raise llm.AIError('YouTube could not return research data. Try again later.')
            data=response.json()
            if not isinstance(data,dict): raise ValueError()
            return data
        except (requests.RequestException,ValueError) as error:
            if isinstance(error,llm.AIError): raise
            raise llm.AIError('Could not reach YouTube research data. Try again later.') from None

    def videos(self, connection, ids):
        ids=list(dict.fromkeys(i for i in ids if isinstance(i,str) and re.fullmatch(r'[A-Za-z0-9_-]{11}',i)))[:50]
        if not ids: return []
        data=self.youtube(connection,'videos',part='snippet,statistics,contentDetails,status',id=','.join(ids))
        return [value for item in data.get('items',[]) if (value:=video_data(item,connection['channel']['id']))]

    def context(self, connection):
        channel=connection['channel']
        data=self.youtube(connection,'channels',part='snippet,statistics,contentDetails',id=channel['id'])
        item=next((item for item in data.get('items',[]) if item.get('id')==channel['id']),None)
        if not item: raise llm.AIError('This connected channel could not be found.')
        snippet=item.get('snippet',{})
        playlist=item.get('contentDetails',{}).get('relatedPlaylists',{}).get('uploads')
        ids=[]
        if playlist:
            uploads=self.youtube(connection,'playlistItems',part='contentDetails',playlistId=playlist,maxResults=12)
            ids=[row.get('contentDetails',{}).get('videoId') for row in uploads.get('items',[])]
        with self.store.connect() as db:
            ids += [row[0] for row in db.execute("SELECT video_id FROM youtube_uploads WHERE channel=? AND status='complete' ORDER BY updated DESC LIMIT 20",(channel['id'],)) if row[0]]
        recent=self.videos(connection,ids)
        return {**channel,'description':snippet.get('description',channel.get('description',''))[:1500],
                'country':snippet.get('country'),'language':snippet.get('defaultLanguage')},recent

    def observe(self, channel, videos):
        now=time.time()
        with self.store.connect() as db:
            for video in videos:
                if video['views'] is None: continue
                previous=db.execute('SELECT observed,views FROM video_observations WHERE channel=? AND video_id=? AND observed<=? ORDER BY observed DESC LIMIT 1',(channel,video['video_id'],now-3600)).fetchone()
                if previous and video['views']>=previous['views']:
                    hours=(now-previous['observed'])/3600
                    video['observed_views_per_hour']=round((video['views']-previous['views'])/hours)
                    video['observation_hours']=round(hours,1)
                db.execute('INSERT INTO video_observations VALUES(?,?,?,?,?,?) ON CONFLICT DO NOTHING',
                    (channel,video['video_id'],video['observed_at'],video['views'],video['likes'],video['comments']))
            db.execute('DELETE FROM video_observations WHERE observed<?',(now-90*86400,))

    def run(self, task, connection, focus, refresh):
        try:
            channel,recent=self.context(connection)
            if not focus and len(channel.get('description','').strip())<20 and not recent:
                raise llm.AIError('Tell us your channel’s topic or audience in the focus field so the research has a useful starting point.')
            self.observe(channel['id'],recent)
            from service.analytics import snapshot
            analytics=snapshot(connection['access_token'],connection['channel'].get('analytics_enabled',False),
                               [v['video_id'] for v in recent if v.get('own_channel')])
            self.progress(task,'Drafting a channel strategy from your public uploads…')
            plan=llm.channel_plan({**channel,'performance_feedback':analytics},recent,focus)
            self.progress(task,'Checking YouTube for source videos that fit your channel…')
            with self.store.connect() as db:
                excluded={row[0] for row in db.execute('SELECT video_id FROM recommended_videos WHERE channel=? ORDER BY updated DESC LIMIT 50',(channel['id'],))} if refresh else set()
            published_after=(datetime.now(timezone.utc)-timedelta(days=90)).isoformat().replace('+00:00','Z')
            def search(query):
                params={'part':'snippet','q':query,'type':'video','videoDuration':'medium','maxResults':15,'order':'relevance','publishedAfter':published_after,'safeSearch':'moderate'}
                country=channel.get('country')
                if isinstance(country,str) and re.fullmatch(r'[A-Z]{2}',country): params['regionCode']=country
                return self.youtube(connection,'search',**params)
            with ThreadPoolExecutor(max_workers=3) as pool:
                batches=list(pool.map(search,plan['search_queries'][:3]))
            ids=[item.get('id',{}).get('videoId') for batch in batches for item in batch.get('items',[])]
            found={video['video_id']:video for video in recent+self.videos(connection,ids)}
            candidates=[v for v in found.values() if 120<=v['duration_seconds']<=900 and v['video_id'] not in excluded]
            candidates.sort(key=lambda v:(v['own_channel'],v['views_per_day'] or 0,v['views'] or 0),reverse=True)
            candidates=candidates[:24]
            self.observe(channel['id'],candidates)
            self.progress(task,'Comparing channel fit, observed evidence and possible Short angles…')
            recommendations=llm.rank_videos(channel,plan,candidates) if candidates else []
            result={'channel':channel,'strategy':plan,'recommendations':recommendations,'recent_uploads':recent,'analytics':analytics,
                'checked_at':time.time(),'provider':llm.provider_name(),'model':llm.model_name(),
                'method':'YouTube Data API observations plus AI editorial hypotheses. Average views/day is a lifetime average; growth is shown only when separate observations exist. Virality is not guaranteed.'}
            with self.store.connect() as db:
                for video in recommendations:
                    db.execute('INSERT INTO recommended_videos VALUES(?,?,?) ON CONFLICT(channel,video_id) DO UPDATE SET updated=excluded.updated',(channel['id'],video['video_id'],time.time()))
                db.execute('INSERT INTO channel_research_cache VALUES(?,?,?,?) ON CONFLICT(channel,focus) DO UPDATE SET created=excluded.created,result=excluded.result',(channel['id'],focus,time.time(),json.dumps(result)))
                db.execute("UPDATE channel_research_tasks SET status='complete',message='Your research is ready.',result=?,updated=? WHERE id=?",(json.dumps(result),time.time(),task))
        except Exception as error:
            message=str(error) if isinstance(error,(llm.AIError,LimitError)) else 'Channel research could not finish. Try again later.'
            with self.store.connect() as db:
                db.execute("UPDATE channel_research_tasks SET status='failed',message=?,updated=? WHERE id=?",(message,time.time(),task))
        finally:
            SLOTS.release()
