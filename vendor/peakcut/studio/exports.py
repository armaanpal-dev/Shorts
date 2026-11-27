"""Grounded publishing kits retained from Shortlist's original workflow."""
import json
from pathlib import Path
import zipfile


def stamp(seconds):
    ms = max(0, round(seconds * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f'{h:02}:{m:02}:{s:02},{ms:03}'


def publishing_kit(folder, name, clip, words, source):
    folder = Path(folder)
    duration = clip['end'] - clip['start']
    inside = [w for w in words if min(w['e'], clip['end']) > max(w['s'], clip['start'])]
    lines = []
    for i in range(0, len(inside), 5):
        group = inside[i:i+5]
        a = max(0, group[0]['s'] - clip['start'])
        b = min(duration, group[-1]['e'] - clip['start'])
        if b > a:
            lines.append(f'{len(lines)+1}\n{stamp(a)} --> {stamp(b)}\n' + ' '.join(w['w'] for w in group))
    (folder / f'{name}.srt').write_text('\n\n'.join(lines) + '\n', encoding='utf-8')
    # Never export server paths, authentication details or model credentials.
    metadata = {k: clip.get(k) for k in ('start','end','title','description','hashtags','hook','score','reason','style','layout','caption','tags','analysis')}
    metadata['source'] = {k: source.get(k) for k in ('title','url','uploader')}
    metadata['score_basis'] = 'Editorial assessment of the moment, not a probability of virality.'
    (folder / f'{name}.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding='utf-8')
    text = '\n\n'.join(['TITLE\n' + str(clip.get('title') or ''),
        'DESCRIPTION\n' + str(clip.get('description') or ''),
        'HASHTAGS\n' + ' '.join('#'+str(t).lstrip('#') for t in clip.get('hashtags', [])),
        'SOURCE\n' + str(source.get('url') or ''), metadata['score_basis']])
    (folder / f'{name}.txt').write_text(text, encoding='utf-8')
    temporary = folder / f'{name}.zip.tmp'
    with zipfile.ZipFile(temporary, 'w', zipfile.ZIP_STORED) as archive:
        for ext, output in [('mp4','short.mp4'), ('srt','captions.srt'), ('json','metadata.json'),
                            ('txt','publish.txt'), ('jpg','cover.jpg'), ('ass','captions.ass')]:
            asset = folder / f'{name}.{ext}'
            if asset.is_file():
                archive.write(asset, output)
    temporary.replace(folder / f'{name}.zip')
