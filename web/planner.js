'use strict';
// Channel planner, step 1 (Plan) of Plan -> Connect -> Pick -> Make -> Schedule.
(() => {
const STEPS = ['Searching what’s viral now…', 'Scanning YouTube…', 'Studying top channels…', 'Writing your channel package…', 'Checking handles…'];
const PARTIAL = 'Some research didn’t finish (AI limit reached). Results so far are shown.';
let memoryToken = '', memoryTask = '', estimate = null, estimateTimer = null;
const LOST_LIMIT = 120000;
let current = null, currentId = null, busy = false;

function store(key, value) {
  try {
    if (value === undefined) return localStorage.getItem(key);
    if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, value);
  } catch {}
  return null;
}
function token() {
  let value = store('planner-token') || memoryToken;
  if (!/^[A-Za-z0-9_-]{48}$/.test(value || '')) {
    const chars = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-';
    const bytes = crypto.getRandomValues(new Uint8Array(48));
    value = Array.from(bytes, b => chars[b & 63]).join('');
    store('planner-token', value);
  }
  memoryToken = value;
  return value;
}
function savedTask() { const t = store('planner-task') || memoryTask; return /^[a-f0-9]{32}$/.test(t || '') ? t : ''; }
function rememberTask(task) { memoryTask = task || ''; store('planner-task', task || null); }
function call(path, body, method = 'POST', timeout = 20000) {
  const options = {method, headers:{Authorization:'Bearer ' + token()}};
  if (body !== undefined) options.body = JSON.stringify(body);
  return request(path, options, null, timeout);
}
function safeUrl(url) {
  try { const u = new URL(String(url)); return u.protocol === 'https:' ? u.href : ''; } catch { return ''; }
}
function link(url, text) {
  const href = safeUrl(url);
  return href ? `<a href="${escapeHTML(href)}" target="_blank" rel="noopener noreferrer">${escapeHTML(text || href)} <span aria-hidden="true">↗</span></a>` : escapeHTML(text || '');
}
const num = value => Number.isFinite(Number(value)) && value !== null && value !== '' ? Number(value).toLocaleString() : '—';
const list = items => (items || []).length ? `<ul>${items.map(i => `<li>${escapeHTML(i)}</li>`).join('')}</ul>` : '<p class="pl-empty">Nothing found yet.</p>';
function setError(message) { const node = $('#planner-error'); node.textContent = message || ''; node.hidden = !message; }
function setBusy(value) {
  busy = value;
  $('#planner-find').disabled = value;
  $('#planner-find').textContent = value ? 'Researching…' : 'Find my channel';
}

async function refreshEstimate() {
  const interest = $('#planner-interest').value.trim();
  try {
    estimate = await call('/api/planner/estimate', {interest});
    $('#planner-estimate').textContent = `Uses about ${Number(estimate.percent_of_daily) || 0}% of today's free AI limit.`;
  } catch { estimate = null; }
}

function renderSteps(message, done, node = $('#planner-steps'), base = STEPS) {
  const steps = base.slice();
  if (message && !steps.includes(message) && !done) steps.push(message);
  const at = done ? steps.length : Math.max(0, steps.indexOf(message));
  node.innerHTML = steps.map((s, i) => `<li class="${i < at ? 'done' : i === at ? 'now' : ''}"><span aria-hidden="true">${i < at ? '✓' : i === at ? '•' : '○'}</span>${escapeHTML(s)}</li>`).join('');
}

// Shared polling with the lost-connection notice: retrying after 3 failures, Retry after about 2 minutes.
const runs = {};
function watchTask(key, path, task, h) {
  clearTimeout(runs[key]?.timer);
  const run = {}; runs[key] = run;
  let failures = 0, failedSince = 0;
  const node = h.lost;
  const lost = on => { node.hidden = !on; if (on && !node.querySelector('button')) node.textContent = 'Lost connection, retrying…'; };
  node.textContent = ''; lost(false);
  const tick = async () => {
    if (runs[key] !== run) return;
    try {
      const data = await call(path, {task_id:task});
      if (runs[key] !== run) return;
      failures = 0; failedSince = 0; lost(false);
      if (data.status === 'processing') { h.progress(data.message); run.timer = setTimeout(tick, 2000); return; }
      h.done(data);
    } catch (error) {
      if (runs[key] !== run) return;
      if (error.status === 404 || error.status === 401) { h.gone(error); return; }
      failures++;
      if (!failedSince) failedSince = Date.now();
      if (failures >= 3) lost(true);
      if (Date.now() - failedSince > LOST_LIMIT) {
        h.stopped();
        node.hidden = false;
        node.innerHTML = `${escapeHTML(h.lostText)} <button type="button" class="secondary" data-pl-retry>Retry</button>`;
        return;
      }
      run.timer = setTimeout(tick, 4000);
    }
  };
  tick();
}

async function start(confirmed = false) {
  if (busy) return;
  const interest = $('#planner-interest').value.trim();
  setError('');
  if (!confirmed && estimate && estimate.percent_of_daily > 50) {
    const ok = await showPopup({title:'This is a big one', message:`This plan uses about ${estimate.percent_of_daily}% of today's free AI limit. Go ahead?`, confirmLabel:'Yes, plan my channel', cancelLabel:'Not now'});
    if (!ok) return;
    confirmed = true;
  }
  setBusy(true);
  try {
    const started = await call('/api/planner/start', {interest, confirm:confirmed}, 'POST', 30000);
    rememberTask(started.task_id);
    $('#planner-results').hidden = true;
    poll(started.task_id);
  } catch (error) {
    setBusy(false);
    if (error.status === 409) {
      const ok = await showPopup({title:'This is a big one', message:`This plan uses ${estimate ? 'about ' + estimate.percent_of_daily + '%' : 'a large share'} of today's free AI limit. Go ahead?`, confirmLabel:'Yes, plan my channel', cancelLabel:'Not now'});
      if (ok) return start(true);
    } else if (error.status === 429) {
      setError('You have used today’s free AI planning. Please come back tomorrow, or try Quick ideas below.');
    } else setError(error.message);
  }
}

function poll(task) {
  setBusy(true);
  $('#planner-progress').hidden = false;
  renderSteps('', false);
  const end = () => { rememberTask(null); setBusy(false); $('#planner-progress').hidden = true; };
  watchTask('plan', '/api/planner/status', task, {
    lost: $('#planner-lost'), lostText: 'We lost the connection. Your plan is still saved.',
    progress: message => renderSteps(message, false),
    done: data => {
      end();
      if (data.status === 'failed' || !data.result) { setError(data.message || 'The plan could not be finished. Please try again.'); return; }
      currentId = null;
      render(data.result);
    },
    gone: () => { end(); setError('That plan is no longer available. Start a new one.'); },
    stopped: () => setBusy(false),
  });
}

function badge(status) {
  if (status === 'appears_free') return '<span class="pl-badge free">appears free</span>';
  if (status === 'taken') return '<span class="pl-badge taken">taken</span>';
  return '<span class="pl-badge unknown">couldn\'t check</span>';
}
function card(title, body, extra = '') { return `<article class="research-card pl-card"${extra}><h3>${title}</h3>${body}</article>`; }

function render(pkg) {
  current = pkg;
  const niche = pkg.niche || {}, f = pkg.formula || {}, plan = pkg.posting_plan || {};
  const names = pkg.names || [], chosen = Number.isInteger(pkg.chosen_name) ? pkg.chosen_name : 0;
  const evidence = items => (items || []).length ? `<div class="research-sources"><strong>Evidence</strong>${items.map(s => link(s.url, s.title)).join('')}</div>` : '';
  const partial = pkg.status === 'partial' || (pkg.warnings || []).length;
  const videos = (pkg.example_videos || []).filter(v => safeUrl(v.url));
  const thumb = v => /^[A-Za-z0-9_-]{11}$/.test(v.video_id || '') ? `<img src="https://i.ytimg.com/vi/${v.video_id}/mqdefault.jpg" alt="" loading="lazy">` : '';
  $('#planner-results').innerHTML = `
    ${partial ? `<div class="pl-warn" role="status"><strong>${escapeHTML(PARTIAL)}</strong>${(pkg.warnings || []).length ? `<ul>${pkg.warnings.map(w => `<li>${escapeHTML(w)}</li>`).join('')}</ul>` : ''}</div>` : ''}
    ${card('Niche + why', `<p class="pl-niche">${escapeHTML(niche.name)}</p><p>${escapeHTML(niche.why)}</p>${evidence(niche.evidence)}`)}
    ${card('The formula', `<div class="pl-grid"><div><h4>Topics</h4>${list(f.topics)}</div><div><h4>Title patterns</h4>${list(f.title_patterns)}</div></div>
      <dl class="pl-facts"><div><dt>Length</dt><dd>${escapeHTML(f.video_length || '—')}</dd></div><div><dt>Rhythm</dt><dd>${escapeHTML(f.posting_rhythm || '—')}</dd></div><div><dt>Thumbnails</dt><dd>${escapeHTML(f.thumbnail_style || '—')}</dd></div></dl>${evidence(f.evidence)}`)}
    ${card('Name &amp; handle', names.length ? `<p class="pl-hint">Pick the one you like. Check the handle on YouTube before you create the channel.</p><div class="pl-names" role="radiogroup" aria-label="Channel name">${names.map((n, i) => `<label class="pl-name"><input type="radio" name="planner-name" value="${i}" ${i === chosen ? 'checked' : ''}><span><strong>${escapeHTML(n.name)}</strong><small>@${escapeHTML(n.handle)} ${badge(n.handle_status)}</small>${n.reason ? `<em>${escapeHTML(n.reason)}</em>` : ''}</span></label>`).join('')}</div>` : '<p class="pl-empty">No names yet. Try Research again.</p>')}
    ${card('Description', `<textarea id="planner-description" rows="6" maxlength="1000" aria-label="Channel description">${escapeHTML(pkg.description)}</textarea><div class="pl-row"><button type="button" class="secondary" data-pl="copy-description">Copy description</button><span class="pl-msg" role="status"></span></div>`)}
    ${card('Keywords', `<div class="pl-chips">${(pkg.keywords || []).map(k => `<span class="pl-chip">${escapeHTML(k)}</span>`).join('') || '<p class="pl-empty">No keywords yet.</p>'}</div><div class="pl-row"><button type="button" class="secondary" data-pl="copy-keywords">Copy all</button><span class="pl-msg" role="status"></span></div>`)}
    ${card('Links', (pkg.links || []).length ? `<ul class="pl-links">${pkg.links.map(l => `<li><strong>${escapeHTML(l.label)}</strong> ${escapeHTML(l.suggestion)}</li>`).join('')}</ul>` : '<p class="pl-empty">No link ideas yet.</p>')}
    ${card('Banner &amp; profile picture ideas', `<dl class="pl-facts"><div><dt>Banner</dt><dd>${escapeHTML(pkg.banner_idea || '—')}</dd></div><div><dt>Profile picture</dt><dd>${escapeHTML(pkg.avatar_idea || '—')}</dd></div></dl>`)}
    ${card('Posting plan', `<dl class="pl-facts"><div><dt>Shorts per day</dt><dd>${num(plan.shorts_per_day)}</dd></div><div><dt>Long videos per week</dt><dd>${num(plan.long_per_week)}</dd></div><div><dt>Best times</dt><dd>${escapeHTML(plan.best_times_hint || '—')}</dd></div></dl><p class="pl-hint">Based on ${escapeHTML(plan.basis || 'similar channels')}.</p>`)}
    ${card('Example viral videos', videos.length ? `<div class="pl-videos">${videos.map(v => `<a class="pl-video" href="${escapeHTML(safeUrl(v.url))}" target="_blank" rel="noopener noreferrer">${thumb(v)}<span><strong>${escapeHTML(v.title)}</strong><small>${num(v.views)} views · ${num(v.views_per_day)} views/day</small></span></a>`).join('')}</div>` : '<p class="pl-empty">No YouTube examples were found for this niche.</p>')}
    ${card('Other niches to consider', (pkg.alternatives || []).length ? `<div class="pl-alts">${pkg.alternatives.map(a => `<button type="button" class="secondary pl-alt" data-pl="alt" data-niche="${escapeHTML(a.niche)}"><strong>${escapeHTML(a.niche)}</strong><small>${escapeHTML(a.why)}</small></button>`).join('')}</div>` : '<p class="pl-empty">No other niches suggested.</p>')}
    <div class="pl-actions">
      <form class="pl-save" id="planner-save-form" hidden><label for="planner-save-name">Name this package</label><div class="planner-input"><input id="planner-save-name" maxlength="80" required value="${escapeHTML((names[chosen] || {}).name || niche.name || 'My channel')}"><button type="submit">Save</button><button type="button" class="secondary" data-pl="save-cancel">Cancel</button></div></form>
      <div class="pl-row"><button type="button" data-pl="save" class="pl-primary">Save package</button><button type="button" class="secondary" data-pl="again">Research again</button><span class="pl-msg" id="planner-save-msg" role="status"></span></div>
    </div>`;
  $('#planner-results').hidden = false;
}

function collect() {
  const pkg = {...current};
  const picked = $('#planner-results input[name="planner-name"]:checked');
  if (picked) pkg.chosen_name = Number(picked.value);
  const d = $('#planner-description'); if (d) pkg.description = d.value;
  return pkg;
}
async function copy(text, button) {
  const msg = button.parentElement.querySelector('.pl-msg');
  try { await navigator.clipboard.writeText(text); msg.textContent = 'Copied.'; } catch { msg.textContent = 'Select the text and copy it by hand.'; }
}

async function loadSaved() {
  const root = $('#planner-saved');
  root.innerHTML = '<p class="pl-hint">Loading…</p>';
  try {
    const data = await call('/api/planner/packages', undefined, 'GET');
    root.innerHTML = `<h3>Saved packages</h3>` + (data.packages.length ? `<ul>${data.packages.map(p => `<li data-id="${escapeHTML(p.id)}"><span><strong>${escapeHTML(p.name)}</strong><small>${escapeHTML(new Date(p.updated * 1000).toLocaleString())}</small></span><span class="pl-row"><button type="button" class="secondary" data-pl="open">Open</button><button type="button" class="secondary" data-pl="delete">Delete</button></span></li>`).join('')}</ul>` : '<p class="pl-empty">Nothing saved yet. Run the planner, then choose Save package.</p>');
    root._packages = data.packages;
  } catch (error) { root.innerHTML = `<p class="pl-empty">${escapeHTML(error.message)}</p>`; }
}

$('#planner-progress').addEventListener('click', event => { if (event.target.closest('[data-pl-retry]')) { const t = savedTask(); if (t) poll(t); } });
$('#channel-planner').addEventListener('click', event => {
  if (!event.target.closest('[data-pl-step="connect"]')) return;
  const target = $('#planner-connect'); target.scrollIntoView({behavior:'smooth', block:'start'}); target.focus({preventScroll:true});
});
$('#planner-form').addEventListener('submit', event => { event.preventDefault(); start(); });
$('#planner-interest').addEventListener('input', () => { clearTimeout(estimateTimer); estimateTimer = setTimeout(refreshEstimate, 400); });
$('#planner-saved-toggle').addEventListener('click', event => {
  const root = $('#planner-saved'), open = root.hidden;
  root.hidden = !open; event.currentTarget.setAttribute('aria-expanded', String(open));
  if (open) loadSaved();
});
$('#planner-saved').addEventListener('click', async event => {
  const button = event.target.closest('button[data-pl]'); if (!button) return;
  const id = button.closest('li').dataset.id, pkg = ($('#planner-saved')._packages || []).find(p => p.id === id);
  if (!pkg) return;
  if (button.dataset.pl === 'open') { currentId = id; render(pkg.package); $('#planner-results').scrollIntoView({behavior:'smooth', block:'start'}); return; }
  if (!await showPopup({title:'Delete this package?', message:`“${pkg.name}” will be removed. This can’t be undone.`, confirmLabel:'Delete', destructive:true})) return;
  try { await call('/api/planner/packages/delete', {id}); if (currentId === id) currentId = null; loadSaved(); }
  catch (error) { toast(error.message); }
});
$('#planner-results').addEventListener('click', event => {
  const button = event.target.closest('button[data-pl]'); if (!button) return;
  const act = button.dataset.pl;
  if (act === 'copy-description') return copy($('#planner-description').value, button);
  if (act === 'copy-keywords') return copy((current.keywords || []).join(', '), button);
  if (act === 'alt') { $('#planner-interest').value = button.dataset.niche; refreshEstimate().then(() => start()); return; }
  if (act === 'again') { $('#planner-interest').value = current?.interest || $('#planner-interest').value; refreshEstimate().then(() => start()); return; }
  if (act === 'save') { const form = $('#planner-save-form'); form.hidden = false; $('#planner-save-name').focus(); return; }
  if (act === 'save-cancel') $('#planner-save-form').hidden = true;
});
$('#planner-results').addEventListener('submit', async event => {
  if (event.target.id !== 'planner-save-form') return;
  event.preventDefault();
  const form = event.target, msg = $('#planner-save-msg'), name = $('#planner-save-name').value.trim();
  if (!name) return;
  try {
    const body = {name, package:collect()}; if (currentId) body.id = currentId;
    const saved = await call('/api/planner/packages', body);
    currentId = saved.id; current = body.package;
    form.hidden = true; msg.textContent = 'Saved. Find it under Saved packages.';
    if (!$('#planner-saved').hidden) loadSaved();
  } catch (error) { msg.textContent = error.message; }
});

// Steps 2 and 3: Connect (channel switcher, profile, linked plan) and Pick (suggested source videos).
const PICK_STEPS = ['Reading your channel…', 'Scanning YouTube…', 'Ranking candidates…'];
const flow = {channel:null, items:[], selected:new Map(), profile:null, estimate:null, busy:false};
window.ShortlistFlow = {selected:[], activeChannel:null};
function channels() {
  try { const m = JSON.parse(store('yt-connections') || '{}'); return m && typeof m === 'object' && !Array.isArray(m) ? m : {}; } catch { return {}; }
}
function pickError(message) { const n = $('#pl-error'); n.textContent = message || ''; n.hidden = !message; }
function needsReconnect(error) {
  if (error?.status !== 401 || !error.data?.reconnect) return false;
  $('#pl-reconnect').hidden = false;
  return true;
}
function stepState(step, on) {
  const b = $(`[data-pl-step="${step}"]`); if (!b) return;
  b.disabled = !on;
  const hint = b.querySelector('.pl-step-hint'); if (hint) hint.hidden = on;
}
function publishFlow() {
  const selected = [...flow.selected.values()].map(s => ({...s.item, rights_confirmed:s.rights}));
  window.ShortlistFlow = {selected, activeChannel:flow.channel ? {...flow.channel} : null};
  const n = selected.length;
  $('#pl-count').textContent = `${n} selected`;
  $('#pl-make').textContent = `Make Shorts from ${n} selected`;
  $('#pl-make').disabled = !n;
  $('#pl-make-bar').hidden = !flow.items.length;
  stepState('make', n > 0);
  window.dispatchEvent(new CustomEvent('shortlist:selected', {detail:window.ShortlistFlow}));
}

function renderSwitcher() {
  const map = channels(), ids = Object.keys(map), select = $('#pl-channel');
  let active = store('yt-active');
  if (!map[active]) active = ids[0] || '';
  select.innerHTML = ids.length ? ids.map(id => `<option value="${escapeHTML(id)}" ${id === active ? 'selected' : ''}>${escapeHTML(map[id].title || id)}${map[id].handle ? ' (' + escapeHTML(map[id].handle) + ')' : ''}</option>`).join('')
    : '<option value="">No channel connected yet</option>';
  select.disabled = !ids.length;
  setChannel(active);
}
function setChannel(id) {
  const entry = channels()[id];
  const same = !!id && flow.channel?.channel_id === id;
  flow.channel = entry && typeof entry.connection_id === 'string' ? {channel_id:id, ...entry} : null;
  if (flow.channel) store('yt-active', id);
  stepState('pick', !!flow.channel);
  $('#pl-pick').hidden = !flow.channel;
  if (same && flow.profile) return publishFlow();
  flow.items = []; flow.selected.clear(); flow.profile = null;
  $('#pl-results').innerHTML = ''; $('#pl-reconnect').hidden = true; pickError('');
  publishFlow();
  if (!flow.channel) {
    $('#pl-channel-card').innerHTML = '<p class="pl-hint">Connect your YouTube channel below to get video ideas made for it.</p>';
    $('#pl-profile').hidden = true;
    return;
  }
  loadProfile(false);
  const task = store('pick-task');
  if (/^[a-f0-9]{32}$/.test(task || '') && store('pick-task-channel') === id) pollPick(task); else loadLatest();
}

function channelCard(profile) {
  const c = (profile && profile.channel) || {}, ch = flow.channel;
  const thumb = safeUrl(ch.thumbnail), handle = String(c.handle || ch.handle || '');
  return `<article class="research-card pl-card pl-channel-card">${thumb ? `<img src="${escapeHTML(thumb)}" alt="" class="pl-avatar">` : ''}<div><h3>${escapeHTML(c.title || ch.title || 'Your channel')}</h3>
    <p class="pl-hint">${handle ? escapeHTML(handle.startsWith('@') ? handle : '@' + handle) + ' · ' : ''}${c.subscribers == null ? 'Connected channel' : num(c.subscribers) + ' subscribers'}</p></div></article>`;
}
async function loadProfile(refresh) {
  const ch = flow.channel; if (!ch) return;
  $('#pl-channel-card').innerHTML = channelCard(null);
  const node = $('#pl-profile');
  node.hidden = false; node.innerHTML = `<p class="pl-hint">${refresh ? 'Refreshing your channel profile…' : 'Reading your channel…'}</p>`;
  try {
    const body = {connection_id:ch.connection_id}; if (refresh) body.refresh = true;
    const profile = await call('/api/channel/profile', body, 'POST', 60000);
    if (flow.channel === ch) renderProfile(profile);
  } catch (error) {
    if (flow.channel !== ch) return;
    node.innerHTML = needsReconnect(error) ? '' : `<p class="pl-empty">${escapeHTML(error.message)}</p><div class="pl-row"><button type="button" class="secondary" data-pl-flow="refresh">Try again</button></div>`;
  }
}
function renderProfile(p) {
  flow.profile = p;
  $('#pl-channel-card').innerHTML = channelCard(p);
  const hours = (p.best_hours || []).map(h => `<span class="pl-chip">${escapeHTML(h)}</span>`).join('');
  const basis = p.best_hours_basis === 'your channel' ? 'Based on your channel' : 'Based on similar channels';
  $('#pl-profile').innerHTML = card('Your channel profile', `
    ${p.is_new ? '<p class="pl-hint">Your channel is new, so this comes from your linked plan. Link one below if you have one.</p>' : ''}
    <dl class="pl-facts"><div><dt>Niche</dt><dd>${escapeHTML(p.niche || '—')}</dd></div><div><dt>Audience</dt><dd>${escapeHTML(p.audience || '—')}</dd></div></dl>
    <h4>What works</h4>${list(p.what_works)}
    <h4>Best hours to post</h4><div class="pl-chips">${hours || '<p class="pl-empty">Not known yet.</p>'}</div><p class="pl-hint" id="pl-hours-basis">${basis}${p.best_hours_tz === 'utc' ? ' (UTC)' : ' (your local time)'}.</p>
    <form class="pl-link-form" id="pl-link-form"><label for="pl-package">Link a saved plan</label><div class="planner-input"><select id="pl-package"><option value="">Loading saved plans…</option></select><button type="submit" class="secondary">Link plan</button></div><span class="pl-msg" id="pl-link-msg" role="status"></span></form>
    <div class="pl-row"><button type="button" class="secondary" data-pl-flow="refresh">Refresh profile</button></div>`);
  loadPackages(p.package_id);
}
async function loadPackages(linked) {
  const select = $('#pl-package'); if (!select) return;
  try {
    const data = await call('/api/planner/packages', undefined, 'GET');
    select.innerHTML = data.packages.length ? '<option value="">Choose a saved plan</option>' + data.packages.map(p => `<option value="${escapeHTML(p.id)}" ${p.id === linked ? 'selected' : ''}>${escapeHTML(p.name)}</option>`).join('')
      : '<option value="">No saved plans yet. Save one in step 1.</option>';
  } catch (error) { select.innerHTML = `<option value="">${escapeHTML(error.message)}</option>`; }
}
async function linkPackage(event) {
  event.preventDefault();
  const id = $('#pl-package').value, msg = $('#pl-link-msg'), ch = flow.channel;
  if (!id) { msg.textContent = 'Choose a saved plan first.'; return; }
  msg.textContent = 'Linking…';
  try {
    const profile = await call('/api/channel/link-package', {connection_id:ch.connection_id, package_id:id}, 'POST', 60000);
    if (flow.channel !== ch) return;
    renderProfile(profile); $('#pl-link-msg').textContent = 'Plan linked. Your profile is updated.';
  } catch (error) { if (!needsReconnect(error)) msg.textContent = error.message; }
}

const size = () => Number(($('input[name="pl-size"]:checked') || {}).value) === 14 ? 14 : 7;
async function pickEstimate() {
  try {
    flow.estimate = await call('/api/suggestions/estimate', {size:size()});
    $('#pl-estimate').textContent = `Uses about ${Number(flow.estimate.percent_of_daily) || 0}% of today's free AI limit.`;
  } catch { flow.estimate = null; $('#pl-estimate').textContent = ''; }
}
function pickBusy(on) { flow.busy = on; $('#pl-find').disabled = on; $('#pl-find').textContent = on ? 'Finding videos…' : 'Find videos'; }
const bigOne = percent => showPopup({title:'This is a big one', message:`Finding these videos uses ${Number(percent) ? 'about ' + Number(percent) + '%' : 'a large share'} of today's free AI limit. Go ahead?`, confirmLabel:'Yes, find videos', cancelLabel:'Not now'});
async function findVideos(confirmed = false) {
  const ch = flow.channel; if (flow.busy || !ch) return;
  pickError(''); $('#pl-reconnect').hidden = true;
  const pct = Number(flow.estimate?.percent_of_daily) || 0;
  if (!confirmed && pct > 50) { if (!await bigOne(pct)) return; confirmed = true; }
  pickBusy(true);
  try {
    const started = await call('/api/suggestions/start', {connection_id:ch.connection_id, size:size(), confirm:confirmed}, 'POST', 30000);
    store('pick-task', started.task_id); store('pick-task-channel', ch.channel_id);
    pollPick(started.task_id);
  } catch (error) {
    pickBusy(false);
    if (error.status === 409 && error.data?.needs_confirm) { if (await bigOne(error.data.percent)) findVideos(true); }
    else if (error.status === 429) pickError('You have used today’s free AI suggestions. Please come back tomorrow.');
    else if (!needsReconnect(error)) pickError(error.message);
  }
}
function pollPick(task) {
  const ch = flow.channel;
  pickBusy(true);
  $('#pl-progress').hidden = false;
  renderSteps('', false, $('#pl-steps'), PICK_STEPS);
  const end = () => { store('pick-task', null); pickBusy(false); $('#pl-progress').hidden = true; };
  watchTask('pick', '/api/suggestions/status', task, {
    lost: $('#pl-lost'), lostText: 'We lost the connection. Your videos are still being found.',
    progress: message => renderSteps(message, false, $('#pl-steps'), PICK_STEPS),
    done: data => {
      end();
      if (flow.channel !== ch) return;
      if (data.status === 'failed' || !data.result) {
        if (/reconnect/i.test(data.message || '')) $('#pl-reconnect').hidden = false;
        else pickError(data.message || 'The suggestions could not be finished. Please try again.');
        return;
      }
      renderPicks(data.result);
    },
    gone: error => { end(); if (!needsReconnect(error)) pickError('Those suggestions are no longer available. Find new ones.'); },
    stopped: () => pickBusy(false),
  });
}
async function loadLatest() {
  const ch = flow.channel;
  try { const result = await call('/api/suggestions/latest', {connection_id:ch.connection_id}); if (flow.channel === ch) renderPicks(result); }
  catch (error) { if (flow.channel === ch) needsReconnect(error); }
}

const clock = s => { s = Math.max(0, Math.floor(Number(s) || 0)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };
const okRights = r => r === 'yours' || r === 'creative_commons';
function pickCard(item, i) {
  const id = /^[A-Za-z0-9_-]{11}$/.test(item.id || '') ? item.id : '';
  const score = Math.max(0, Math.min(100, Math.round(Number(item.score) || 0)));
  const green = okRights(item.rights), review = item.deep_review || {};
  const moments = (review.moments || []).filter(m => m && m.start !== null && m.start !== '' && Number.isFinite(Number(m.start)));
  const href = safeUrl(item.url);
  return `<article class="research-card pl-card pl-pick-card" data-index="${i}">
    ${id ? `<img class="pl-thumb" src="https://i.ytimg.com/vi/${id}/hqdefault.jpg" alt="" loading="lazy">` : ''}
    <div class="pl-pick-body" style="padding:14px 16px 16px">
      <div class="pl-chips"><span class="pl-chip">${item.kind === 'short' ? 'Short' : 'Long video'}</span>${green ? `<span class="pl-badge free">${item.rights === 'yours' ? 'Your video' : 'Creative Commons'}</span>` : '<span class="pl-badge taken">Check reuse rights</span>'}</div>
      <h3>${href ? `<a href="${escapeHTML(href)}" target="_blank" rel="noopener noreferrer">${escapeHTML(item.title)}</a>` : escapeHTML(item.title)}</h3>
      <p class="pl-hint">${escapeHTML(item.channel || '')} · ${num(item.views_per_day)} views/day</p>
      <div class="pl-score"><span>Viral potential <strong>${score}</strong>/100</span><div class="pl-bar" role="img" aria-label="Viral potential ${score} out of 100"><i style="width:${score}%"></i></div></div>
      <dl class="pl-facts"><div><dt>Why it fits</dt><dd>${escapeHTML(item.fit_reason || '—')}</dd></div><div><dt>Viral signal</dt><dd>${escapeHTML(item.viral_reason || '—')}</dd></div><div><dt>Short angle</dt><dd>${escapeHTML(item.short_angle || '—')}</dd></div></dl>
      ${moments.length ? `<h4>Best moments</h4><ul class="pl-moments">${moments.map(m => `<li><strong>${clock(m.start)}${m.end !== null && Number.isFinite(Number(m.end)) ? '–' + clock(m.end) : ''}</strong> ${escapeHTML(m.observation || '')}</li>`).join('')}</ul>` : ''}
      ${review.note ? `<p class="pl-hint">${escapeHTML(review.note)}</p>` : ''}
      ${(item.evidence || []).length ? `<div class="research-sources"><strong>Evidence</strong>${item.evidence.map(s => link(s.url, s.title)).join('')}</div>` : ''}
      ${green ? '' : '<label class="checkbox-row pl-rights"><input type="checkbox" class="pl-rights-tick"><span>I have the rights to reuse this</span></label>'}
      <label class="checkbox-row pl-select-row"><input type="checkbox" class="pl-select" ${green ? '' : 'disabled'}><span>Select this video</span></label>
    </div></article>`;
}
function renderPicks(result) {
  flow.items = Array.isArray(result.items) ? result.items : [];
  flow.selected.clear();
  const warnings = result.warnings || [];
  $('#pl-results').innerHTML = `${result.status === 'partial' || warnings.length ? `<div class="pl-warn" role="status"><strong>Some suggestions were ranked without AI.</strong>${warnings.length ? `<ul>${warnings.map(w => `<li>${escapeHTML(w)}</li>`).join('')}</ul>` : ''}</div>` : ''}
    ${flow.items.length ? `<div class="pl-picks">${flow.items.map(pickCard).join('')}</div>` : '<p class="pl-empty">No videos found this time. Try again, or link a saved plan.</p>'}`;
  publishFlow();
}
function pickChange(event) {
  const node = event.target.closest('.pl-pick-card'); if (!node) return;
  const i = Number(node.dataset.index), item = flow.items[i]; if (!item) return;
  const tick = node.querySelector('.pl-rights-tick'), select = node.querySelector('.pl-select');
  const rights = okRights(item.rights) || !!tick?.checked;
  select.disabled = !rights;
  if (!rights) select.checked = false;
  if (select.checked) flow.selected.set(i, {item, rights:!okRights(item.rights)}); else flow.selected.delete(i);
  node.classList.toggle('picked', select.checked);
  publishFlow();
}
function startConnect() {
  const button = $('#youtube-connect');
  button.scrollIntoView({behavior:'smooth', block:'center'});
  if (!button.disabled) button.click();
}
function jump(target) { target.scrollIntoView({behavior:'smooth', block:'start'}); target.focus({preventScroll:true}); }
// Shared with web/make-schedule.js (steps 4 and 5).
window.ShortlistPlanner = {call, safeUrl, stepState, startConnect, jump};

function initFlow() {
  $('#pl-channel').addEventListener('change', event => {
    setChannel(event.target.value);
    if (flow.channel) window.dispatchEvent(new CustomEvent('shortlist-switch-channel', {detail:{connection_id:flow.channel.connection_id}}));
  });
  $('#pl-connect-another').addEventListener('click', startConnect);
  $('#pl-reconnect').addEventListener('click', event => { if (event.target.closest('[data-pl-reconnect]')) startConnect(); });
  $('#pl-profile').addEventListener('click', event => { if (event.target.closest('[data-pl-flow="refresh"]')) loadProfile(true); });
  $('#pl-profile').addEventListener('submit', event => { if (event.target.id === 'pl-link-form') linkPackage(event); });
  $('#pl-pick').addEventListener('change', event => { if (event.target.name === 'pl-size') pickEstimate(); else pickChange(event); });
  $('#pl-find').addEventListener('click', () => findVideos());
  $('#pl-progress').addEventListener('click', event => { const t = store('pick-task'); if (event.target.closest('[data-pl-retry]') && t) pollPick(t); });
  $('#pl-make').addEventListener('click', () => {
    publishFlow();
    window.dispatchEvent(new CustomEvent('shortlist:make', {detail:window.ShortlistFlow}));
    const make = $('#pl-make-panel'); if (make) jump(make);
  });
  window.addEventListener('shortlist:made', () => stepState('schedule', true));
  window.addEventListener('shortlist-channel-change', event => {
    if (!event.detail?.connected) return;
    const id = event.detail.channel?.id;
    if (id && channels()[id]) store('yt-active', id);
    $('#pl-reconnect').hidden = true;
    renderSwitcher();
  });
  $('#channel-planner').addEventListener('click', event => {
    const step = event.target.closest('[data-pl-step]')?.dataset.plStep;
    if (step === 'pick') jump($('#pl-pick'));
    else if (step === 'make' && $('#pl-make-panel')) jump($('#pl-make-panel'));
    else if (step === 'schedule' && $('#pl-schedule-panel')) jump($('#pl-schedule-panel'));
  });
  renderSwitcher();
  pickEstimate();
}


(async () => {
  try {
    const h = await request('/api/health');
    if (!h.ai_research_available) {
      $('#planner-form').hidden = true;
      $('#planner-quick').hidden = false; $('#planner-quick').open = true;
      $('#planner-estimate').textContent = '';
      $('#planner-ai').insertAdjacentHTML('afterbegin', '<p class="pl-hint" id="planner-off">AI planning isn’t switched on yet. Try Quick ideas (no AI) below.</p>');
    }
  } catch { $('#planner-quick').hidden = false; }
  refreshEstimate();
  initFlow();
  const task = savedTask();
  if (task) poll(task);
})();
})();
