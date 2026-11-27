"""User-authorized YouTube uploads. Google access tokens live only in memory."""
import os
import re
import secrets
import logging
import json
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

import requests

SCOPES = ('https://www.googleapis.com/auth/youtube.upload',
          'https://www.googleapis.com/auth/youtube.readonly')
SLOTS = threading.BoundedSemaphore(2)
log = logging.getLogger('shortlist.youtube')


class YouTubeError(ValueError):
    pass


class SlotsBusy(YouTubeError):
    pass


class ConnectionExpired(YouTubeError):
    pass


def publish_time(value):
    """Normalize an explicit instant; never let a past date publish immediately."""
    if value is None: return None
    try:
        if not isinstance(value,str) or len(value)>40: raise ValueError()
        date=datetime.fromisoformat(value.replace('Z','+00:00'))
        if date.tzinfo is None or date.timestamp()<time.time()+600: raise ValueError()
        return date.astimezone(timezone.utc).isoformat(timespec='seconds').replace('+00:00','Z')
    except (ValueError,TypeError,OverflowError):
        raise YouTubeError('Choose a publication date and time at least 10 minutes in the future, including a time zone.') from None


class Connections:
    """Short-lived Google credentials stay on the server, keyed by a random secret."""
    def __init__(self):
        self.rows = {}
        self.lock = threading.RLock()

    def create(self, access_token, expires_in):
        if type(expires_in) not in (int, float) or not 60 < expires_in <= 86400:
            raise YouTubeError('Google returned an invalid authorization expiry. Connect again.')
        log.warning('YouTube connection: validating Google authorization and channel')
        try:
            connected = channel(access_token)
        except YouTubeError as exc:
            log.warning('YouTube connection rejected: %s', str(exc))
            raise
        with self.lock:
            self.rows = {key: row for key, row in self.rows.items() if row['expires_at'] > time.time()}
            if len(self.rows) >= 1000:
                raise YouTubeError('Too many channel connections. Please try again later.')
            key = secrets.token_urlsafe(32)
            self.rows[key] = {'access_token':access_token, 'channel':connected,
                              'expires_at':time.time() + min(expires_in, 3600) - 60,
                              'client_id':client_id()}
            log.warning('YouTube connection: saved successfully')
            return self.public(key, self.rows[key])

    def get(self, key):
        if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}', key):
            raise ConnectionExpired('Your saved YouTube connection has expired. Connect your channel again.')
        with self.lock:
            row = self.rows.get(key)
            if not row or row['expires_at'] <= time.time() or row['client_id'] != client_id():
                self.rows.pop(key, None)
                raise ConnectionExpired('Your saved YouTube connection has expired. Connect your channel again.')
            return dict(row)

    @staticmethod
    def public(key, row):
        return {'connection_id':key, 'channel':row['channel'], 'expires_at':row['expires_at']}

    def restore(self, key):
        row = self.get(key)
        # Authorization and channel identity were verified when connecting.
        # Uploads validate them again before sending any video. Reloads should
        # not disconnect a valid session because Google's lookup is unavailable.
        return self.public(key, row)

    def disconnect(self, key):
        row = self.get(key)
        with self.lock:
            # One Google token can back multiple tabs; disconnect all of them.
            self.rows = {k:r for k,r in self.rows.items() if r['access_token'] != row['access_token']}
        try:
            response = requests.post('https://oauth2.googleapis.com/revoke',
                                     data={'token':row['access_token']}, timeout=15)
            revoked = response.ok
        except requests.RequestException:
            revoked = False
        return {'disconnected':True, 'revoked':revoked}


def client_id():
    return os.getenv('YOUTUBE_CLIENT_ID', '').strip()


def google_result(response):
    if not response.ok:
        if response.status_code == 401:
            raise YouTubeError('Your Google connection expired. Connect your channel again.')
        if response.status_code == 403:
            raise YouTubeError('YouTube denied this request. Check channel permissions, API access and quota.')
        raise YouTubeError('YouTube could not complete this request. Try again later.')
    return response.json()


def channel(access_token):
    if not client_id():
        raise YouTubeError('YouTube connection needs the Google OAuth client ID configured on this PC.')
    if not isinstance(access_token, str) or not 10 <= len(access_token) <= 4096:
        raise YouTubeError('Connect your YouTube channel first.')
    try:
        info = google_result(requests.get('https://oauth2.googleapis.com/tokeninfo',
            params={'access_token': access_token}, timeout=15))
        if info.get('aud') != client_id() or not set(SCOPES).issubset(info.get('scope', '').split()):
            raise YouTubeError('Connect your channel and grant both requested YouTube permissions.')
        data = google_result(requests.get('https://www.googleapis.com/youtube/v3/channels',
            params={'part': 'snippet,statistics', 'mine': 'true'},
            headers={'Authorization': 'Bearer ' + access_token}, timeout=15))
    except requests.RequestException:
        raise YouTubeError('Could not reach Google. Check your connection and try again.') from None
    if not data.get('items'):
        raise YouTubeError('This Google account has no YouTube channel. Create a channel or choose another account.')
    item = data['items'][0]
    snippet = item['snippet']
    thumbnails = snippet.get('thumbnails', {})
    thumbnail = (thumbnails.get('medium') or thumbnails.get('default') or thumbnails.get('high') or {}).get('url', '')
    statistics = item.get('statistics', {})
    return {'id': item['id'], 'title': snippet['title'],
            'analytics_enabled':'https://www.googleapis.com/auth/yt-analytics.readonly' in info.get('scope','').split(),
            'handle': snippet.get('customUrl', ''), 'thumbnail': thumbnail,
            'description':snippet.get('description', ''), 'created_at':snippet.get('publishedAt'),
            'statistics':{'subscribers':None if statistics.get('hiddenSubscriberCount') else statistics.get('subscriberCount'),
                          'videos':statistics.get('videoCount'), 'views':statistics.get('viewCount')}}


