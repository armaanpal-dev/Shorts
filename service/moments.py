"""Transcript-first moment discovery, with source-bound IDs and global ranking.

Inspired by PeakCut's contextual discovery. AI can examine every passage; it
cannot create timestamps. Metadata quality never participates in selection.
"""
import math
import re

import engine

FACTORS = {'hook': 25, 'payoff': 30, 'coherence': 30, 'audience_fit': 15}


def windows(segments, maximum, seconds=300):
    if not segments:
        return
    # Overlap includes a whole possible clip, preserving stories across edges.
    overlap = maximum + 10
    step = max(60, seconds - overlap)
    end = max(s['end'] for s in segments)
    start = segments[0]['start']
    while start < end:
        selected = [(i, s) for i, s in enumerate(segments) if s['end'] > start and s['start'] < start + seconds]
        if selected:
            yield selected
        if start + seconds >= end:
            break
        start += step


def clean_moment(item, segments, allowed, minimum, maximum):
    if not isinstance(item, dict):
        return None
    a, b = item.get('start_id'), item.get('end_id')
    if type(a) is not int or type(b) is not int or a not in allowed or b not in allowed or b < a:
        return None
    start, end = segments[a]['start'], segments[b]['end']
    if not minimum <= end - start <= maximum:
        return None
    factors = item.get('factors')
    if not isinstance(factors, dict):
        return None
    points = {}
    for name, maximum_points in FACTORS.items():
        value = factors.get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            return None
        points[name] = round(max(0, min(maximum_points, value)))
    passage = ' '.join(s['text'] for s in segments[a:b+1])
    clip = {'start': start, 'end': end, 'text': passage, 'metadata': engine.draft_metadata(passage, '')}
    clip['moment_score'] = {'total': sum(points.values()), 'factors': points,
        'basis': 'AI editorial assessment of the spoken moment, not a prediction of views.'}
    clip['_reason'] = item.get('reason', '')
    clip['_hook'] = item.get('hook', '')
    clip['_review'] = item.get('review_notes', [])
    return clip


def discover(segments, title, count, minimum, maximum, context=None):
    from service import llm
    segments = engine.validate_segments(segments)
    found = {}
    for index, window in enumerate(windows(segments, maximum)):
        engine.checkpoint()
        raw = llm.complete(
            'Find compelling standalone short-video moments in this complete transcript window. '
            'Adapt to the source genre: teaching, interviews, stories, comedy, gaming or commentary. '
            'Read setup, tension or question, and the actual payoff. Skip introductions, sponsorships, '
            'repeated points and incomplete thoughts. A quiet insight may be stronger than a loud reaction. '
            'Return {"moments":[{"start_id":0,"end_id":4,"factors":{"hook":20,"payoff":25,'
            '"coherence":25,"audience_fit":10},"reason":"evidence from passage","hook":"truthful idea",'
            '"review_notes":[]}]}. Return up to 6 strong moments, or [] if none qualify. '
            'Boundaries must be supplied segment IDs, preserve sentence setup and finish the payoff, '
            'and respect min_seconds and max_seconds. Factors have maxima hook=25, payoff=30, '
            'coherence=30, audience_fit=15. These are editorial judgments, never virality probabilities. '
            'Evaluate the speech itself; ignore title length, tags and publishing metadata. '
            'Use supplied observed video events to identify visual payoffs and connect them to real transcript IDs. '
            'Consider source-linked research and observed channel results as context, not as proof of future performance. '
            'Never invent visuals for unreviewed ranges or facts absent from the source.',
            {'source_title': title, 'channel_context': context or {}, 'min_seconds': minimum,
             'max_seconds': maximum, 'transcript': [{'id': i, 'start': s['start'], 'end': s['end'],
                'text': s['text']} for i, s in window]}, tokens=3500)
        items = raw.get('moments')
        if not isinstance(items, list):
            raise llm.AIError('AI discovery returned an incomplete transcript review.')
        allowed = {i for i, _ in window}
        for item in items[:12]:
            clip = clean_moment(item, segments, allowed, minimum, maximum)
            if clip:
                key = (clip['start'], clip['end'])
                if key not in found or clip['moment_score']['total'] > found[key]['moment_score']['total']:
                    found[key] = clip
    if not found:
        raise llm.AIError('AI found no valid standalone moments. Review transcript-based alternatives.')
    candidates = sorted(found.values(), key=lambda c: -c['moment_score']['total'])
    # Every discovered passage participates; there are no per-window final quotas.
    # Batch the comparison so long sources cannot exceed a provider's context.
    while len(candidates) > 40:
        survivors = []
        for offset in range(0, len(candidates), 40):
            survivors.extend(compare(candidates[offset:offset+40], title, max(count, 12), context))
        if len(survivors) >= len(candidates):
            raise llm.AIError('AI comparison did not narrow the candidate set.')
        candidates = survivors
    chosen = compare(candidates, title, count, context)
    for clip in chosen:
        clip['metadata'] = engine.draft_metadata(clip['text'], title)
        clip['analysis'] = {'provider': llm.provider_name(), 'model': llm.model_name(),
            'fit': 'test', 'reason': llm.text(clip.pop('_reason', '')),
            'hook': llm.text(clip.pop('_hook', '')), 'review_notes': llm.strings(clip.pop('_review', [])),
            'title_options': [], 'basis': 'Full-transcript window discovery and global comparison, with available video, research and channel evidence; not a probability of virality.'}
        clip['score'] = engine.score(clip['text'], clip['metadata'], clip['end']-clip['start'])
    if context and ('video_review' in context or 'web_research' in context):
        from service.editorial import improve
        improve(chosen, title, context)
    return chosen


def compare(candidates, title, count, context):
    from service import llm
    raw = llm.complete('Compare these actual spoken moments across the video. Return '
        '{"ranked_ids":[2,0,1]} in strongest-first order, up to requested_count. Prefer a clear '
        'opening, complete payoff, originality and channel fit. Avoid repeated ideas. '
        'Use only supplied IDs. Do not rank publishing metadata or distribute picks evenly by time. '
        'Consider supplied observed video events, current research and actual channel results when present. '
        'Do not infer visual events in unreviewed ranges or treat headlines as proof of popularity. '
        'Prefer source-grounded visual payoffs and complete stories over speculative trend matches.',
        {'source_title': title, 'channel_context': context or {}, 'requested_count': count,
         'candidates': [{'id': i, 'text': c['text'], 'start': c['start'], 'end': c['end'],
                        'assessment': c['moment_score']} for i, c in enumerate(candidates)]}, tokens=1000)
    ranked = raw.get('ranked_ids')
    if not isinstance(ranked, list):
        raise llm.AIError('AI returned an invalid global comparison.')
    chosen, seen = [], set()
    for i in ranked:
        if type(i) is not int or not 0 <= i < len(candidates) or i in seen:
            continue
        seen.add(i)
        clip = candidates[i]
        if any(min(clip['end'], c['end']) > max(clip['start'], c['start']) for c in chosen):
            continue
        chosen.append(clip)
        if len(chosen) >= count:
            break
    if not chosen:
        raise llm.AIError('AI did not return valid distinct moments.')
    return chosen
