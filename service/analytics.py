"""Read authorized channel results; never infer private analytics from public views."""
from datetime import datetime, timedelta, timezone
import math
import re

import requests

SCOPE = 'https://www.googleapis.com/auth/yt-analytics.readonly'


def snapshot(token, enabled=False, video_ids=None):
    checked = datetime.now(timezone.utc)
    result = {'status':'unavailable', 'checked_at':checked.isoformat(timespec='seconds'), 'videos':[], 'retention':[],
              'basis':'Observed YouTube Analytics results for the authorized channel over the last 90 days. Correlations are not proof of what caused performance.'}
    if not enabled:
        result['message'] = 'Reconnect YouTube and grant optional analytics access to use watch-time and retention feedback.'
        return result
    params = {'ids':'channel==MINE', 'startDate':(checked-timedelta(days=90)).date().isoformat(),
              'endDate':(checked-timedelta(days=1)).date().isoformat(), 'dimensions':'video',
              'metrics':'views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,likes,comments,shares',
              'sort':'-views','maxResults':20}
    allowed_ids = {v for v in (video_ids or []) if isinstance(v,str) and re.fullmatch(r'[A-Za-z0-9_-]{11}',v)}
    if allowed_ids:
        params['filters'] = 'video=='+','.join(sorted(allowed_ids)[:50])
    headers = {'Authorization':'Bearer '+token}
    try:
        response = requests.get('https://youtubeanalytics.googleapis.com/v2/reports', params=params, headers=headers, timeout=12)
        response.raise_for_status()
        data = response.json()
        names = [h.get('name') for h in data.get('columnHeaders',[])]
        metrics = params['metrics'].split(',')
        if 'video' not in names or any(k not in names for k in metrics):
            raise ValueError('Invalid analytics columns')
        for row in data.get('rows',[])[:20]:
            if not isinstance(row,list) or len(row)!=len(names):
                continue
            item = dict(zip(names,row))
            if not isinstance(item['video'],str) or not re.fullmatch(r'[A-Za-z0-9_-]{11}',item['video']):
                continue
            if allowed_ids and item['video'] not in allowed_ids:
                continue
            if any(type(item[k]) not in (int,float) or not math.isfinite(item[k]) or item[k]<0 for k in metrics):
                continue
            result['videos'].append({k:item[k] for k in ['video']+metrics})
        result['status']='available' if result['videos'] else 'empty'
        # Retention is queried separately because its dimensions differ from video reports.
        for video in result['videos'][:3]:
            curve_params = {k:v for k,v in params.items() if k not in ('sort','maxResults','dimensions','metrics','filters')}
            curve_params.update(dimensions='elapsedVideoTimeRatio', metrics='audienceWatchRatio',filters='video=='+video['video'])
            try:
                curve = requests.get('https://youtubeanalytics.googleapis.com/v2/reports',params=curve_params,headers=headers,timeout=8)
                curve.raise_for_status()
                body=curve.json()
                columns=[h.get('name') for h in body.get('columnHeaders',[])]
                if columns!=['elapsedVideoTimeRatio','audienceWatchRatio']:
                    continue
                points=[r for r in body.get('rows',[])[:200] if isinstance(r,list) and len(r)==2 and
                        all(type(v) in (int,float) and math.isfinite(v) for v in r) and 0<=r[0]<=1 and r[1]>=0]
                if points:
                    result['retention'].append({'video':video['video'],'points':points})
            except (requests.RequestException,ValueError,TypeError,AttributeError):
                continue
        if not result['retention']:
            result['retention_note']='Retention curves were not returned; aggregate watch metrics may still be available.'
    except (requests.RequestException,ValueError,TypeError,AttributeError,KeyError):
        result['message']='YouTube Analytics was unavailable. Check permissions and API setup; public channel observations remain usable.'
    return result
