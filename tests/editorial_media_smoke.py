"""Real video proxy check; --live-ai also verifies the configured Gemini service."""
import argparse
import json
from pathlib import Path
import sys
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
parser=argparse.ArgumentParser()
parser.add_argument('--live-ai',action='store_true')
args=parser.parse_args()

from service.local import load_config
load_config()
from service import editorial
from service.studio_runtime import configure
configure()
from studio import gemini, media
import engine

folder=ROOT/'artifacts'/'editorial-smoke'
folder.mkdir(parents=True,exist_ok=True)
source=folder/'source.mp4'
engine.run_media(['-f','lavfi','-i','testsrc2=s=640x360:r=12:d=12',
    '-f','lavfi','-i','sine=frequency=440:duration=12','-c:v','libx264','-preset','ultrafast','-c:a','aac','-shortest',str(source)])
assert media.probe(source)['duration']>=11.9
if args.live_ai:
    assert editorial.vision_settings()[0], 'No Gemini key is configured for the live smoke check.'
    result=editorial.inspect_video(source,12,'Synthetic moving test pattern',print)
else:
    def inspect(key,model,prompt,**kwargs):
        import base64
        proxy=folder/'proxy.mp4'
        proxy.write_bytes(base64.b64decode(kwargs['media_parts'][0]['inlineData']['data']))
        info=media.probe(proxy)
        assert info['width']<=480 and info['height']<=480, info
        assert info['duration']>=11.9, info
        engine.run_media(['-i',str(proxy),'-f','null','-'])
        return {'events':[{'start':0,'end':12,'observation':'A moving synthetic test pattern.'}]},0,0
    with patch('service.editorial.vision_settings',return_value=('test-key',['gemini-test'],None)),patch.object(gemini,'generate',side_effect=inspect):
        result=editorial.inspect_video(source,12,'Synthetic moving test pattern',print)
assert result['status']=='complete', result
assert result['ranges']==[{'start':0,'end':12}], result
assert result['events'], 'The video request returned no observations.'
(folder/('live-review.json' if args.live_ai else 'review.json')).write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps({'status':result['status'],'events':len(result['events']),'models':result['models'],'tokens':result['tokens'],'live_ai':args.live_ai}))
