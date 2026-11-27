"""YouTube viral scan: find fast-growing videos for a query. Never downloads media."""
import datetime
import os
import re
import time

import requests

SHORT_MAX_SECONDS = 180
API = 'https://www.googleapis.com/youtube/v3/'


def _date(value):
    """Accept YYYYMMDD or ISO-8601; return (YYYY-MM-DD, epoch) or (None, None)."""
    if not value:
        return None, None
    try:
        s = str(value)
        if re.fullmatch(r'\d{8}', s):
            d = datetime.datetime.strptime(s, '%Y%m%d').replace(tzinfo=datetime.timezone.utc)
        else:
            d = datetime.datetime.fromisoformat(s.replace('Z', '+00:00'))
            if d.tzinfo is None:
                d = d.replace(tzinfo=datetime.timezone.utc)
        return d.strftime('%Y-%m-%d'), d.timestamp()
    except (ValueError, TypeError):
        return None, None


def _iso_duration(value):
    m = re.fullmatch(r'P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?', value or '')
    if not m:
        return 0
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def _item(video_id, title, channel, channel_url, views, duration, date, now):
    upload, ts = _date(date)
    vpd = None
    if ts is not None:
        vpd = round(views / max((now - ts) / 86400, 1.0), 2)
    return {'video_id': video_id, 'checked_at': datetime.datetime.fromtimestamp(now, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), 'title': title or '', 'url': 'https://www.youtube.com/watch?v=' + video_id,
            'channel': channel or '', 'channel_url': channel_url or '', 'views': views, 'duration': duration,
            'upload_date': upload, 'views_per_day': vpd, 'is_short': 0 < duration <= SHORT_MAX_SECONDS}


def _ytdlp(query, limit, now):
    import yt_dlp
    opts = {'extract_flat': 'in_playlist', 'quiet': True, 'no_warnings': True, 'skip_download': True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f'ytsearch{limit}:{query}', download=False)
    out = []
    for e in (info or {}).get('entries') or []:
        if not e or not e.get('id'):
            continue
        date = e.get('upload_date')
        if not date and e.get('timestamp'):
            date = datetime.datetime.fromtimestamp(e['timestamp'], datetime.timezone.utc).isoformat()
        out.append(_item(e['id'], e.get('title'), e.get('channel') or e.get('uploader'),
                         e.get('channel_url') or e.get('uploader_url'), int(e.get('view_count') or 0),
                         int(e.get('duration') or 0), date, now))
    return _enrich(out, now)


def _enrich(items, now, top=10):
    """Full (non-flat) lookup for the most-viewed items so upload_date is known. Metadata only."""
    import yt_dlp
    opts = {'quiet': True, 'no_warnings': True, 'skip_download': True}
    ranked = sorted(range(len(items)), key=lambda i: -items[i]['views'])[:top]
    for idx in ranked:
        it = items[idx]
        if it['upload_date'] and it['duration'] and it['views']:
            continue
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(it['url'], download=False) or {}
            views = int(info.get('view_count') or it['views'])
            duration = int(info.get('duration') or it['duration'])
            date = info.get('upload_date') or it['upload_date']
            items[idx] = _item(it['video_id'], it['title'], it['channel'], it['channel_url'], views, duration,
                               date, now)
        except Exception:
            continue
    return items


def _api(query, limit, now, key):
    s = requests.get(API + 'search', params={'part': 'id', 'type': 'video', 'q': query, 'maxResults': min(limit, 50),
                                             'key': key}, timeout=20)
    s.raise_for_status()
    ids = [i['id']['videoId'] for i in s.json().get('items', []) if i.get('id', {}).get('videoId')]
    if not ids:
        return []
    v = requests.get(API + 'videos', params={'part': 'snippet,contentDetails,statistics', 'id': ','.join(ids),
                                             'key': key}, timeout=20)
    v.raise_for_status()
    out = []
    for i in v.json().get('items', []):
        sn = i.get('snippet', {})
        cid = sn.get('channelId')
        out.append(_item(i['id'], sn.get('title'), sn.get('channelTitle'),
                         'https://www.youtube.com/channel/' + cid if cid else '',
                         int(i.get('statistics', {}).get('viewCount') or 0),
                         _iso_duration(i.get('contentDetails', {}).get('duration')), sn.get('publishedAt'), now))
    return out


def scan(query, *, limit=20, now=None, store=None):
    query = (query or '').strip()
    if not query or len(query) > 120:
        raise ValueError('Query must be 1 to 120 characters.')
    limit = max(1, min(int(limit), 50))
    key = 'yt-scan:' + query
    if store is not None:
        cached = store.cached_research(key)
        if cached is not None:
            return cached
    now = time.time() if now is None else now
    try:
        api_key = os.environ.get('YOUTUBE_API_KEY')
        items = _api(query, limit, now, api_key) if api_key else _ytdlp(query, limit, now)
    except Exception:
        return []
    items.sort(key=lambda i: (i['views_per_day'] is None, -(i['views_per_day'] or 0)))
    if store is not None and items:
        store.save_research(key, items)
    return items
