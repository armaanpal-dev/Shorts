import {cp, mkdir, writeFile} from 'node:fs/promises';
// Export against the vendored processing UI locally. Vercel receives the
// generated browser files; backend/vendor files are deliberately not uploaded.
if (!process.env.VERCEL) await import('../scripts/export-creator-studio.mjs');
let api = (process.env.SHORTLIST_API_URL || '').replace(/\/$/, '');
if (process.env.VERCEL && !api && process.env.SHORTLIST_ALLOW_UNCONNECTED !== '1') throw new Error('Set SHORTLIST_API_URL to your deployed processing-service origin before deploying to Vercel. To publish the interface before connecting processing, explicitly set SHORTLIST_ALLOW_UNCONNECTED=1.');
if (process.env.VERCEL && !api) console.warn('Publishing interface only: video generation stays unavailable until SHORTLIST_API_URL is configured.');
if (api) {
  const parsed = new URL(api);
  if (parsed.protocol !== 'https:' || parsed.username || parsed.password || parsed.search || parsed.hash || parsed.pathname !== '/') {
    throw new Error('SHORTLIST_API_URL must be an HTTPS origin without credentials, a path, or query parameters.');
  }
  api = parsed.origin;
}
await mkdir('dist', {recursive:true});
await cp('web/favicon.svg', 'dist/favicon.svg');
await cp('web/app-theme.css', 'dist/app-theme.css');
await cp('web/creator-studio.html','dist/creator-studio.html');
await mkdir('dist/studio',{recursive:true});
await cp('web/studio-assets','dist/studio/assets',{recursive:true});
await cp('web/studio-brand','dist/studio/brand',{recursive:true});
for (const name of ['index.html','workspace.js','styles.css','studio.css','studio-nav.js','shared.js','app.js','channel-ai.js','account.html','account.js','account.css','youtube.js','youtube.css','privacy.html','terms.html','legal.css']) await cp(`web/${name}`, `dist/${name}`);
// Also unify the physical account page; hosts may prefer files over rewrites.
await cp('web/index.html', 'dist/account.html');
await writeFile('dist/config.js', `window.SHORTLIST_CONFIG = ${JSON.stringify({apiBase:api})};\n`);
console.log('Built static web app in dist/');
