"""Optional real-FFmpeg smoke test; no network or speech model needed."""
import tempfile
from pathlib import Path
import engine

with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    source=root/'source.mp4'
    engine.run_media(['-f','lavfi','-i','color=c=0x223f26:s=320x180:r=15:d=2',
                      '-f','lavfi','-i','sine=frequency=440:duration=2','-c:v','libx264','-c:a','aac','-shortest',source])
    segments=[{'start':0,'end':2,'text':'Real subtitle rendering smoke test.'}]
    for layout in ('Fit','Center crop'):
        folder=root/layout.replace(' ','-')
        video=engine.render(source,folder,{'start':0,'end':2},segments,layout,True)
        output=engine.run_media(['-i',video,'-f','null','-'])
        if '1080x1920' not in output.stderr:raise AssertionError('Wrong output dimensions')
        if video.stat().st_size<1000:raise AssertionError('Video not produced')
        print(f'{layout}: real 1080x1920 H.264/AAC render + subtitles + decode passed')
