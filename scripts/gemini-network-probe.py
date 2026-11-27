"""Create/use an authenticated, temporary Vercel preview for network diagnosis."""
import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
PROBE = ROOT/'.local-services'/'gemini-network-probe'
sys.path.insert(0,str(ROOT))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--deployment')
    args=parser.parse_args()
    if not args.deployment:
        (PROBE/'api').mkdir(parents=True,exist_ok=True)
        (PROBE/'.vercel').mkdir(exist_ok=True)
        shutil.copyfile(ROOT/'.vercel'/'project.json',PROBE/'.vercel'/'project.json')
        token=secrets.token_urlsafe(32)
        (PROBE/'token.txt').write_text(token)
        (PROBE/'vercel.json').write_text(json.dumps({'framework':None,'buildCommand':'node build.cjs',
            'outputDirectory':'public','installCommand':'echo probe',
            'env':{'PROBE_TOKEN':token},'functions':{'api/check.js':{'maxDuration':60}}}))
        (PROBE/'package.json').write_text('{"private":true}')
        (PROBE/'.vercelignore').write_text('token.txt\nrequest.json\n')
        (PROBE/'build.cjs').write_text("require('fs').mkdirSync('public',{recursive:true});require('fs').writeFileSync('public/index.html','Temporary authenticated network probe');")
        (PROBE/'api'/'check.js').write_text('''module.exports = async function(req,res) {
  res.setHeader('Cache-Control','no-store');
  if(req.method!=='POST' || req.headers.authorization!=='Bearer '+process.env.PROBE_TOKEN)return res.status(404).end();
  const {key,model}=req.body||{};
  if(typeof key!=='string'||!['gemini-3.8-flash','gemini-3.5-flash-lite'].includes(model))return res.status(400).end();
  const start=Date.now();
  try {
    const r=await fetch('https://generativelanguage.googleapis.com/v1beta/models/'+model+':generateContent',{
      method:'POST',signal:AbortSignal.timeout(30000),headers:{'Content-Type':'application/json','x-goog-api-key':key},
      body:JSON.stringify({contents:[{parts:[{text:'Return JSON {"ok":true}.'}]}],generationConfig:{responseMimeType:'application/json',maxOutputTokens:512,thinkingConfig:{thinkingLevel:'low'}}})});
    const data=await r.json(), candidate=data.candidates?.[0];
    return res.json({network:'Vercel',model,http_status:r.status,provider_status:data.error?.status,finish_reason:candidate?.finishReason,has_output:!!candidate?.content?.parts?.length,seconds:(Date.now()-start)/1000});
  }catch(e){return res.json({network:'Vercel',model,error:e.name,seconds:(Date.now()-start)/1000});}
};''')
        print('Prepared authenticated preview probe. No Gemini key is included in its files.')
        return
    from service.local import load_config
    from service.studio_runtime import configure
    load_config();configure()
    from studio import ai
    token=(PROBE/'token.txt').read_text()
    cli=shutil.which('vercel.cmd') or shutil.which('vercel')
    results=[]
    request_file=PROBE/'request.json'
    try:
        for model in ['gemini-3.8-flash','gemini-3.5-flash-lite']:
            request_file.write_text(json.dumps({'key':ai.key(),'model':model}),encoding='utf-8')
            r=subprocess.run([cli,'curl','/api/check','--deployment',args.deployment,'--',
                '--silent','--show-error','--max-time','50','--request','POST',
                '--header','Content-Type: application/json','--header','Authorization: Bearer '+token,
                '--data-binary','@'+str(request_file)],cwd=PROBE,capture_output=True,timeout=60)
            try:
                result=json.loads(r.stdout)
            except ValueError:
                result={'model':model,'error':'Preview request failed','exit_code':r.returncode,
                        'reason':r.stderr.decode(errors='replace').replace(ai.key(),'[redacted]').replace(token,'[redacted]')[-700:]}
            results.append(result)
            print(json.dumps(result),flush=True)
    finally:
        request_file.unlink(missing_ok=True)
    (ROOT/'artifacts'/'gemini-remote-check.json').write_text(json.dumps(results,indent=2))


if __name__=='__main__':main()
