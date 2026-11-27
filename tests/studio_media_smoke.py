"""Real encoder + caption + publishing-kit smoke test; no AI service needed."""
import json
import os
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ['DATA_DIR'] = str(ROOT / 'artifacts' / 'studio-media-smoke')
from service.studio_runtime import configure
configure()
from studio import render, media, config
from studio.exports import publishing_kit
import engine

folder = ROOT / 'artifacts' / 'studio-media-smoke'
folder.mkdir(exist_ok=True)
source = folder / 'source.mp4'
engine.run_media(['-f','lavfi','-i','color=c=0x253728:s=640x360:r=25:d=2',
    '-f','lavfi','-i','sine=frequency=440:duration=2','-c:v','libx264','-c:a','aac','-shortest',source])
render.install_fonts()
words = [{'w': w,'s':i*.2,'e':i*.2+.18} for i,w in enumerate('Small repeated practice beats collecting more advice every single day'.split())]
for style, layout in [('bounce','blur'),('hype','zoom'),('clean','crop')]:
    clip = {'id': style, 'start':0,'end':2,'style':style,'layout':layout,'hook':'START SMALL',
            'title':'A practical first step','description':'Practice one thing.','hashtags':['Shorts'], 'score':80}
    result = render.render_clip(source,folder,style,clip,words,640,360)
    video = folder / result['file']
    info = media.probe(video)
    assert (info['width'], info['height']) == (1080,1920), info
    engine.run_media(['-i',video,'-f','null','-'])
    publishing_kit(folder,style,clip,words,{'title':'Synthetic test','url':''})
    with zipfile.ZipFile(folder / f'{style}.zip') as archive:
        assert set(archive.namelist()) == {'short.mp4','captions.srt','metadata.json','publish.txt','cover.jpg','captions.ass'}
        assert json.loads(archive.read('metadata.json'))['title'] == clip['title']
    print(f'{style}/{layout}: real 1080x1920 render, decode, cover, timed captions and publishing kit passed')

speech = ROOT / 'artifacts' / 'studio-speaking.wav'
if speech.is_file():
    engine.run_media(['-f','lavfi','-i','color=c=0x253728:s=640x360:r=25', '-i',speech,
        '-c:v','libx264','-preset','ultrafast','-c:a','aac','-shortest',ROOT/'artifacts'/'studio-speaking.mp4'])
    print('Spoken video prepared for browser upload and real transcription.')
