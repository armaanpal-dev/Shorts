"""Schedule model: propose slots, check the upload cap, store and edit them (all scoped by owner)."""
import json
import re
import secrets
import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from service import metadata_rules

DAILY_CAP = 5            # YouTube lets this app upload about 5 videos a day per channel.
MIN_LEAD = 600           # same rule as youtube.publish_time: at least 10 minutes ahead.
MAX_DAYS = 60
DEFAULT_RECOMMENDED = ('18:00', '20:00')
STATES = ('planned', 'uploading', 'scheduled', 'needs_connection', 'needs_review', 'failed', 'cancelled')
QUEUED = ('planned', 'uploading')
EDITABLE = ('planned', 'needs_review', 'needs_connection', 'failed')
SHIFT_SEARCH_DAYS = 120
LATE = 'Cannot be uploaded before its time; shift the date or accept.'


def _zone(tz):
    try:
        return ZoneInfo(tz)
    except Exception:
        raise ValueError('Unknown time zone.') from None


def _instant(value):
    """Parse an ISO instant with a zone; None when it is not one."""
    try:
        if not isinstance(value, str) or len(value) > 40:
            return None
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return None if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def _utc(moment):
    return moment.astimezone(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def _now(now):
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, (int, float)):
        return datetime.fromtimestamp(now, timezone.utc)
    return now.astimezone(timezone.utc)


def _clock(value):
    match = re.fullmatch(r'([01]\d|2[0-3]):([0-5]\d)', value) if isinstance(value, str) else None
    if not match:
        raise ValueError('Times must look like HH:MM.')
    return int(match[1]), int(match[2])


