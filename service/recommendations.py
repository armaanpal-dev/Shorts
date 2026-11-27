"""Scan the complete spoken transcript; never label counts as guaranteed hits."""
import engine
from service import llm
from service.editorial import public_evidence


def analyze(segments,title,minimum,maximum,use_ai=False,context=None):
    pool=engine.select_clips(segments,title,24,minimum,maximum)
    method='Full-transcript editorial rules'
    warning=None
    if use_ai:
        try:
            pool=llm.research_clips(segments,title,12,minimum,maximum,context)
            method='Contextual discovery and global AI comparison using available video and research evidence'
        except llm.AIError:
            warning='AI review was unavailable. Recommendations use transcript rules.'
    candidates=[]
    for clip in pool:
        clip['score']=engine.score(clip['text'],clip['metadata'],clip['end']-clip['start'])
        if len(clip['text'].split())<12 or clip.get('moment_score',clip['score'])['total']<65 or not clip['text'].rstrip().endswith(('.', '!', '?', '।')): continue
        candidates.append(clip)
    return {'recommendations':candidates,'recommended_count':len(candidates),'method':method,'warning':warning,
            'transcript_end_seconds':max((s['end'] for s in segments),default=0),
            'evidence':public_evidence(context,0,max((s['end'] for s in segments),default=0)) if context else None,
            'basis':'Scans speech across the full source, then ranks distinct, non-overlapping moments using available evidence. Video-review coverage and research availability are shown separately. Silent moments still require manual clipping. The count is an editorial recommendation, not a guarantee of viral videos. At most 24 candidates (12 with AI review) are returned; render up to five per set.'}
