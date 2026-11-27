'use strict';
// Steps 4 and 5 (Make, Schedule) of Plan -> Connect -> Pick -> Make -> Schedule.
(() => {
const P = window.ShortlistPlanner;
if (!P || !$('#pl-make-panel')) return;
const LIMIT_TEXT = 'You have reached today’s limit for making Shorts.';
const make = {jobs:[], running:false, channel:null};
const sched = {rows:[], basis:'', best:[], bestTz:'local', timer:null, listFor:''};

// ---- shared bits ---------------------------------------------------------------------------------------------
const show = (sel, message) => { const n = $(sel); n.textContent = message || ''; n.hidden = !message; };
const videoURL = (job, i) => `${apiBase}/api/jobs/${job.id}/clips/${i}/video?token=${encodeURIComponent(job.token)}`;
const clips = () => make.jobs.filter(j => j.status === 'complete' && j.channel === (channel()?.connection_id || null)).flatMap(j => j.clips.map(c => ({job:j, clip:c})));
const clipFor = (jobId, i) => clips().find(c => c.job.id === jobId && c.clip.index === i);
const channel = () => window.ShortlistFlow?.activeChannel || null;
function panels() {
  const selected = (window.ShortlistFlow?.selected || []).length;
  $('#pl-make-panel').hidden = !selected && !make.jobs.length;
  const ready = clips().length > 0;
  $('#pl-schedule-panel').hidden = !ready;
  P.stepState('make', selected > 0 || make.jobs.length > 0);
  P.stepState('schedule', ready);
}

// ---- persistence: jobs and their tokens survive a reload (localStorage, with memory as the fallback) ----------------
const KEEP_MS = 48 * 3600000;
function persist() {
  const rows = make.jobs.filter(j => j.id && j.status !== 'expired').map(j => ({id:j.id, token:j.token, channel:j.channel, channel_id:j.channelId || null, created:j.created, keepMs:j.keepMs || KEEP_MS,
    count:j.count, item:{title:String(j.item.title || ''), url:String(j.item.url || ''), kind:j.item.kind, rights_confirmed:!!j.item.rights_confirmed}}));
  try { localStorage.setItem('make-jobs', JSON.stringify(rows)); } catch {}
}
function restore() {
  let rows = [];
  try { rows = JSON.parse(localStorage.getItem('make-jobs') || '[]'); } catch {}
  if (!Array.isArray(rows)) return [];
  return rows.filter(r => r && /^[a-f0-9]{32}$/.test(r.id || '') && typeof r.token === 'string' && r.token.length <= 200 && r.item && typeof r.item.url === 'string'
      && Date.now() - Number(r.created) < Math.min(KEEP_MS, Number(r.keepMs) || KEEP_MS))
    .map(r => ({id:r.id, token:r.token, channel:typeof r.channel === 'string' ? r.channel : null, channelId:r.channel_id, created:Number(r.created), keepMs:r.keepMs, count:r.count,
      item:r.item, status:'queued', message:'Checking on this Short…', clips:[], failures:0}));
}
const busyJobs = () => make.jobs.some(j => j.id && ['queued', 'processing'].includes(j.status));

// ---- Make ----------------------------------------------------------------------------------------------------
function queueSelection(selected) {
  const keep = make.jobs.filter(j => j.id);
  const known = new Set(make.jobs.map(j => j.item.url));
  const fresh = selected.filter(item => !known.has(item.url)).map(item => ({item, count:item.kind === 'short' ? 1 : 2, status:'waiting', message:'Waiting to start', clips:[]}));
  const stillWaiting = make.jobs.filter(j => !j.id && selected.some(s => s.url === j.item.url));
  make.jobs = [...keep, ...stillWaiting, ...fresh];
  renderJobs();
}
const STATUS = {waiting:'Waiting to start', queued:'In line', processing:'Making', complete:'Ready', failed:'Could not finish', expired:'Expired', cancelled:'Stopped', limit:'Waiting for tomorrow'};
function percent(job) {
  const p = job.progress || {};
  if (job.status === 'complete') return 100;
  if (Array.isArray(p.percentages) && p.percentages.length) return Math.round(p.percentages.reduce((a, b) => a + (Number(b) || 0), 0) / p.percentages.length);
  if (Number.isInteger(p.current) && Number(p.total) > 0) return Math.round(100 * p.current / p.total);
  return 0;
}
function renderJobs() {
  const root = $('#mk-jobs');
  root.innerHTML = make.jobs.length ? `<ul class="mk-jobs">${make.jobs.map((j, i) => {
    const pct = Math.max(0, Math.min(100, percent(j)));
    return `<li class="mk-job ${escapeHTML(j.status)}" data-job="${i}"><div class="mk-job-head"><strong>${escapeHTML(j.item.title || j.item.url)}</strong><span class="pl-chip">${escapeHTML(STATUS[j.status] || j.status)}</span></div>
      ${j.id ? `<progress max="100" value="${pct}" aria-label="Progress for ${escapeHTML(j.item.title || 'this video')}"></progress>` : `<label class="mk-count">Shorts to make<input type="number" min="1" max="5" value="${Number(j.count)}" data-mk-count="${i}"></label>`}
      <p class="pl-hint">${escapeHTML(j.message || '')}</p>${j.status === 'limit' ? '<p class="pl-hint mk-tomorrow"><strong>Try again tomorrow.</strong> This video stays in your list.</p>' : ''}</li>`;
  }).join('')}</ul>` : '<p class="pl-empty">Select videos in step 3 first.</p>';
  const waiting = make.jobs.some(j => !j.id);
  $('#mk-start').disabled = make.running || !waiting;
  $('#mk-start').textContent = make.running ? 'Starting…' : make.jobs.some(j => j.status === 'limit') ? 'Try again' : 'Start making';
  panels();
}
async function startJobs() {
  const ch = channel(); if (make.running) return;
  show('#mk-error', '');
  const min = Number($('#mk-min').value), max = Number($('#mk-max').value);
  if (min > max) return show('#mk-error', 'The shortest clip can’t be longer than the longest clip.');
  make.running = true; renderJobs();
  for (const job of make.jobs.filter(j => !j.id)) {
    const body = {url:job.item.url, count:Math.max(1, Math.min(5, Math.round(Number(job.count)) || 1)), min_seconds:min, max_seconds:max,
      layout:$('#mk-layout').value === 'Center crop' ? 'Center crop' : 'Fit', burn:true, ai_research:true, mode:'create'};
    if (ch?.connection_id) body.connection_id = ch.connection_id;
    try {
      const started = await request('/api/jobs', {method:'POST', body:JSON.stringify(body)}, null, 30000);
      Object.assign(job, {channel:ch?.connection_id || null, channelId:ch?.channel_id || null, created:Date.now(), id:started.id, token:started.token, status:started.status || 'queued', message:'In line to be made…', failures:0});
      persist(); pollJob(job);
    } catch (error) {
      if (error.status === 429) {
        for (const left of make.jobs.filter(j => !j.id)) { left.status = 'limit'; left.message = 'Not started yet.'; }
        show('#mk-error', `${error.message || LIMIT_TEXT} Your remaining videos are kept in the list. Try again tomorrow.`);
        break;
      }
      job.status = 'waiting'; job.message = error.message;
      show('#mk-error', error.message);
      break;
    }
  }
  make.running = false; renderJobs();
}
async function pollJob(job) {
  try {
    const data = await request('/api/jobs/' + job.id, {}, job);
    job.failures = 0;
    Object.assign(job, {status:data.status, message:data.message || '', progress:data.progress});
    if (Number(data.expires_after_hours) > 0) { job.keepMs = Number(data.expires_after_hours) * 3600000; persist(); }
    if (data.status === 'complete') {
      job.message = 'Your Shorts are ready. Check the titles below.';
      job.clips = ((data.result || {}).clips || []).map((c, index) => {
        const m = c.metadata || {};
        return {index, title_options:(c.analysis?.title_options || []).filter(t => typeof t === 'string'),
          meta:{title:String(m.title || ''), caption:String(m.caption || ''), description:String(m.description || ''), tags:(m.tags || []).map(String), hashtags:(m.hashtags || []).map(String)}};
      });
      renderJobs(); renderClips();
      window.dispatchEvent(new CustomEvent('shortlist:made', {detail:{jobs:make.jobs.filter(j => j.status === 'complete').length}}));
      return;
    }
    renderJobs();
    if (!['failed', 'expired', 'cancelled'].includes(data.status)) setTimeout(() => pollJob(job), 4000);
  } catch (error) {
    if (error.status === 404) { job.status = 'expired'; job.message = 'This project is no longer available.'; persist(); renderJobs(); return; }
    job.failures = (job.failures || 0) + 1;
    if (job.failures >= 3) { job.message = 'Lost connection, retrying…'; renderJobs(); }
    setTimeout(() => pollJob(job), Math.min(30000, 4000 * job.failures));
  }
}
function clipCard({job, clip}) {
  const m = clip.meta, key = `${job.id}:${clip.index}`;
  return `<article class="research-card pl-card mk-clip" data-clip="${escapeHTML(key)}">
    <video controls preload="none" playsinline src="${escapeHTML(videoURL(job, clip.index))}" aria-label="Preview of Short ${clip.index + 1}"></video>
    <div class="mk-fields"><p class="pl-hint">From ${escapeHTML(job.item.title || '')} · Short ${clip.index + 1}</p>
      <label>Title<input data-f="title" maxlength="100" value="${escapeHTML(m.title)}"></label>
      ${clip.title_options.length ? `<div class="pl-chips mk-options"><span class="pl-hint">Other title ideas:</span>${clip.title_options.map(t => `<button type="button" class="pl-chip mk-option" data-title="${escapeHTML(t)}">${escapeHTML(t)}</button>`).join('')}</div>` : ''}
      <label>Caption<textarea data-f="caption" maxlength="300" rows="2">${escapeHTML(m.caption)}</textarea></label>
      <label>Description<textarea data-f="description" maxlength="4000" rows="3">${escapeHTML(m.description)}</textarea></label>
      <label>Tags · comma separated<input data-f="tags" value="${escapeHTML(m.tags.join(', '))}"></label>
      <label>Hashtags · space separated<input data-f="hashtags" value="${escapeHTML(m.hashtags.join(' '))}"></label>
    </div></article>`;
}
function renderClips() {
  const all = clips();
  $('#mk-clips').innerHTML = all.length ? `<h3>Your Shorts (${all.length})</h3><div class="mk-clips">${all.map(clipCard).join('')}</div>` : '';
  panels();
}
function editClip(event) {
  const card = event.target.closest('.mk-clip'); if (!card) return;
  const [id, i] = card.dataset.clip.split(':'), found = clipFor(id, Number(i)); if (!found) return;
  const f = event.target.dataset.f; if (!f) return;
  const v = event.target.value;
  found.clip.meta[f] = f === 'tags' ? v.split(',').map(x => x.trim()).filter(Boolean) : f === 'hashtags' ? v.split(/\s+/).filter(Boolean) : v;
  if (f === 'title') sched.rows.filter(r => r.job === id && r.clip === Number(i)).forEach(r => { const t = $(`#sc-table tr[data-row="${r.key}"] .sc-title`); if (t) t.textContent = v; });
}

// ---- time zone helpers ---------------------------------------------------------------------------------------
const zoneOk = tz => { try { new Intl.DateTimeFormat('en-US', {timeZone:tz}); return true; } catch { return false; } };
function parts(ms, tz) {
  const o = {}; new Intl.DateTimeFormat('en-CA', {timeZone:tz, hourCycle:'h23', year:'numeric', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit'}).formatToParts(new Date(ms)).forEach(p => { o[p.type] = p.value; });
  return {date:`${o.year}-${o.month}-${o.day}`, time:`${o.hour === '24' ? '00' : o.hour}:${o.minute}`};
}
function toUTC(date, time, tz) {
  const [y, mo, d] = date.split('-').map(Number), [h, mi] = time.split(':').map(Number);
  if (![y, mo, d, h, mi].every(Number.isFinite)) return null;
  const wall = Date.UTC(y, mo - 1, d, h, mi);
  let ms = wall;
  for (let k = 0; k < 2; k++) { const p = parts(ms, tz), seen = Date.UTC(...p.date.split('-').map((n, j) => j === 1 ? n - 1 : +n), ...p.time.split(':').map(Number)); ms += wall - seen; }
  return new Date(ms).toISOString().replace(/\.\d{3}Z$/, 'Z');
}
const ampm = hhmm => { const [h, m] = String(hhmm).split(':').map(Number); return Number.isFinite(h) ? `${(h % 12) || 12}:${String(m || 0).padStart(2, '0')} ${h < 12 ? 'AM' : 'PM'}` : ''; };
const hourOf = h => { const n = parseInt(String(h), 10); return Number.isInteger(n) && n >= 0 && n <= 23 ? n : null; };

// ---- Schedule ------------------------------------------------------------------------------------------------
function recommendedAt(i, start, tz) {
  if (!sched.best.length) return ['18:00', '20:00'][i % 2];
  const h = sched.best[i % sched.best.length];
  if (sched.bestTz === 'local') return `${String(h).padStart(2, '0')}:00`;
  const [y, m, d] = start.split('-').map(Number);
  return parts(Date.UTC(y, m - 1, d, h), tz).time;
}
// Distinct recommended times first; extra slots go 2h+ after them (or before, if that passes 23:00), within 08:00-23:00.
function dayTimes(perDay, start, tz) {
  const n = sched.best.length ? sched.best.length : 2;
  const toMin = t => { const [h, m] = t.split(':').map(Number); return h * 60 + m; };
  const used = [];
  for (let i = 0; i < Math.min(n, perDay); i++) { const m = toMin(recommendedAt(i, start, tz)); if (!used.includes(m)) used.push(m); }
  const free = m => used.every(u => Math.abs(u - m) >= 120);
  while (used.length < perDay) {
    let pick = null;
    for (let m = Math.max(...used) + 120; m <= 23 * 60 && pick === null; m += 30) if (free(m)) pick = m;
    for (let m = Math.min(...used) - 120; m >= 8 * 60 && pick === null; m -= 30) if (free(m)) pick = m;
    for (let m = 8 * 60; m <= 23 * 60 && pick === null; m += 30) if (!used.includes(m)) pick = m;
    used.push(pick);
  }
  return used.map(m => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`);
}
function intIn(sel, low, high) { const n = Number($(sel).value); return Number.isInteger(n) && n >= low && n <= high ? n : null; }
async function recommend(ch) {
  try {
    const r = await P.call('/api/schedule/recommend', {connection_id:ch.connection_id});
    sched.best = (r.best_hours || []).map(hourOf).filter(h => h !== null);
    sched.bestTz = r.best_hours_tz === 'utc' ? 'utc' : 'local';
    sched.basis = r.basis === 'your channel' ? 'Based on your channel' : 'Based on similar channels';
  } catch { sched.best = []; sched.basis = 'Based on similar channels'; }
}
async function fill() {
  const ch = channel(); show('#sc-error', ''); $('#sc-banner').hidden = true;
  if (!ch) return $('#sc-msg').textContent = 'Connect a channel first.';
  const days = intIn('#sc-days', 1, 60), perDay = intIn('#sc-per-day', 1, 5), tz = $('#sc-tz').value.trim(), start = $('#sc-start').value;
  if (!days) return $('#sc-msg').textContent = 'Choose between 1 and 60 days.';
  if (!perDay) return $('#sc-msg').textContent = 'Choose between 1 and 5 Shorts per day.';
  if (!zoneOk(tz)) return $('#sc-msg').textContent = 'That time zone isn’t recognised. Try one like Europe/London.';
  if (!start) return $('#sc-msg').textContent = 'Choose a start date.';
  $('#sc-msg').textContent = 'Filling your schedule…';
  await recommend(ch);
  // Slot i of each day uses best_hours[i % len] (or the default 18:00/20:00); the chip shows the same time.
  const times = dayTimes(perDay, start, tz);
  try {
    const out = await P.call('/api/schedule/propose', {clips:clips().map(c => ({job:c.job.id, clip:c.clip.index})), start_date:start, days, per_day:perDay, times, tz, best_hours:sched.best, best_hours_tz:sched.bestTz});
    sched.tz = tz;
    sched.rows = (out.slots || []).map((s, n) => ({key:n, job:s.job, clip:s.clip, recommended:times[n % perDay], ...parts(Date.parse(s.publish_at), tz)}));
    $('#sc-msg').textContent = (out.warnings || []).join(' ');
    renderTable();
  } catch (error) { $('#sc-msg').textContent = error.message; }
}
function renderTable() {
  const rows = sched.rows;
  $('#sc-table').innerHTML = rows.length ? `<table class="sc-table"><thead><tr><th>Short</th><th>Date</th><th>Time</th><th>Recommended</th><th><span class="sr-only">Remove</span></th></tr></thead><tbody>${rows.map(r => {
    const c = clipFor(r.job, r.clip);
    return `<tr data-row="${r.key}" class="${r.bad ? 'sc-bad' : ''}"><td data-label="Short"><span class="sc-title">${escapeHTML(c ? c.clip.meta.title : 'Short')}</span>${r.bad ? '<small class="sc-late">Can’t upload in time</small>' : ''}</td>
      <td data-label="Date"><input type="date" class="sc-date" value="${escapeHTML(r.date)}" aria-label="Date"></td>
      <td data-label="Time"><input type="time" class="sc-time" value="${escapeHTML(r.time)}" aria-label="Time"></td>
      <td data-label="Recommended">${r.recommended ? `<button type="button" class="pl-chip sc-rec" title="${escapeHTML(sched.basis)}">Use recommended (${escapeHTML(ampm(r.recommended))})</button>` : '—'}</td>
      <td><button type="button" class="secondary sc-remove" aria-label="Remove this Short from the schedule">Remove</button></td></tr>`;
  }).join('')}</tbody></table>` : '';
  $('#sc-finish').hidden = !rows.length;
  $('#sc-save').textContent = `Schedule ${rows.length} Short${rows.length === 1 ? '' : 's'}`;
  $('#sc-save').disabled = !rows.length;
}
const rowOf = node => sched.rows.find(r => String(r.key) === node.closest('tr')?.dataset.row);
const slotsPayload = () => sched.rows.map(r => ({job:r.job, clip:r.clip, publish_at:toUTC(r.date, r.time, sched.tz)}));
async function check() {
  const ch = channel(); show('#sc-error', '');
  try {
    const out = await P.call('/api/schedule/validate', {connection_id:ch.connection_id, slots:slotsPayload(), tz:sched.tz});
    const bad = new Set(out.unreachable || []);
    sched.rows.forEach((r, i) => { r.bad = bad.has(i); });
    renderTable();
    const banner = $('#sc-banner');
    if (out.ok) { banner.hidden = true; $('#sc-msg').textContent = 'All set. Every Short can be uploaded in time.'; return out; }
    banner.innerHTML = `<strong>${bad.size} Short${bad.size === 1 ? '' : 's'} can’t be uploaded before ${bad.size === 1 ? 'its' : 'their'} time.</strong> YouTube lets this app upload about 5 videos a day.
      ${/^\d{4}-\d\d-\d\d$/.test(out.shift_to || '') ? `<div class="pl-row"><button type="button" class="secondary" id="sc-shift" data-date="${escapeHTML(out.shift_to)}">Shift start date to ${escapeHTML(out.shift_to)}</button></div>` : ''}`;
    banner.hidden = false;
    return out;
  } catch (error) { if (error.status === 401 && error.data?.reconnect) P.startConnect(); show('#sc-error', error.message); return null; }
}
async function save() {
  const ch = channel(); show('#sc-error', '');
  const kids = (document.querySelector('input[name="sc-kids"]:checked') || {}).value;
  if (!kids) return show('#sc-error', 'Choose whether these Shorts are made for kids.');
  if (!$('#sc-rights').checked) return show('#sc-error', 'Tick “I have the rights to publish these Shorts” first.');
  const slots = slotsPayload();
  if (slots.some(s => !s.publish_at)) return show('#sc-error', 'Every Short needs a date and a time.');
  const jobs = {}, metadata = {};
  for (const r of sched.rows) {
    const c = clipFor(r.job, r.clip); if (!c) continue;
    jobs[c.job.id] = c.job.token;
    metadata[`${r.job}:${r.clip}`] = {...c.clip.meta};
  }
  $('#sc-save').disabled = true;
  try {
    await P.call('/api/schedule/save', {connection_id:ch.connection_id, slots, jobs, metadata, made_for_kids:kids === 'yes', confirmed:true}, 'POST', 30000);
    sched.rows = []; renderTable(); $('#sc-banner').hidden = true;
    $('#sc-msg').textContent = 'Scheduled. You can follow each Short below.';
    loadStatus();
  } catch (error) {
    if (error.status === 401 && error.data?.reconnect) P.startConnect();
    show('#sc-error', error.message); $('#sc-save').disabled = false;
  }
}
const STATE = {planned:'Planned', uploading:'Uploading', scheduled:'Scheduled', needs_connection:'Needs connection', needs_review:'Needs a new time', failed:'Failed', cancelled:'Cancelled'};
async function loadStatus() {
  clearTimeout(sched.timer);
  const ch = channel(); if (!ch) return;
  sched.listFor = ch.connection_id;
  try {
    const out = await P.call('/api/schedule/list', {connection_id:ch.connection_id});
    if (channel()?.connection_id !== ch.connection_id) return;
    const slots = (out.slots || []).filter(s => s.state !== 'cancelled');
    const local = iso => { const p = parts(Date.parse(iso), zoneOk(sched.tz || '') ? sched.tz : Intl.DateTimeFormat().resolvedOptions().timeZone); return `${p.date} ${ampm(p.time)}`; };
    $('#sc-status').innerHTML = slots.length ? `<h3>Your schedule</h3><table class="sc-table sc-status"><thead><tr><th>Short</th><th>Goes live</th><th>Status</th></tr></thead><tbody>${slots.map(s => {
      const vid = /^[A-Za-z0-9_-]{11}$/.test(s.video_id || '') ? s.video_id : '';
      const extra = s.state === 'scheduled' && vid ? `<a href="https://youtu.be/${vid}" target="_blank" rel="noopener noreferrer">View on YouTube <span aria-hidden="true">↗</span></a>`
        : s.state === 'needs_connection' ? '<button type="button" class="secondary" data-sc-reconnect>Reconnect</button>' : s.message ? `<small>${escapeHTML(s.message)}</small>` : '';
      return `<tr class="sc-state-${escapeHTML(s.state)}"><td data-label="Short">${escapeHTML(s.metadata?.title || 'Short')}</td><td data-label="Goes live">${escapeHTML(local(s.publish_at))}</td><td data-label="Status"><span class="pl-chip">${escapeHTML(STATE[s.state] || s.state)}</span> ${extra}</td></tr>`;
    }).join('')}</tbody></table>` : '';
    if (slots.some(s => ['planned', 'uploading', 'needs_connection'].includes(s.state))) sched.timer = setTimeout(loadStatus, 30000);
  } catch { sched.timer = setTimeout(loadStatus, 30000); }
}

// ---- wiring --------------------------------------------------------------------------------------------------
function init() {
  const tomorrow = new Date(Date.now() + 86400000);
  $('#sc-start').value = `${tomorrow.getFullYear()}-${String(tomorrow.getMonth() + 1).padStart(2, '0')}-${String(tomorrow.getDate()).padStart(2, '0')}`;
  $('#sc-tz').value = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  window.addEventListener('shortlist:selected', event => {
    const ch = event.detail?.activeChannel?.connection_id || null;
    if (ch !== make.channel) { make.channel = ch; sched.rows = []; renderTable(); renderClips(); if (ch) loadStatus(); else { clearTimeout(sched.timer); $('#sc-status').innerHTML = ''; } }
    if (!make.running) queueSelection(event.detail?.selected || []);
  });
  window.addEventListener('shortlist:make', event => { queueSelection(event.detail?.selected || []); $('#pl-make-panel').hidden = false; });
  $('#mk-start').addEventListener('click', startJobs);
  $('#mk-jobs').addEventListener('input', event => { const i = event.target.dataset.mkCount; if (i !== undefined && make.jobs[i]) make.jobs[i].count = Number(event.target.value); });
  $('#mk-clips').addEventListener('input', editClip);
  $('#mk-clips').addEventListener('click', event => {
    const b = event.target.closest('.mk-option'); if (!b) return;
    const input = b.closest('.mk-clip').querySelector('[data-f="title"]');
    input.value = b.dataset.title; input.dispatchEvent(new Event('input', {bubbles:true}));
  });
  $('#sc-fill').addEventListener('click', fill);
  $('#sc-check').addEventListener('click', check);
  $('#sc-save').addEventListener('click', save);
  $('#sc-banner').addEventListener('click', event => { const b = event.target.closest('#sc-shift'); if (b) { $('#sc-start').value = b.dataset.date; fill(); } });
  $('#sc-status').addEventListener('click', event => { if (event.target.closest('[data-sc-reconnect]')) P.startConnect(); });
  $('#sc-table').addEventListener('change', event => {
    const r = rowOf(event.target); if (!r) return;
    if (event.target.classList.contains('sc-date')) r.date = event.target.value;
    if (event.target.classList.contains('sc-time')) r.time = event.target.value;
  });
  $('#sc-table').addEventListener('click', event => {
    const r = rowOf(event.target); if (!r) return;
    if (event.target.closest('.sc-rec')) { r.time = r.recommended; event.target.closest('tr').querySelector('.sc-time').value = r.time; }
    if (event.target.closest('.sc-remove')) { sched.rows = sched.rows.filter(x => x !== r); renderTable(); }
  });
  window.addEventListener('shortlist-channel-change', event => { if (event.detail?.connected) loadStatus(); });
  make.jobs = restore();
  make.jobs.forEach(pollJob);
  window.addEventListener('beforeunload', event => { if (busyJobs()) { event.preventDefault(); event.returnValue = ''; } });
  queueSelection(window.ShortlistFlow?.selected || []);
  if (channel()) { make.channel = channel().connection_id; loadStatus(); }
}
init();
})();