class Schedule:
    def __init__(self, store):
        self.store = store

    # ---- proposal -------------------------------------------------------------------------------------------
    def propose(self, clips, start_date, days, per_day, times, tz, best_hours, best_hours_tz='local'):
        if type(days) is not int or not 1 <= days <= MAX_DAYS:
            raise ValueError('Choose between 1 and 60 days.')
        if type(per_day) is not int or not 1 <= per_day <= DAILY_CAP:
            raise ValueError('Choose between 1 and 5 Shorts per day.')
        if not isinstance(times, list) or not times or len(times) > 24:
            raise ValueError('Provide a time for each Short in a day.')
        clocks = [_clock(t) for t in times]
        if best_hours_tz not in ('utc', 'local'):
            raise ValueError('best_hours_tz must be utc or local.')
        zone = _zone(tz)
        try:
            first = date.fromisoformat(start_date)
        except (TypeError, ValueError):
            raise ValueError('Start date must look like YYYY-MM-DD.') from None
        if not isinstance(clips, list):
            raise ValueError('clips must be a list.')
        hours = [h for h in (best_hours or []) if type(h) is int and 0 <= h <= 23]
        slots, warnings = [], []
        for i, clip in enumerate(clips[:days * per_day]):
            day = first + timedelta(days=i // per_day)
            hour, minute = clocks[i % len(clocks)]
            at = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone)
            slots.append({'job': clip['job'], 'clip': clip['clip'], 'publish_at': _utc(at),
                          'recommended': self._recommended(day, i, hours, best_hours_tz, zone)})
        if len(clips) > days * per_day:
            warnings.append('%d clip(s) did not fit in %d day(s) at %d per day; extend the length or add Shorts per day.'
                            % (len(clips) - days * per_day, days, per_day))
        return {'slots': slots, 'warnings': warnings}

    @staticmethod
    def _recommended(day, i, hours, hours_tz, zone):
        if not hours:
            return DEFAULT_RECOMMENDED[i % len(DEFAULT_RECOMMENDED)]
        hour = hours[i % len(hours)]
        if hours_tz == 'utc':
            local = datetime(day.year, day.month, day.day, hour, tzinfo=timezone.utc).astimezone(zone)
            return local.strftime('%H:%M')
        return '%02d:00' % hour

    # ---- validation -----------------------------------------------------------------------------------------
    def validate(self, slots, channel_id, now=None, tz='UTC', exclude=None):
        now = _now(now)
        zone = _zone(tz)
        existing = self._queued(channel_id, exclude)
        parsed = [_instant(s.get('publish_at')) for s in slots]
        bad = self._unreachable(parsed, existing, now)
        shift, warnings = None, []
        if bad:
            warnings.append('%d Short(s) cannot be uploaded in time: YouTube lets this app upload about 5 videos a day '
                            'per channel.' % len(bad))
            if all(parsed):
                for d in range(1, SHIFT_SEARCH_DAYS + 1):
                    moved = [p + timedelta(days=d) for p in parsed]
                    if not self._unreachable(moved, existing, now):
                        shift = min(moved).astimezone(zone).date().isoformat()
                        warnings.append('Shift start date to %s.' % shift)
                        break
        return {'ok': not bad, 'unreachable': bad, 'shift_to': shift, 'warnings': warnings}

    @staticmethod
    def _unreachable(parsed, existing, now):
        """Simulate uploading soonest-publish-first, DAILY_CAP per UTC day from today; queued slots go first."""
        order = sorted((i for i, p in enumerate(parsed) if p), key=lambda i: (parsed[i], i))
        bad = [i for i, p in enumerate(parsed) if p is None]
        today = now.date()
        for rank, i in enumerate(order):
            upload_day = today + timedelta(days=(existing + rank) // DAILY_CAP)
            if upload_day > parsed[i].date() or parsed[i].timestamp() < now.timestamp() + MIN_LEAD:
                bad.append(i)
        return sorted(bad)

    def _queued(self, channel_id, exclude=None):
        with self.store.connect() as db:
            rows = db.execute('SELECT id FROM schedule_slots WHERE channel_id=? AND state IN (?,?)',
                              (channel_id,) + QUEUED).fetchall()
        return len([r for r in rows if r['id'] != exclude])

    # ---- storage --------------------------------------------------------------------------------------------
    def save(self, slots, owner, channel_id, metadata_by_clip, accept_warnings=False, now=None):
        if not isinstance(slots, list) or not slots or len(slots) > 300:
            raise ValueError('Provide between 1 and 300 slots.')
        moment = _now(now)
        metas = []
        for slot in slots:
            key = (slot.get('job'), slot.get('clip'))
            meta = (metadata_by_clip or {}).get(key)
            if meta is None:
                meta = (metadata_by_clip or {}).get('%s:%s' % key)
            if meta is None:
                raise ValueError('Metadata is missing for clip %s of %s.' % (key[1], key[0]))
            metas.append(metadata_rules.validate(meta))
            at = _instant(slot.get('publish_at'))
            if at is None or at > moment + timedelta(days=MAX_DAYS + 1):
                raise ValueError('Each slot needs a publish time with a time zone, at most 60 days ahead.')
        check = self.validate(slots, channel_id, moment)
        if not check['ok'] and not accept_warnings:
            raise ValueError(' '.join(check['warnings']) or 'Some Shorts cannot be uploaded in time.')
        stamp, ids = time.time(), []
        with self.store.connect() as db:
            for i, (slot, meta) in enumerate(zip(slots, metas)):
                late = i in check['unreachable']
                sid = secrets.token_hex(8)
                ids.append(sid)
                db.execute('INSERT INTO schedule_slots(id,owner,channel_id,job,clip,publish_at,state,message,video_id,metadata,'
                           'created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                           (sid, owner, channel_id, slot['job'], slot['clip'], _utc(_instant(slot['publish_at'])),
                            'needs_review' if late else 'planned', LATE if late else '',
                            None, json.dumps(meta), stamp, stamp))
        return ids

    def list(self, owner, channel_id):
        with self.store.connect() as db:
            rows = db.execute('SELECT * FROM schedule_slots WHERE owner=? AND channel_id=? ORDER BY publish_at, created',
                              (owner, channel_id)).fetchall()
        return [self._row(r) for r in rows]

    @staticmethod
    def _row(r):
        out = {k: r[k] for k in ('id', 'channel_id', 'job', 'clip', 'publish_at', 'state', 'message', 'video_id',
                                 'created', 'updated')}
        out['metadata'] = json.loads(r['metadata']) if r['metadata'] else {}
        return out

    def _get(self, slot_id, owner):
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM schedule_slots WHERE id=? AND owner=?', (slot_id, owner)).fetchone()
        if not row:
            raise LookupError('Slot not found.')
        return self._row(row)

    def update(self, slot_id, owner, publish_at=None, metadata=None, now=None):
        slot = self._get(slot_id, owner)
        if slot['state'] not in EDITABLE:
            raise ValueError('This slot can no longer be edited.')
        meta = metadata_rules.validate(metadata) if metadata is not None else slot['metadata']
        state, message, at = slot['state'], slot['message'], slot['publish_at']
        if publish_at is not None:
            moment = _now(now)
            instant = _instant(publish_at)
            if instant is None or instant.timestamp() < moment.timestamp() + MIN_LEAD:
                raise ValueError('Choose a publication date and time at least 10 minutes in the future, '
                                 'including a time zone.')
            if instant > moment + timedelta(days=MAX_DAYS + 1):
                raise ValueError('Schedule at most 60 days ahead.')
            at = _utc(instant)
            ok = self.validate([{'publish_at': at}], slot['channel_id'], moment, exclude=slot_id)['ok']
            if ok and state == 'needs_review':
                state, message = 'planned', ''
            elif not ok:
                state, message = 'needs_review', LATE
        with self.store.connect() as db:
            db.execute('UPDATE schedule_slots SET publish_at=?,state=?,message=?,metadata=?,updated=? WHERE id=? AND owner=?',
                       (at, state, message, json.dumps(meta), time.time(), slot_id, owner))
        return self._get(slot_id, owner)

    def cancel(self, slot_id, owner):
        with self.store.connect() as db:
            changed = db.execute("UPDATE schedule_slots SET state='cancelled',message='Cancelled.',updated=? "
                                 "WHERE id=? AND owner=? AND state!='cancelled'", (time.time(), slot_id, owner)).rowcount
        return bool(changed)
