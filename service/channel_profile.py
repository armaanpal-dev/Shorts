"""Channel profile: what a connected channel is about, what works, and when to post.

best_hours are hours 0-23. best_hours_tz says how to read them: 'utc' when derived from the
channel's own uploads (publish hours in UTC), 'local' when taken from the package's best_times_hint
or the default [18, 20] (viewer-local clock times, not UTC).
ConnectionExpired from youtube is not caught here; it propagates so the API can ask to reconnect.
"""
import json
import re
import time
from datetime import datetime, timezone

from service import llm
from service.analytics import snapshot
from service.channel_planner import Planner
from service.channel_research import Research

TTL = 86400
DEFAULT_HOURS = [18, 20]


def _str(value, limit=300):
    return value.strip()[:limit] if isinstance(value, str) else ''


def _list(value, limit, count):
    return [s for s in (_str(v, limit) for v in value or [] if isinstance(v, str)) if s][:count] if isinstance(value, list) else []


def _published(video):
    try:
        return datetime.fromisoformat(video['published'].replace('Z', '+00:00'))
    except (AttributeError, KeyError, ValueError, TypeError):
        return None


def _hours_from_channel(channel, recent, analytics):
    if not analytics.get('enabled'):
        return None
    dated = [(v, _published(v)) for v in recent if v.get('views_per_day') is not None]
    dated = [(v, d) for v, d in dated if d]
    if not dated or (max(d for _, d in dated) - min(d for _, d in dated)).days < 14:
        return None
    if (channel.get('statistics', {}).get('views') or 0) < 1000:
        return None
    hours = []
    for _, d in sorted(dated, key=lambda x: -x[0]['views_per_day'])[:5]:
        h = d.astimezone(timezone.utc).hour
        if h not in hours:
            hours.append(h)
    return hours


def _hours_from_package(package):
    hint = ((package or {}).get('posting_plan') or {}).get('best_times_hint') or ''
    hours = []
    for h, m in re.findall(r'\b([01]?\d|2[0-3]):([0-5]\d)\b', hint):
        if int(h) not in hours:
            hours.append(int(h))
    return hours or list(DEFAULT_HOURS)


class Profiles:
    def __init__(self, store):
        self.store = store
        self.planner = Planner(store)

    def _package(self, channel_id, owner):
        linked = [p for p in self.planner.list(owner) if p['channel_id'] == channel_id]
        return max(linked, key=lambda p: p['updated'], default=None)

    def get(self, connection, owner, refresh=False):
        channel_id = connection['channel']['id']
        if not refresh:
            with self.store.connect() as db:
                row = db.execute('SELECT updated,profile FROM channel_profiles WHERE channel_id=? AND owner=?',
                                 (channel_id, owner)).fetchone()
            if row and row['updated'] > time.time() - TTL:
                return json.loads(row['profile'])
        profile = self._build(connection, owner)
        with self.store.connect() as db:
            db.execute('INSERT INTO channel_profiles VALUES(?,?,?,?) ON CONFLICT(channel_id,owner) '
                       'DO UPDATE SET updated=excluded.updated,profile=excluded.profile',
                       (channel_id, owner, time.time(), json.dumps(profile)))
        return profile

    def link_package(self, package_id, connection, owner):
        self.planner.link(package_id, connection['channel']['id'], owner)
        return self.get(connection, owner, refresh=True)

    def _build(self, connection, owner):
        channel, recent = Research(self.store).context(connection)
        own = [v for v in recent if v.get('own_channel', True)]
        analytics = snapshot(connection['access_token'], connection['channel'].get('analytics_enabled', False),
                             [v['video_id'] for v in own])
        linked = self._package(channel['id'], owner)
        package = linked['package'] if linked else None
        stats = channel.get('statistics') or {}
        is_new = len(own) < 3
        info = {'enabled': bool(connection['channel'].get('analytics_enabled', False)),
                'status': analytics.get('status', 'unavailable'), 'basis': analytics.get('basis', '')}
        top = sorted(own, key=lambda v: v.get('views_per_day') or 0, reverse=True)[:5]
        summary = {'niche': '', 'audience': '', 'tone': '', 'what_works': [], 'what_to_avoid': [], 'search_queries': []}
        if is_new:
            if package:
                topics = _list((package.get('formula') or {}).get('topics'), 80, 6)
                keywords = _list(package.get('keywords'), 80, 6)
                name = _str((package.get('niche') or {}).get('name'), 120)
                summary.update(niche=name, audience=_str((package.get('niche') or {}).get('why'), 300),
                               search_queries=list(dict.fromkeys(topics + keywords))[:6])
                if len(summary['search_queries']) < 3 and name:
                    summary['search_queries'] = (summary['search_queries'] + [name, name + ' shorts', name + ' clips'])[:6]
        else:
            data = llm.complete(
                'Summarise this YouTube channel for a Shorts editor. Return JSON with niche, audience, tone (strings), '
                'what_works and what_to_avoid (lists of short strings) and search_queries (3 to 6 YouTube search '
                'queries for finding source videos that fit the channel). Use only the data given.',
                {'channel': channel, 'recent_uploads': recent, 'analytics': analytics}, tokens=1200)
            data = data if isinstance(data, dict) else {}
            summary = {'niche': _str(data.get('niche'), 120), 'audience': _str(data.get('audience')),
                       'tone': _str(data.get('tone'), 120), 'what_works': _list(data.get('what_works'), 200, 6),
                       'what_to_avoid': _list(data.get('what_to_avoid'), 200, 6),
                       'search_queries': _list(data.get('search_queries'), 100, 6)}
        hours = _hours_from_channel(channel, own, info)
        return {
            'channel': {'id': channel['id'], 'title': channel.get('title', ''), 'handle': channel.get('handle'),
                        'subscribers': stats.get('subscribers'), 'views': stats.get('views'),
                        'videos': stats.get('videos'), 'created_at': channel.get('created_at')},
            'is_new': is_new, **summary,
            'top_videos': [{'video_id': v['video_id'], 'title': v.get('title', ''), 'views': v.get('views'),
                            'views_per_day': v.get('views_per_day'), 'published_at': v.get('published')} for v in top],
            'package_id': linked['id'] if linked else None, 'analytics': info,
            'best_hours': hours if hours else _hours_from_package(package),
            'best_hours_basis': 'your channel' if hours else 'similar channels',
            'best_hours_tz': 'utc' if hours else 'local',
            'checked_at': time.time(),
        }
