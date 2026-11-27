import {readFile,writeFile,mkdir,cp} from 'node:fs/promises';
let html=await readFile('vendor/peakcut/web/index.html','utf8');
// Keep the preview promise so Analyze can honor a click made while it loads.
html=html.replace('  lookUp(u).then(info =>', '  l.pending = lookUp(u).then(info =>');
// A guest has no password, so a separate Security tab would repeat the Profile pane.
html=html.replace('["security", "Security", "lock", "Password and signing out"]]', '...(S.status.user?.guest ? [] : [["security", "Security", "lock", "Password and signing out"]])]');
// The Projects page has no link field above the list.
html=html.replace('"Paste a link above and the studio will find the best moments and turn them into clips."', '"Paste a link on Create and the studio will find the best moments and turn them into clips."');
// Whole-number axis steps, so an empty or small chart never repeats a label (was 0, 0, 1, 1).
html=html.replace('const peak = Math.max(...daily.map(d => d.tokens), 1), top = peak * 1.15,', 'const peak = Math.max(...daily.map(d => d.tokens), 1), top = 3 * Math.ceil(peak * 1.15 / 3),');
// Escape closes every open menu, including the composer pickers, wherever focus is.
html=html.replace('document.addEventListener("keydown", e => { if (e.key === "Escape") closePops(); });', 'document.addEventListener("keydown", e => { if (e.key === "Escape") { closePops(); closePicks(); } });');
// Account menu: a guest has nothing to sign out of, so offer Log in / Create account instead.
html=html.replace('  p.innerHTML = `${on ? `<div class="who2"><b>${esc(u.name)}</b><span>${esc(u.email)}</span></div>` : ""}', '  const guest = on && u?.guest;\n  p.innerHTML = `${on && !guest ? `<div class="who2"><b>${esc(u.name)}</b><span>${esc(u.email)}</span></div>` : ""}');
html=html.replace('    ${on ? `<button class="danger" data-act="logout">${ic("signout")}Sign out</button>` : ""}`;', '    ${guest ? `<a href="/studio/login">${ic("user")}Log in</a><a href="/studio/signup">${ic("user")}Create account</a>` : on ? `<button class="danger" data-act="logout">${ic("signout")}Sign out</button>` : ""}`;');
html=html.replace('.pop.menu button{display:flex;', '.pop.menu a{text-decoration:none}.pop.menu button,.pop.menu a{display:flex;').replace('.pop.menu button:hover{', '.pop.menu button:hover,.pop.menu a:hover{').replace('.pop.menu button svg{', '.pop.menu button svg,.pop.menu a svg{');
// Guest workspaces have no registered email or password to manage.
// Profile page: account details when signed in, a log-in prompt for guest workspaces.
html=html.replace('async function drawSettings() {', `function profilePane(me) {
  const creators = (S.creators || []).length, videos = (S.jobs || []).length;
  const apps = Object.values(S.status.connect || {}).filter(Boolean).length, ai = S.status.ai || {};
  const stats = \`<div class="pf-stats">
      <div><b>\${creators}</b><span>Creators</span></div><div><b>\${videos}</b><span>Videos</span></div>
      <div><b>\${apps}</b><span>Connected apps</span></div><div><b>\${(ai.today_calls || 0).toLocaleString()}</b><span>AI calls today</span></div></div>\`;
  if (me.guest) return \`<section class="set-sec pf-card pf-guest"><div class="pf-head"><span class="pf-pic pf-anon">\${ic("user")}</span>
      <div class="pf-id"><h2>You're not signed in</h2><p>You're using a private guest workspace saved in this browser. Log in to use your Shortlist account on any device.</p></div></div>
      <div class="pf-actions"><a class="btn primary" href="/studio/login">Log in</a><a class="btn" href="/studio/signup">Create account</a></div></section>
    <section class="set-sec pf-card"><h3 class="pf-sub">This browser's workspace</h3>\${stats}<p class="help pf-note">Clearing this browser's cookies removes access to this workspace.</p></section>\`;
  const joined = me.created_at ? new Date(me.created_at * 1000).toLocaleDateString([], {day: "numeric", month: "long", year: "numeric"}) : "";
  const method = me.google ? \`Google\${me.has_password ? " and password" : ""}\` : "Email and password";
  return \`<section class="set-sec pf-card"><div class="pf-head">\${meAvatar(me).replace('class="avatar me-pic"', 'class="avatar pf-pic"')}
      <div class="pf-id"><h2>\${esc(me.name)}</h2><p>\${esc(me.email)}</p>
        <div class="pf-tags">\${me.verified === false ? '<span class="pill warn">Email not confirmed</span>' : \`<span class="pill ok">\${ic("check")}Email confirmed</span>\`}\${me.is_admin ? \`<span class="pill">\${ic("shield")}Admin</span>\` : ""}</div></div>
      <div class="pf-actions"><a class="btn" href="\${pathFor("settings", "security")}" data-act="settab" data-k="security">\${ic("lock")}Security</a><button class="btn" data-act="logout">\${ic("signout")}Sign out</button></div></div></section>
    <section class="set-sec pf-card"><h3 class="pf-sub">Account details</h3><dl class="pf-grid">
      <div><dt>Name</dt><dd>\${esc(me.name)}</dd></div><div><dt>Email</dt><dd>\${esc(me.email)}</dd></div>
      <div><dt>Sign-in method</dt><dd>\${method}</dd></div><div><dt>Account type</dt><dd>\${me.is_admin ? "Admin" : "Standard"}</dd></div>
      \${joined ? \`<div><dt>Member since</dt><dd>\${joined}</dd></div>\` : ""}</dl>
      \${me.google ? '<p class="help pf-note">Your name and picture come from your Google account.</p>' : ""}</section>
    <section class="set-sec pf-card"><h3 class="pf-sub">Your workspace</h3>\${stats}</section>\`;
}
async function drawSettings() {`);
// Guests have no password to manage; a direct Security link shows the log-in prompt instead.
html=html.replace('    if (tab === "profile") {', `    if (me.guest && tab === "security") { body.innerHTML = profilePane(me); return; }
    if (tab === "profile") { body.innerHTML = profilePane(me); }
    if (tab === "profile-legacy") {`);
