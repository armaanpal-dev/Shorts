"""Bridge recorded Creator Studio videos to Shortlist's evidence-based editor."""
from . import accounts, posting, brain


def _overlay(analysis, fallback=''):
    text=analysis.get('cover_text') or analysis.get('hook') or fallback
    if len(text)<=60:
        return text
    return text[:61].rsplit(' ',1)[0][:60]


def prepare(source, duration, title, creator, progress, start=0, end=None, words=None):
    from service import editorial
    from service.analytics import snapshot, SCOPE
    # Only this user's posts are accessible through the active worker context.
    posts = [p for p in posting._mine() if p.get('status') == 'posted' and
             (not creator or p.get('creator') == creator)]
    recent = [{k:p.get(k) for k in ('title','platform','views','posted_at','remote_id','views_checked_at')}
              for p in sorted(posts,key=lambda p:p.get('posted_at',0),reverse=True)[:20]]
    performance = {'status':'available' if any(p.get('views') is not None for p in recent) else 'unavailable',
                   'recent_posts':recent, 'basis':'Observed results for your posts. Counts have different ages and platforms; they do not establish causation.'}
    for public in accounts.list_accounts():
        if public['platform'] != 'youtube' or not any(p.get('account') == public['id'] for p in posts):
            continue
        acc = accounts.get(public['id'])
        try:
            enabled = SCOPE in acc.get('scope','').split()
            performance['analytics'] = snapshot(accounts._yt_token(acc) if enabled else '', enabled,
                [p['remote_id'] for p in posts if p.get('account') == public['id']])
        except Exception:
            performance['analytics'] = {'status':'unavailable','message':'Channel analytics could not be read.'}
        break
    transcript=[{'text':line['text']} for line in brain.make_lines(words or [])]
    return editorial.prepare(source,duration,title,{'performance':performance},progress,start,end,transcript=transcript)


def publish(clips, words, title, context):
    from service.editorial import improve
    import engine
    passages=[]
    for clip in clips:
        text=' '.join(w['w'] for w in words if clip['start'] <= w['s'] < clip['end'])
        passages.append({'start':clip['start'],'end':clip['end'],'text':text,
            'metadata':engine.draft_metadata(text,title), 'analysis':{'reason':clip.get('reason',''),
                'hook':clip.get('hook',''),'review_notes':[],
                'basis':'Source transcript plus available video, current research and observed performance; not a virality probability.'}})
    improve(passages,title,context)
    for clip, passage in zip(clips,passages):
        clip['analysis']=passage['analysis']
        if passage['analysis'].get('title_options'):
            metadata=passage['metadata']
            clip.update(title=metadata['title'],description=metadata['description'],hashtags=metadata['hashtags'],
                        caption=metadata['caption'],tags=metadata['tags'],hook=_overlay(passage['analysis'],clip.get('hook','')))


def select(candidates, words, count, title, uploader, context, options):
    if count <= 0:
        return []
    from service import llm
    segments = [{'start':line['s'],'end':line['e'],'text':line['text']} for line in brain.make_lines(words)]
    try:
        selected = llm.research_clips(segments,title,count,int(options['min_len']),int(options['max_len']),context)
    except (llm.AIError, ValueError):
        selected = brain.rank_global(candidates,words,count,title,uploader,context=context)
        publish(selected,words,title,context)
        for clip in selected:
            clip['analysis'].setdefault('review_notes',[]).append('Full evidence-based rediscovery was unavailable; existing transcript candidates were compared.')
        return selected
    clips=[]
    for moment in selected:
        m=moment['metadata']
        clips.append({'start':moment['start'],'end':moment['end'], 'score':moment['moment_score']['total'],
            'title':m['title'],'description':m['description'],'hashtags':m['hashtags'],'caption':m['caption'],'tags':m['tags'],
            'hook':_overlay(moment['analysis']), 'reason':moment['analysis']['reason'], 'analysis':moment['analysis'],
            'category':'other','highlight_words':[], 'style':options['style'],'layout':options['layout'],
            'captions':options.get('captions',True),'status':'queued','version':0})
    return clips