class Uploads:
    def __init__(self, store):
        self.store = store
        with store.connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS youtube_uploads (
                job TEXT NOT NULL, clip INTEGER NOT NULL, channel TEXT NOT NULL,
                status TEXT NOT NULL, message TEXT NOT NULL, video_id TEXT,
                updated REAL NOT NULL, PRIMARY KEY(job, clip, channel))''')
            columns = db.column_names('youtube_uploads') if hasattr(db,'column_names') else {row[1] for row in db.execute('PRAGMA table_info(youtube_uploads)')}
            for name, kind in [('metadata','TEXT'),('privacy','TEXT'),('actual_privacy','TEXT'),('made_for_kids','INTEGER'),('created','REAL'),('publish_at','TEXT'),('actual_publish_at','TEXT')]:
                if name not in columns:
                    db.execute(f'ALTER TABLE youtube_uploads ADD COLUMN {name} {kind}')

    def status(self, job, index):
        with self.store.connect() as db:
            rows = db.execute('SELECT channel,status,message,video_id,updated,publish_at,actual_publish_at FROM youtube_uploads WHERE job=? AND clip=?',
                              (job, index)).fetchall()
        result = []
        for row in rows:
            value = dict(row)
            if value['status'] == 'uploading' and value['updated'] < time.time() - 300:
                value.update(status='unknown', message='Upload interrupted. Check YouTube Studio before uploading again.')
            result.append(value)
        return {'uploads': result}

    def update(self, job, index, channel_id, status, message, video_id=None, actual_privacy=None, actual_publish_at=None):
        with self.store.connect() as db:
            db.execute('UPDATE youtube_uploads SET status=?,message=?,video_id=?,updated=?,actual_privacy=COALESCE(?,actual_privacy),actual_publish_at=COALESCE(?,actual_publish_at) WHERE job=? AND clip=? AND channel=?',
                       (status, message, video_id, time.time(), actual_privacy, actual_publish_at, job, index, channel_id))

    def start(self, job, index, raw):
        privacy = raw.get('privacy')
        if privacy not in ('private', 'unlisted', 'public') or type(raw.get('made_for_kids')) is not bool:
            raise YouTubeError('Choose visibility and whether this video is made for kids.')
        scheduled=publish_time(raw.get('publish_at'))
        if scheduled and privacy!='private':
            raise YouTubeError('Scheduled videos must be private until YouTube publishes them.')
        if raw.get('confirmed') is not True:
            raise YouTubeError('Confirm your channel, video details and publishing rights before uploading.')
        meta = raw.get('metadata')
        if not isinstance(meta, dict):
            raise YouTubeError('Review and save your video details before uploading.')
        # The API validates metadata before passing it here.
        description = meta['description'] + '\n\n' + ' '.join(meta['hashtags'])
        if any(c in meta['title'] + description for c in '<>') or len(description.encode('utf-8')) > 5000:
            raise YouTubeError('YouTube details cannot contain < or >; description must fit in 5,000 UTF-8 bytes.')
        if sum(len(t) + (2 if ' ' in t else 0) for t in meta['tags']) + max(0, len(meta['tags'])-1) > 500:
            raise YouTubeError('YouTube tags must fit within 500 characters.')
        file = self.store.root / job / f'short-{index+1}' / 'short.mp4'
        if not file.is_file():
            from service import cloud_storage
            if not cloud_storage.restore_clip(self.store,job,index):
                raise YouTubeError('The rendered video is unavailable or expired.')
        access_token = raw.get('access_token')
        connected = channel(access_token)
        if connected['id'] != raw.get('channel_id'):
            raise YouTubeError('The selected Google channel changed. Connect again and review the channel.')
        if not SLOTS.acquire(blocking=False):
            raise SlotsBusy('Two uploads are already running. Wait for one to finish.')
        started = False
        inserted = False
        try:
            with self.store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                previous = db.execute('SELECT status FROM youtube_uploads WHERE job=? AND clip=? AND channel=?',
                                      (job, index, connected['id'])).fetchone()
                if previous and previous['status'] != 'failed':
                    return self.status(job, index)
                db.execute('''INSERT OR REPLACE INTO youtube_uploads
                    (job,clip,channel,status,message,video_id,updated,metadata,privacy,made_for_kids,created,publish_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (job, index, connected['id'], 'uploading', 'Uploading to YouTube…', None, time.time(),
                     json.dumps(meta),privacy,int(raw['made_for_kids']),time.time(),scheduled))
                inserted = True
            body = {'snippet': {'title': meta['title'], 'description': description, 'tags': meta['tags'], 'categoryId': '22'},
                    'status': {'privacyStatus': privacy, 'selfDeclaredMadeForKids': raw['made_for_kids']}}
            if scheduled: body['status']['publishAt']=scheduled
            threading.Thread(target=self.run, args=(job, index, connected['id'], access_token, file, body), daemon=True).start()
            started = True
        except Exception:
            if inserted:
                self.update(job, index, connected['id'], 'failed', 'Upload could not start. Try again.')
            raise
        finally:
            if not started:
                SLOTS.release()
        return self.status(job, index)

    def run(self, job, index, channel_id, access_token, file, body):
        sending = False
        try:
            if body['status'].get('publishAt'): publish_time(body['status']['publishAt'])
            headers = {'Authorization': 'Bearer ' + access_token}
            size = file.stat().st_size
            response = requests.post('https://www.googleapis.com/upload/youtube/v3/videos',
                params={'uploadType': 'resumable', 'part': 'snippet,status'}, json=body,
                headers={**headers, 'X-Upload-Content-Type': 'video/mp4', 'X-Upload-Content-Length': str(size)},
                timeout=30, allow_redirects=False)
            # A successful resumable-session response has an empty body.
            if not response.ok:
                google_result(response)
            location = response.headers.get('Location', '')
            target = urlsplit(location)
            if target.scheme != 'https' or target.hostname != 'www.googleapis.com' or target.port not in (None, 443) or target.username or target.password or not target.path.startswith('/upload/youtube/'):
                raise YouTubeError('YouTube returned an invalid upload session.')
            with file.open('rb') as source:
                offset = 0
                while offset < size:
                    scheduled=body['status'].get('publishAt')
                    if scheduled and datetime.fromisoformat(scheduled.replace('Z','+00:00')).timestamp()<time.time()+120:
                        raise YouTubeError('Publication time is too close to finish uploading safely. Check YouTube Studio and choose a later time.')
                    chunk = source.read(4 * 1024 * 1024)
                    end = offset + len(chunk) - 1
                    sending = True
                    response = requests.put(location, data=chunk, headers={**headers, 'Content-Type': 'video/mp4',
                        'Content-Range': f'bytes {offset}-{end}/{size}'}, timeout=90, allow_redirects=False)
                    if response.status_code == 308:
                        acknowledged = re.fullmatch(r'bytes=0-(\d+)', response.headers.get('Range', ''))
                        if not acknowledged or int(acknowledged[1]) != end or end == size-1:
                            raise YouTubeError('YouTube did not confirm the upload. Check YouTube Studio.')
                        offset = end + 1
                        self.update(job, index, channel_id, 'uploading', f'Uploading to YouTube… {round(offset/size*100)}%')
                        continue
                    result = google_result(response)
                    if not re.fullmatch(r'[A-Za-z0-9_-]{11}', str(result.get('id', ''))):
                        raise YouTubeError('YouTube did not confirm the video ID. Check YouTube Studio.')
                    visibility = result.get('status', {}).get('privacyStatus')
                    visibility_note = f'Visibility: {visibility.capitalize()}.' if visibility in ('private','unlisted','public') else f"Requested visibility: {body['status']['privacyStatus'].capitalize()}."
                    scheduled=result.get('status',{}).get('publishAt')
                    confirmed_schedule=None
                    if body['status'].get('publishAt'):
                        try:
                            confirmed_schedule=datetime.fromisoformat(scheduled.replace('Z','+00:00'))
                            expected=datetime.fromisoformat(body['status']['publishAt'].replace('Z','+00:00'))
                            if confirmed_schedule!=expected or visibility!='private': confirmed_schedule=None
                        except (AttributeError,ValueError,TypeError): confirmed_schedule=None
                        visibility_note = 'YouTube confirmed the publication schedule. It stays private until then.' if confirmed_schedule else 'The publication schedule was not confirmed. Check YouTube Studio before relying on automatic publication.'
                    self.update(job, index, channel_id, 'complete',
                        f'Uploaded. {visibility_note} Check YouTube Studio for processing status and visibility; private and unlisted videos do not appear on your public channel page.', result['id'],
                        visibility if visibility in ('private','unlisted','public') else None,
                        body['status']['publishAt'] if confirmed_schedule else None)
                    return
            raise YouTubeError('The video file is empty.')
        except Exception:
            # Never log exceptions/response URLs here: OAuth tokens and session URLs are private.
            self.update(job, index, channel_id, 'unknown' if sending else 'failed',
                'Upload confirmation was interrupted. Check YouTube Studio before retrying.' if sending else
                'Upload could not start. Check your Google connection, API quota and video details, then retry.')
        finally:
            SLOTS.release()
