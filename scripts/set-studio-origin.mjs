import {readFile,writeFile} from 'node:fs/promises';
const origin=new URL(process.argv[2]);
if(origin.protocol!=='https:' || origin.username || origin.password || origin.pathname!=='/' || origin.search || origin.hash) throw new Error('Expected an HTTPS processing origin.');
const config=JSON.parse(await readFile('vercel.json','utf8'));
config.rewrites=(config.rewrites||[]).filter(r=>!r.destination.startsWith('https://') || !r.source.startsWith('/studio/'));
for(const group of ['api','media','oauth','auth','pub','admin']) config.rewrites.push({source:`/studio/${group}/:path*`,destination:`${origin.origin}/studio/${group}/:path*`});
for(const name of ['login','signup','reset','privacy','terms','acceptable-use','healthz']) config.rewrites.push({source:`/studio/${name}`,destination:`${origin.origin}/studio/${name}`});
await writeFile('vercel.json',JSON.stringify(config,null,2)+'\n');
console.log('Connected /studio routes to the processing service.');