// The guest's Profile tab is about signing in.
html=html.replace('["profile", "Profile", "user", "Your name, email and how you sign in"]', '["profile", "Profile", "user", S.status.user?.guest ? "Log in or create an account" : "Your name, email and how you sign in"]');
const roots='app|api|media|oauth|auth|login|signup|reset|brand|assets|pub|admin|privacy|terms|acceptable-use|healthz|favicon\\.ico';
const local=new RegExp('(["\'`=\\(])/(?=(?:'+roots+')(?:[/"\'`?\\s\\)<]|$))','g');
html=html.replace(local,(_,lead)=>lead+'/studio/');
html=html.replace(/\\\/(?=(?:app|api|media|oauth|auth|admin)\\\/)/g,'\\/studio\\/');
html=html.replaceAll('{{SHORTLIST_RESEARCH_URL}}','/#channel-planner');
html=html.replace('href="/"','href="/studio/"');
html=html.replace('location.href = "/"','location.href = "/studio/"');
html=html.replace('status:{styles:{}, layouts:{}}', 'status:{styles:{bounce:"Bounce",hype:"Hype",clean:"Clean"},layouts:{blur:"Full frame + blurred fill",zoom:"Zoomed in + blurred fill",crop:"Fill screen"}}');
html=html.replace('try { S.status = await api("/studio/api/status"); } catch {}', 'try { S.status = await api("/studio/api/status"); } catch {S.status.offline=true;}');
html=html.replace('async function api(path, opt) {', 'let finishStudioBoot; const studioBoot = new Promise(resolve => {finishStudioBoot=resolve;});\nasync function api(path, opt) {\n  if(!path.startsWith("/studio/api/status")) await studioBoot;');
html=html.replace('const r = await fetch(path, opt);', `const previewRequest = path.startsWith("/studio/api/preview?");
  const slowRequest = previewRequest || (opt?.method && opt.method !== "GET");
  let r;
  try {
    r = await fetch(path, {...opt, signal:opt?.signal || AbortSignal.timeout(slowRequest ? 60000 : 15000)});
  } catch (error) {
    if (error.name === "TimeoutError" || error.name === "AbortError" && !opt?.signal?.aborted) {
      throw new Error(previewRequest
        ? "Checking this video took too long. Remove the link and paste it again, or upload the video file."
        : opt?.method && opt.method !== "GET"
          ? "The server has not confirmed this request yet. Check Projects before trying again."
          : "The processing service took too long to respond. Please try again shortly.");
    }
    throw error;
  }`);
html=html.replace('if (r.status === 401) { location.href = "/studio/login"; throw new Error("Please sign in."); }', 'if (r.status === 401) throw new Error("Reload this page to reconnect your private workspace.");');
html=html.replace('(async () => {\n  try { S.status', '(async () => {\n  S.status.connecting=true; go("overview",null,true);\n  try { S.status');
html=html.replace('catch {S.status.offline=true;}','catch {S.status.offline=true;} finally {S.status.connecting=false;finishStudioBoot();}');
html=html.replace('put($("#vbanner"), toolBar ?', 'put($("#vbanner"), S.status.connecting ? `<div class="vb" role="status">Connecting to video processing… You can explore the studio.</div>` : S.status.offline ? `<div class="vb" role="status">Video processing is offline. You can explore the studio; connect processing to create or load videos.</div>` : toolBar ?');
html=html.replace('<nav class="nav" id="nav"','<a class="shortlist-research" href="/#workspace"><span>←</span><b>Shortlist workspace</b></a><nav class="nav" id="nav"');
await writeFile('web/creator-studio.html',html);
await mkdir('web/studio-assets',{recursive:true});
await cp('vendor/peakcut/web/brand','web/studio-brand',{recursive:true});
for(const name of ['shortlist.css','gradient-ascii.js','ascii.js','editorial.js']) await cp('vendor/peakcut/web/'+name,'web/studio-assets/'+name);
// Auth, password reset and admin pages use this stylesheet directly from the
// processing service. Keep the same canonical theme on those pages, too.
const themeMarker='\n/* Shortlist shared theme */\n';
const baseTheme=(await readFile('vendor/peakcut/web/shortlist.css','utf8')).replace(/\r\n/g,'\n').split(themeMarker)[0];
const sharedTheme=(await readFile('web/app-theme.css','utf8')).replace(/\r\n/g,'\n').replace(/^@import[^\n]+\n/,'');
const controlsCSS=(await readFile('web/controls.css','utf8')).replace(/\r\n/g,'\n');
const themedCSS=baseTheme+themeMarker+sharedTheme+'\n'+controlsCSS;
await writeFile('vendor/peakcut/web/shortlist.css',themedCSS);
await writeFile('web/studio-assets/shortlist.css',themedCSS);
console.log('Exported the actual Creator Studio page. No sample workspace or mock API.');
await import('./unify-app.mjs');
