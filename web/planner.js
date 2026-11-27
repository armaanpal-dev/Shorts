'use strict';
// Channel planner, step 1 (Plan) of Plan -> Connect -> Pick -> Make -> Schedule.
(() => {
const STEPS = ['Searching what’s viral now…', 'Scanning YouTube…', 'Studying top channels…', 'Writing your channel package…', 'Checking handles…'];
const PARTIAL = 'Some research didn’t finish (AI limit reached). Results so far are shown.';
let memoryToken = '', memoryTask = '', pollTimer = null, pollRun = 0, estimate = null, estimateTimer = null;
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

function renderSteps(message, done) {
  const steps = STEPS.slice();
  if (message && !steps.includes(message) && !done) steps.push(message);
  const at = done ? steps.length : Math.max(0, steps.indexOf(message));
  $('#planner-steps').innerHTML = steps.map((s, i) => `<li class="${i < at ? 'done' : i === at ? 'now' : ''}"><span aria-hidden="true">${i < at ? '✓' : i === at ? '•' : '○'}</span>${escapeHTML(s)}</li>`).join('');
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
  clearTimeout(pollTimer);
  const run = ++pollRun;
  let failures = 0, failedSince = 0;
  const lost = on => { const n = $('#planner-lost'); n.hidden = !on; if (on && !n.querySelector('button')) n.textContent = 'Lost connection, retrying…'; };
  lost(false); $('#planner-lost').textContent = '';
  setBusy(true);
  $('#planner-progress').hidden = false;
  renderSteps('', false);
  const tick = async () => {
    if (run !== pollRun) return;
    try {
      const data = await call('/api/planner/status', {task_id:task});
      if (run !== pollRun) return;
      failures = 0; failedSince = 0; lost(false);
      if (data.status === 'processing') { renderSteps(data.message, false); pollTimer = setTimeout(tick, 2000); return; }
      rememberTask(null); setBusy(false); $('#planner-progress').hidden = true;
      if (data.status === 'failed' || !data.result) { setError(data.message || 'The plan could not be finished. Please try again.'); return; }
      currentId = null;
      render(data.result);
    } catch (error) {
      if (run !== pollRun) return;
      if (error.status === 404 || error.status === 401) { rememberTask(null); setBusy(false); $('#planner-progress').hidden = true; setError('That plan is no longer available. Start a new one.'); return; }
      failures++;
      if (!failedSince) failedSince = Date.now();
      if (failures >= 3) lost(true);
      if (Date.now() - failedSince > LOST_LIMIT) {
        clearTimeout(pollTimer); setBusy(false);
        $('#planner-lost').innerHTML = 'We lost the connection. Your plan is still saved. <button type="button" class="secondary" data-pl-retry>Retry</button>';
        return;
      }
      pollTimer = setTimeout(tick, 4000);
      return;
    }
  };
  tick();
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
  const task = savedTask();
  if (task) poll(task);
})();
})();
