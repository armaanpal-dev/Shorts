'use strict';
let projects = [];
try { projects = JSON.parse(localStorage.getItem('shortlist-projects') || '[]').filter(p => /^[a-f0-9]{32}$/.test(p.id) && typeof p.token === 'string').slice(0,10); } catch {}
let active = null, pollTimer = null, health = null, submitting = false;
let recommendationRef=null;
let seenVideos = [];
try {seenVideos = JSON.parse(localStorage.getItem('shortlist-seen-videos') || '[]').filter(id => typeof id === 'string' && /^[A-Za-z0-9_-]{11}$/.test(id)).slice(-100);} catch {}

function saveProjects() { try {localStorage.setItem('shortlist-projects', JSON.stringify(projects.slice(0,10)));} catch {toast('Browser storage unavailable. Keep this page open to retain access.');} renderHistory(); }
function toast(message) { $('#toast').textContent = message; $('#toast').hidden = false; setTimeout(() => {$('#toast').hidden = true;}, 4500); }
function showError(message) { $('#error').textContent = message; $('#error').hidden = !message; }
window.addEventListener('shortlist-channel-change', event => {
  if (event.detail?.connected) {
    request('/api/account/import', {method:'POST', body:JSON.stringify({connection_id:youtubeConnectionKey(), projects:projects.map(p=>({id:p.id,token:p.token}))})}).catch(() => {});
  }
});
async function checkConnection() {
  $('#service-status').innerHTML = '<i></i> Connecting';
  try {
    health = await request('/api/health');
    $('#ai-research').disabled=!health.ai_research_available;
    if (!$('#ai-research').dataset.initialized) {$('#ai-research').checked=Boolean(health.ai_research_available);$('#ai-research').dataset.initialized='true';}
    $('#ai-research-help').textContent=health.ai_research_available ? 'Reviews the transcript, sends video excerpts to configured Gemini, and checks current source-linked research. Coverage and unavailable evidence are shown.' : 'AI analysis is not enabled on this studio yet.';
    $('#service-status').classList.toggle('online', health.worker_online);
    $('#service-status').innerHTML = `<i></i> ${health.worker_online ? 'Studio online' : 'Processing offline'}`;
    $('#submit').disabled = !health.worker_online || submitting;
    $('#recommend').disabled = !health.worker_online || submitting;
    $('#provider-note').textContent = health.speech_provider === 'Groq' || health.writing_provider === 'Groq'
      ? 'AI processing uses Groq. Audio and/or transcripts are sent to that provider. Downloads are available for ' + health.retention_hours + ' hours after processing.'
      : 'Speech is processed on the studio server. Downloads are available for ' + health.retention_hours + ' hours after processing.';
    if (health.storage_backend === 'supabase') $('#provider-note').textContent = 'Finished Shorts are saved to your private library. Keep the studio online while your video is being created.';
    if (!health.worker_online) $('#provider-note').textContent = 'Processing is temporarily offline. You can still view saved results. Check the connection again shortly.';
  } catch {
    health = null;
    $('#submit').disabled = true;
    $('#service-status').classList.remove('online');
    $('#service-status').innerHTML = '<i></i> Service unavailable';
    $('#provider-note').textContent = 'The processing service is not connected. Please check again later.';
  }
}

function renderResearch(data) {
  const root = $('#research-results');
  const card = (item, recommended) => `<article class="research-card ${recommended ? 'recommended':''}">
    <span class="mini-label">${recommended ? 'RECOMMENDED NICHE' : 'ALTERNATIVE NICHE'}</span>
    <h3>${escapeHTML(item.niche)}</h3>
    <div class="channel-copy"><div><small>CHANNEL NAME</small><strong>${escapeHTML(item.channel_title)}</strong></div><div><small>CHANNEL DESCRIPTION</small><p>${escapeHTML(item.description)}</p></div></div>
    <p class="signal">Sample found ${item.recent_articles} recent news results and ${item.web_results} web results.</p>
    <div class="research-sources"><strong>Sources checked</strong>${item.sources.length ? item.sources.map(source => `<a href="${escapeHTML(source.url)}" target="_blank" rel="noopener noreferrer">${escapeHTML(source.title)} <span>↗</span></a>`).join('') : '<span>No individual source links available.</span>'}</div>
    <div class="video-research" data-niche="${escapeHTML(item.niche)}"><div class="video-research-heading"><strong>Popular source videos to review</strong><button type="button" class="secondary" data-action="load-videos">${recommended ? 'Refresh videos' : 'Find videos'}</button></div><p class="video-status">${recommended ? 'Checking public YouTube results…' : 'Find videos for this niche.'}</p><div class="video-list"></div></div>
  </article>`;
  root.innerHTML = `<div class="results-heading"><div><span class="mini-label">CHANNEL RESEARCH</span><h2>A direction to explore.</h2><p>Checked ${escapeHTML(new Date(data.checked_at).toLocaleString())}</p></div></div>
    <p class="research-method">${escapeHTML(data.method)} Validate audience interest and channel name availability before committing.</p>
    ${card(data.recommendation, true)}
    <details class="research-alternatives"><summary>See ${data.alternatives.length} other niche ideas</summary>${data.alternatives.map(item => card(item, false)).join('')}</details>`;
  root.hidden = false;
  loadVideos(root.querySelector('.research-card.recommended .video-research'));
}

async function loadVideos(panel) {
  const status = panel.querySelector('.video-status'), list = panel.querySelector('.video-list');
  const button = panel.querySelector('[data-action="load-videos"]');
  button.disabled = true; status.textContent = 'Looking for videos you have not seen yet…';
  try {
    const page = Number(panel.dataset.searchPage || 0);
    const usedVideos = projects.map(project => project.sourceUrl?.match(/[?&]v=([A-Za-z0-9_-]{11})/)?.[1]).filter(Boolean);
    const exclude = [...new Set([...seenVideos, ...usedVideos])].slice(-100);
    const data = await request('/api/video-suggestions', {method:'POST', body:JSON.stringify({niche:panel.dataset.niche, exclude, page})}, null, 35000, true);
    panel.dataset.searchPage = String(page + 1);
    button.textContent = 'Find more videos';
    if (!data.videos.length) {
      status.textContent = list.children.length ? 'No more unseen videos matched this search. The previous results are still shown below. Try Find more videos again to search a different angle, or explore another niche.'
        : 'No unseen 2–15 minute videos matched this search. Try Find more videos for a different search angle, choose another niche, or paste your own video link in the studio.';
      return;
    }
    seenVideos = [...new Set([...seenVideos, ...data.videos.map(video => video.video_id)])].slice(-100);
    try {localStorage.setItem('shortlist-seen-videos', JSON.stringify(seenVideos));} catch {}
    status.textContent = data.method + ' Recently shown videos are excluded. Confirm reuse rights before processing.';
    list.innerHTML = data.videos.map(video => `<article class="video-choice"><img src="${escapeHTML(video.thumbnail)}" alt="" loading="lazy"><div><a class="video-title" href="${escapeHTML(video.url)}" target="_blank" rel="noopener noreferrer">${escapeHTML(video.title)} ↗</a><p>${escapeHTML(video.channel)} · ${Number(video.views).toLocaleString()} views · ${escapeHTML(video.published || 'Upload age unknown')} · ${Math.floor(video.duration_seconds/60)}:${String(video.duration_seconds%60).padStart(2,'0')}${video.views_per_day ? ' · ~' + Number(video.views_per_day).toLocaleString() + ' lifetime views/day' : ''}</p><label class="rights-check"><input type="checkbox"> I own this video or have permission to reuse it.</label><div class="video-actions"><button type="button" class="secondary" data-action="copy-video" data-url="${escapeHTML(video.url)}">Copy link</button><button type="button" class="secondary" data-action="start-video" data-url="${escapeHTML(video.url)}">Create Shorts ↗</button></div><p class="video-message" role="status"></p></div></article>`).join('');
  } catch (error) {status.textContent = error.message === 'The operation was aborted.' ? 'Video search timed out. Try again.' : error.message;}
  finally {button.disabled = false;}
}

async function handleVideoAction(event) {
  const button = event.target.closest('button[data-action]');
  if (!button) return;
  if (button.dataset.action === 'load-videos') return loadVideos(button.closest('.video-research'));
  const card = button.closest('.video-choice'), url = button.dataset.url;
  if (!/^https:\/\/www\.youtube\.com\/watch\?v=[A-Za-z0-9_-]{11}$/.test(url || '')) return;
  const message = card.querySelector('.video-message');
  if (button.dataset.action === 'copy-video') {
    try {await navigator.clipboard.writeText(url); message.textContent = 'Link copied.';}
    catch {message.textContent = 'Copy the link from the video title above.';}
    return;
  }
  if (!card.querySelector('.rights-check input').checked) {
    message.textContent = 'Confirm that you have reuse rights before starting.'; return;
  }
  $('#url').value = url;
  $('#workspace').scrollIntoView({behavior:'smooth', block:'start'});
  if (!health?.worker_online) {
    showError('Video link added. The processing service is offline; start it before creating Shorts.'); return;
  }
  showError('');
  $('#create-form').requestSubmit();
}
$('#research-results').addEventListener('click',handleVideoAction);
$('#channel-research-results').addEventListener('click',handleVideoAction);

$('#research-form').addEventListener('submit', async event => {
  event.preventDefault();
  const button = $('#research-submit'), errorNode = $('#research-error');
  errorNode.hidden = true; button.disabled = true; button.textContent = 'Checking live sources…';
  try {
    const data = await request('/api/channel-research', {method:'POST', body:JSON.stringify({interest:$('#research-interest').value.trim()})}, null, 35000, true);
    renderResearch(data);
    $('#research-results').scrollIntoView({behavior:'smooth', block:'start'});
    if (health?.ai_research_available) {
      const box=document.createElement('section');box.className='ai-launch-plan';
      box.innerHTML='<span class="mini-label">AI LAUNCH PLAN</span><p role="status">Drafting a channel strategy from these search topics…</p>';
      $('#research-results .research-method').after(box);
      button.textContent='Drafting your launch plan…';
      try {
        const planned=await request('/api/ai/niche-plan',{method:'POST',body:JSON.stringify({niche:data.recommendation.niche,
          source_titles:data.recommendation.sources.slice(0,6).map(s=>s.title.slice(0,250))})},null,90000);
        const plan=planned.strategy;
        box.innerHTML=`<span class="mini-label">AI LAUNCH HYPOTHESES · ${escapeHTML(planned.provider)}</span><h3>${escapeHTML(plan.proposed_name || plan.positioning)}</h3>${plan.proposed_description ? `<p>${escapeHTML(plan.proposed_description)}</p>` : ''}<p><strong>Positioning:</strong> ${escapeHTML(plan.positioning)}</p><p><strong>Suggested audience:</strong> ${escapeHTML(plan.audience)}</p><div class="channel-plan-grid"><section><h4>Content pillars</h4><ul>${plan.pillars.map(value=>`<li>${escapeHTML(value)}</li>`).join('')}</ul><h4>Formats to test</h4><ul>${plan.formats.map(value=>`<li>${escapeHTML(value)}</li>`).join('')}</ul></section><section><h4>Your first seven experiments</h4><ol>${plan.weekly_plan.map(value=>`<li>${escapeHTML(value)}</li>`).join('')}</ol></section></div><p>${escapeHTML(planned.basis)}</p><p>Create your channel in YouTube, connect it above, then use <strong>Research my channel</strong> for source-video recommendations based on that channel.</p>`;
      } catch (aiError) {
        box.innerHTML=`<span class="mini-label">AI LAUNCH PLAN</span><p>${escapeHTML(aiError.message)} Your standard niche research and source videos are still available.</p>`;
      }
    }
  } catch (error) {
    errorNode.textContent = error.message === 'The operation was aborted.' ? 'Research timed out. Please try again.' : error.message;
    errorNode.hidden = false;
  } finally {button.disabled = false; button.textContent = 'Research niches ↗';}
});

function renderHistory() {
  $('#history-wrap').hidden = !projects.length;
  $('#history').replaceChildren();
  for (const p of projects) {
    const row = document.createElement('div');
    row.className = 'history-row';
    const button = document.createElement('button');
    button.type = 'button'; button.className = 'history-button';
    button.textContent = p.title ? p.title.slice(0,38) : 'Project · ' + p.id.slice(0,6);
    button.title = p.title || button.textContent;
    button.addEventListener('click', () => openProject(p));
    const remove = document.createElement('button');
    remove.type = 'button'; remove.className = 'history-remove'; remove.textContent = 'Delete';
    remove.setAttribute('aria-label', `Delete ${p.title || 'project ' + p.id.slice(0,6)} from recent projects`);
    remove.addEventListener('click', async () => {
      if (!await showPopup({title:'Delete from Recent projects?',
        message:`“${p.title || 'Project ' + p.id.slice(0,6)}”\n\nThis removes its saved access from this browser. Processing, server files and videos uploaded to YouTube are kept.`,
        confirmLabel:'Delete project', destructive:true})) return;
      projects = projects.filter(project => project.id !== p.id);
      if (active?.id === p.id) {
        active = null;
        window.dispatchEvent(new CustomEvent('shortlist-project-status',{detail:{project:null}}));
        clearTimeout(pollTimer);
        $('#job-panel').hidden = true; $('#job-panel').replaceChildren();
        $('#results').hidden = true; $('#results').replaceChildren();
        $('#step-source').classList.add('current');
        $('#step-find').classList.remove('current');
        $('#step-download').classList.remove('current');
      }
      saveProjects();
      toast('Removed from Recent projects on this browser.');
      const focusTarget = $('#history button') || $('#url');
      focusTarget.focus({preventScroll:true});
    });
    row.append(button, remove);
    $('#history').append(row);
  }
}

$('#automatic-upload').addEventListener('change',()=>{$('#automatic-upload-options').hidden=!$('#automatic-upload').checked;});
$('#automatic-privacy').addEventListener('change',()=>{$('#automatic-dates').hidden=$('#automatic-privacy').value!=='scheduled';});
$('#automatic-timezone').textContent='Publication times use your device time zone: '+Intl.DateTimeFormat().resolvedOptions().timeZone+'. Allow enough time for rendering and uploading.';
$('#create-form').addEventListener('submit', async event => {
  event.preventDefault(); showError('');
  const minimum = Number($('#min-seconds').value), maximum = Number($('#max-seconds').value);
  if (minimum > maximum) return showError('Minimum length cannot exceed maximum length.');
  const mode=event.submitter?.id==='recommend' ? 'recommend' : 'create';
  submitting = true; $('#submit').disabled = true;$('#recommend').disabled=true;
  $('#submit').firstElementChild.textContent = 'Adding your video…';
  try {
    const payload = {url:$('#url').value.trim(), count:Number($('#count').value), min_seconds:minimum, max_seconds:maximum,
      layout:document.querySelector('input[name="layout"]:checked').value, burn:$('#burn').checked, connection_id:youtubeConnectionKey(),ai_research:!$('#ai-research').disabled && $('#ai-research').checked,mode};
    if(mode==='create' && recommendationRef) payload.recommendation_ref=recommendationRef;
    if(mode==='create' && $('#automatic-upload').checked) {
      if(!payload.connection_id) throw new Error('Connect your YouTube channel before enabling automatic uploads.');
      if(!$('#automatic-audience').value || !$('#automatic-rights').checked) throw new Error('Choose an audience and confirm publishing rights for automatic uploads.');
      const selection=$('#automatic-privacy').value;let publishAt=null;
      if(selection==='scheduled') {
        const date=new Date($('#automatic-first-date').value);
        if(!Number.isFinite(date.getTime()) || date.getTime()<Date.now()+600000) throw new Error('Choose the first publication time at least 10 minutes ahead, allowing time to render and upload.');
        publishAt=date.toISOString();
      }
      let channel='your connected channel';try{channel=JSON.parse(localStorage.getItem('shortlist-youtube-profile'))?.channel?.title || channel;}catch(_){}
      if(!await showPopup({title:'Enable automatic uploads for this set?',message:`Channel: ${channel}\nVisibility: ${selection}${publishAt ? '\nFirst publication: '+new Date(publishAt).toLocaleString()+'\nSpacing: '+$('#automatic-interval').selectedOptions[0].textContent : ''}\n\nThe rendered Shorts and generated publishing details will upload automatically, without another review. Turning off automatic uploads stops remaining uploads. Uploads already started and confirmed schedules continue.`,confirmLabel:'Create & enable uploads'})) return;
      payload.automatic_upload={enabled:true,confirmed:true,rights:true,made_for_kids:$('#automatic-audience').value==='yes',privacy:selection==='scheduled' ? 'private' : selection,publish_at:publishAt,interval_minutes:Number($('#automatic-interval').value)};
    }
    const created = await request('/api/jobs', {method:'POST',body:JSON.stringify(payload)});
    const project = {id:created.id, token:created.token, sourceUrl:payload.url};
    projects.unshift(project); saveProjects(); openProject(project);
    recommendationRef=null;
    $('#job-panel').scrollIntoView({behavior:'smooth',block:'center'});
  } catch (error) {showError(error.message);}
  finally {submitting = false; $('#submit').firstElementChild.textContent = 'Find my Shorts'; $('#submit').disabled = !health?.worker_online;$('#recommend').disabled=!health?.worker_online;}
});

function openProject(project) {
  clearTimeout(pollTimer); active = project;
  window.dispatchEvent(new CustomEvent('shortlist-project-status',{detail:{project}}));
  $('#results').hidden = true; $('#results').replaceChildren();
  $('#job-panel').hidden = false;
  $('#job-panel').innerHTML = '<div class="job-card"><span class="mini-label">YOUR PROJECT</span><h3><span class="busy-mark"></span>Opening your project…</h3></div>';
  poll(project);
}

const processingStages = [
  {name:'Download', title:'Getting your source video', detail:'The studio is downloading the video and audio before editing can begin.', tip:'Longer videos and slower connections can make this stage take a little longer.'},
  {name:'Transcribe', title:'Listening to the video', detail:'Speech is being turned into a transcript so the studio can find complete spoken moments and create subtitles.', tip:'This can be the longest stage. On first use, the studio also downloads its speech model.'},
  {name:'Highlights', title:'Finding your best moments', detail:'The transcript is being checked for standalone sections that fit your chosen Short length.', tip:'Each selected clip should make sense on its own, with a clear opening and ending.'},
  {name:'Titles', title:'Preparing publishing details', detail:'Titles, descriptions, captions and tags are being prepared for the selected clips.', tip:'You can review and edit all publishing details before downloading or uploading.'},
  {name:'Render', title:'Creating your vertical Shorts', detail:'The studio is exporting MP4 files in your chosen layout and adding subtitles if you enabled them.', tip:'Clips render one at a time. You can preview each finished Short when the project is ready.'}
];

function renderJobProgress(job) {
  window.dispatchEvent(new CustomEvent('shortlist-project-status',{detail:{project:active}}));
  const recommending=job.mode==='recommend' || job.result?.kind==='recommendations';
  const cloud=!recommending && (job.progress?.total===6 || job.progress?.current>=5 || (job.status === 'complete' ? job.result?.storage === 'supabase' : health?.storage_backend === 'supabase' || /cloud storage/i.test(job.message || '')));
  const stages=recommending ? processingStages.slice(0,3) : cloud ? [...processingStages,{name:'Save',title:'Saving your finished Shorts',detail:'Your videos, subtitles and publishing files are being copied into your private cloud library.',tip:'Your project is marked ready after the files are saved. This stage depends on the studio’s upload speed.'}] : processingStages;
  const total=stages.length;
  const queued = job.status === 'queued', complete = job.status === 'complete', stopping=job.status==='cancelling';
  const failed = ['failed', 'expired','cancelled'].includes(job.status);
  const message = job.message || '';
  let stage = 0;
  if (/extracting|transcrib|speech model/i.test(message)) stage = 1;
  if (/selecting|standalone spoken|researching transcript|full transcript/i.test(message)) stage = 2;
  if (/writing|titles and captions/i.test(message)) stage = 3;
  if (/rendering|vertical format/i.test(message)) stage = 4;
  if (/cloud storage/i.test(message)) stage = 5;
  if(Number.isInteger(job.progress?.current)) stage=Math.max(0,Math.min(total-1,job.progress.current));
  const current = stages[stage];
  const noTransfer = !queued && !complete && !failed && stage===0 && job.progress?.percentages?.[0]===0 && Date.now()/1000-Number(job.created)>90;
  const elapsed = Math.max(0, Math.floor((Date.now() / 1000 - Number(job.created)) / 60));
  const elapsedLabel = Number.isFinite(elapsed) ? (elapsed < 1 ? 'Started less than a minute ago' : `${elapsed} min since submitted`) : '';
  let title = current.title, detail = current.detail, tip = current.tip;
  if (queued) {
    title = 'Your video is in the queue';
    const ahead = Math.max(0, Number(job.queue_ahead) || 0);
    detail = ahead ? `${ahead} project${ahead === 1 ? ' is' : 's are'} ahead of yours. Processing starts automatically when a slot is available.` : 'The studio is waiting for an available worker. Your request is saved.';
    tip = 'No need to submit again. You can return to this project from Recent projects in this browser.';
  } else if (complete) {
    title = 'Your Shorts are ready'; detail = 'Your videos, subtitles and publishing details are ready below.';
    tip = 'Preview the clips, check subtitles and review the titles before publishing.';
    if(job.result?.kind==='recommendations') {title='Your recommendations are ready';detail='The full spoken transcript has been scanned. Choose moments to create below.';tip='Recommendations are editorial judgments. Select up to five moments for a rendered set.';}
  } else if (failed) {
    title = job.status === 'expired' ? 'This project has expired' : job.status==='cancelled' ? 'Processing stopped' : /cancelled/i.test(message) ? 'Request cancelled' : 'Processing stopped';
    detail = message; tip = /cancelled/i.test(message) ? 'Your other project continues independently. Open it from Recent projects.' : 'Review the message above before starting another project.';
  }
  if(stopping){title='Stopping your project';detail='The worker will stop at the next safe checkpoint. An in-flight service request may take a moment to finish.';tip='Remaining automatic uploads for this job are disabled. Videos already uploaded to YouTube and confirmed schedules are unaffected.';}
  if(noTransfer && !stopping){title='Waiting for the source download';detail='The worker has started, but the source download has not reported progress. YouTube or the network may be delaying the transfer.';tip='You can stop this request and upload the video file in Create. Submitting another analysis will put it behind this job.';}
  const percentages=stages.map((_,index)=>complete ? 100 : queued ? 0 : Array.isArray(job.progress?.percentages) ? Math.max(0,Math.min(100,Math.floor(Number(job.progress.percentages[index]) || 0))) : index<stage ? 100 : 0);
  const overall=Math.min(complete ? 100 : 99,Math.floor(percentages.reduce((a,b)=>a+b,0)/total));
  const label = complete ? `${total} of ${total} stages complete` : queued ? 'Waiting to start' : failed ? 'Stopped' : `Stage ${stage + 1} of ${total} · ${current.name}`;
  $('#job-panel').innerHTML = `<div class="job-card job-progress ${failed ? 'failed' : ''}">
    <div class="job-progress-heading"><span class="mini-label">${complete ? 'READY TO REVIEW' : queued ? 'IN THE QUEUE' : failed ? 'PROJECT STATUS' : recommending ? 'ANALYZING YOUR VIDEO' : 'CREATING YOUR SHORTS'}</span><span class="job-elapsed">${complete || failed ? '' : escapeHTML(elapsedLabel)}</span></div>
    <h3>${complete || failed ? '' : '<span class="busy-mark"></span>'}${escapeHTML(title)}</h3>
    <p class="job-stage-detail">${escapeHTML(detail)}</p>
    <div class="job-progress-label"><strong>${escapeHTML(label)}</strong><span>Stages weighted equally · not time remaining</span></div>
    <div class="job-progress-track"><progress id="overall-progress" max="100" value="${overall}" aria-label="Overall processing progress" aria-valuetext="${overall}% overall; stages weighted equally"></progress><span class="progress-percent" style="color:${overall>=50 ? '#17200c' : '#f0f0e9'}">Overall ${overall}%</span></div>
    <ol class="job-stage-list" aria-label="Processing stages">${stages.map((item,index)=>{const percent=percentages[index],estimated=job.progress?.estimated?.[index] && percent<100;return `<li class="${percent===100 ? 'done' : !queued && !complete && !failed && index===stage ? 'active' : ''}" ${!queued && !complete && !failed && index===stage ? 'aria-current="step"' : ''}><div class="stage-heading"><span aria-hidden="true">${percent===100 ? '✓' : index+1}</span><strong>${item.name}</strong></div><div class="stage-meter"><progress max="100" value="${percent}" aria-label="${item.name} progress" aria-valuetext="${percent}%${estimated ? ' estimated' : ''}"></progress><span style="color:${percent>=50 ? '#17200c' : '#f0f0e9'}">${estimated ? '≈ ' : ''}${percent}%</span></div><small>${estimated ? 'Estimated' : percent===100 ? 'Complete' : queued || index>stage ? 'Waiting' : stopping ? 'Stopping' : failed ? 'Stopped' : percent===0 ? 'Starting' : 'Measured progress'}</small></li>`;}).join('')}</ol>
    ${!queued && !complete && !failed ? `<p class="job-live-message">Latest update: ${escapeHTML(message)}</p>` : ''}
    <div class="job-tip"><strong>${complete ? 'Before you publish' : 'Good to know'}</strong><p>${escapeHTML(tip)}</p></div>
    ${complete || failed ? '' : '<p class="job-background-note">Your project continues if you leave this page. Keep the processing PC and launcher running. Status refreshes every 4 seconds.</p>'}
    ${complete || failed ? '' : `<button type="button" id="stop-processing" class="secondary stop-processing" ${stopping ? 'disabled' : ''}>${stopping ? 'Stopping…' : 'Stop processing'}</button>`}
    </div>`;
  $('#stop-processing')?.addEventListener('click',async event=>{
    const project=active;if(!project) return;
    event.target.disabled=true;event.target.textContent='Stopping…';project.stopping=true;clearTimeout(pollTimer);
    try {
      const stopped=await request(`/api/jobs/${project.id}/cancel`,{method:'POST',body:'{}'},project);
      if(active?.id!==project.id) return;
      renderJobProgress(stopped);poll(project);
    } catch(error) {project.stopping=false;showError(error.message);if(active?.id===project.id) poll(project);}
  });
}

async function poll(project, failures = 0) {
  if (active?.id !== project.id) return;
  try {
    const job = await request('/api/jobs/' + project.id, {}, project);
    if (active?.id !== project.id) return;
    if(project.stopping && ['queued','processing'].includes(job.status)){job.status='cancelling';job.message='Stopping at the next safe checkpoint…';}
    $('#step-source').classList.remove('current');
    $('#step-find').classList.toggle('current', ['queued','processing'].includes(job.status));
    $('#step-download').classList.toggle('current', job.status === 'complete');
    if (job.status === 'complete') {
      renderJobProgress(job);
      project.title = job.result.source.title; project.sourceUrl = job.result.source.url; saveProjects();
      renderResults(job.result, project); return;
    }
    const done = ['failed','expired','cancelled'].includes(job.status);
    renderJobProgress(job);
    if (!done) pollTimer = setTimeout(() => poll(project), 4000);
  } catch (error) {
    if (active?.id !== project.id) return;
    $('#job-panel').innerHTML = `<div class="job-card failed"><h3>${escapeHTML(error.message)}</h3><p>${error.status === 404 ? 'This project may have expired or its access key is missing.' : 'Your project may still be processing. Reconnecting will not create another job.'}</p><button type="button" id="reconnect">Reconnect</button></div>`;
    $('#reconnect').addEventListener('click', () => poll(project));
    if (failures < 4 && error.status !== 404) pollTimer = setTimeout(() => poll(project, failures+1), Math.min(30000,5000*(failures+1)));
  }
}

function fileURL(project,index,kind,download=false) {
  return `${apiBase}/api/jobs/${project.id}/clips/${index}/${kind}?token=${encodeURIComponent(project.token)}${download ? '&download=1':''}`;
}
function timeLabel(seconds) {return `${Math.floor(seconds/60)}:${String(Math.floor(seconds%60)).padStart(2,'0')}`;}
function renderResults(result, project) {
  const root = $('#results'); root.hidden = false;
  if(result.kind==='recommendations') {renderRecommendations(result,project);return;}
  root.innerHTML = `<div class="results-heading"><div><span class="mini-label">03 / YOUR SHORTLIST</span><h2>Your moments, ready.</h2><p>${escapeHTML(result.source.title)} · ${result.clips.length} Short${result.clips.length === 1 ? '':'s'}</p></div></div>`;
  for (const warning of result.warnings || []) {const node = document.createElement('p');node.className='notice';node.textContent=warning;root.append(node);}
  if(result.evidence){const evidence=document.createElement('section');evidence.innerHTML=window.shortlistEditorialHTML({evidence:result.evidence,basis:'Available evidence for this source; no guarantee of future performance.'},escapeHTML);root.append(evidence);}
  result.clips.forEach((clip,index) => {
    const card=clipCard(clip,index,project);
    if(clip.moment_score){const assessment=document.createElement('div');assessment.className='moment-assessment';
      const heading=document.createElement('strong');heading.textContent=`Moment quality · ${Number(clip.moment_score.total)}/100`;
      const explanation=document.createElement('p');explanation.textContent=clip.analysis?.reason || clip.moment_score.basis;
      assessment.append(heading,explanation);card.prepend(assessment);}
    root.append(card);
  });
  window.dispatchEvent(new CustomEvent('shortlist-results', {detail:{project}}));
}
function renderRecommendations(result,project) {
  const root=$('#results');
  root.innerHTML=`<div class="results-heading"><div><span class="mini-label">RECOMMENDED SHORTS</span><h2>${Number(result.recommended_count)} moments worth testing.</h2><p>${escapeHTML(result.source.title)}</p></div></div><p>${escapeHTML(result.method)} · Transcript reviewed through ${timeLabel(result.transcript_end_seconds)}.</p><p class="notice">${escapeHTML(result.basis)}</p>${result.warning ? `<p class="notice">${escapeHTML(result.warning)}</p>` : ''}<div class="recommended-moments">${result.recommendations.map((clip,index)=>`<article class="recommended-moment"><label class="checkbox-row"><input type="checkbox" value="${index}" ${index<5 ? 'checked' : ''}><span><strong>${escapeHTML(clip.metadata.title)}</strong><small>${timeLabel(clip.start)} – ${timeLabel(clip.end)} · Moment quality ${Number((clip.moment_score || clip.score).total)}/100</small></span></label><p>${escapeHTML(clip.analysis?.reason || 'A complete spoken passage with a clear opening and suitable length. Review its context and payoff.')}</p>${window.shortlistEditorialHTML(clip.analysis,escapeHTML)}<details><summary>Review transcript</summary><p>${escapeHTML(clip.text)}</p></details></article>`).join('')}</div>${result.recommended_count ? '<button type="button" class="secondary" id="create-recommended">Create selected Shorts</button><p class="field-help">Select one to five moments per set. Your automatic-upload setting above applies only after you confirm creation.</p>' : '<p>No sufficiently complete spoken moments matched. Try a different duration or source video.</p>'}<p id="recommendation-message" role="status"></p>`;
  if(result.evidence){const evidence=document.createElement('section');evidence.innerHTML=window.shortlistEditorialHTML({evidence:result.evidence,basis:result.basis},escapeHTML);root.append(evidence);}
  $('#create-recommended')?.addEventListener('click',()=>{
    const indices=[...root.querySelectorAll('.recommended-moment input:checked')].map(input=>Number(input.value));
    if(!indices.length || indices.length>5){$('#recommendation-message').textContent='Select one to five recommendations.';return;}
    $('#url').value=result.source.url;
    for(const [selector,value] of [['#min-seconds',result.selection_settings.min_seconds],['#max-seconds',result.selection_settings.max_seconds],['#count',indices.length]]){
      const select=$(selector);
      if(![...select.options].some(option=>option.value===String(value))){const option=document.createElement('option');option.value=String(value);option.textContent=String(value);select.append(option);}
      select.value=String(value);
    }
    recommendationRef={id:project.id,token:project.token,indices};$('#create-form').requestSubmit($('#submit'));
  });
}
function clipCard(clip,index,project) {
  const card = document.createElement('article');card.className='clip-card';
  const m = clip.metadata;
  card.innerHTML = `<div class="clip-top"><h3>Short ${String(index+1).padStart(2,'0')}</h3><span>${timeLabel(clip.start)} – ${timeLabel(clip.end)} · ${(clip.end-clip.start).toFixed(1)} sec</span></div>
    <div class="clip-content"><div class="preview-column"><video controls preload="none" playsinline aria-label="Preview Short ${index+1}" src="${escapeHTML(fileURL(project,index,'video'))}"></video><div class="score-box"><strong class="score-total">${clip.score.total}</strong><span> / 100</span><small>PUBLISHING READINESS</small><small>Transcript and metadata rubric</small></div></div>
    <div><form class="edit-form"><label>Title<input name="title" type="text" value="${escapeHTML(m.title)}" maxlength="100" required></label><label>Social caption<textarea name="caption" maxlength="300" required>${escapeHTML(m.caption)}</textarea></label><label>Description<textarea class="description" name="description" maxlength="4000" required>${escapeHTML(m.description)}</textarea></label><label>Tags · comma separated<input name="tags" type="text" value="${escapeHTML(m.tags.join(', '))}"></label><label>Hashtags · space separated<input name="hashtags" type="text" value="${escapeHTML(m.hashtags.join(' '))}"></label><button class="secondary" type="submit">Save edits & update score ↗</button><p class="clip-message" aria-live="polite"></p></form></div></div>
    <details class="score-details"><summary>What’s behind this score?</summary><div class="score-factors"></div><p>${escapeHTML(clip.score.basis)}</p></details><details><summary>Read the selected transcript</summary><p>${escapeHTML(clip.text)}</p></details><div class="downloads"><a href="${escapeHTML(fileURL(project,index,'video',true))}" rel="noreferrer">↓ Download MP4</a><a href="${escapeHTML(fileURL(project,index,'subtitles'))}" rel="noreferrer">↓ Subtitles</a><a class="kit-link" href="${escapeHTML(fileURL(project,index,'package'))}" rel="noreferrer">↓ Publishing kit</a></div>`;
  if (clip.analysis) {
    const note=document.createElement('section');note.className='clip-ai-note';
    note.innerHTML=window.shortlistEditorialHTML(clip.analysis,escapeHTML);
    card.querySelector('.clip-top').after(note);
  }
  function factors(score) {
    card.querySelector('.score-total').textContent=score.total;
    card.querySelector('.score-factors').innerHTML=Object.entries(score.factors).map(([label,points])=>`<div class="factor"><span>${escapeHTML(label)}</span><strong>${points}</strong></div>`).join('');
  }
  factors(clip.score);
  card.querySelector('form').addEventListener('submit', async event => {
    event.preventDefault();const form=event.currentTarget, button=form.querySelector('button'), message=form.querySelector('.clip-message');
    const data=new FormData(form);
    const meta={title:data.get('title').trim(),caption:data.get('caption').trim(),description:data.get('description').trim(),tags:data.get('tags').split(',').map(x=>x.trim()).filter(Boolean),hashtags:data.get('hashtags').split(/\s+/).filter(Boolean)};
    button.disabled=true;message.textContent='Saving your changes…';
    try {
      const response=await request(`/api/jobs/${project.id}/clips/${index}`,{method:'PATCH',body:JSON.stringify(meta)},project);
      factors(response.clip.score);message.textContent='Saved. Your score and publishing kit are up to date.';
      card.querySelector('.kit-link').href=fileURL(project,index,'package')+'&v='+Date.now();
    } catch(error){message.textContent=error.message;}
    finally{button.disabled=false;}
  });
  return card;
}
$('#retry-connection').addEventListener('click',checkConnection);
renderHistory();checkConnection();
if (projects.length) openProject(projects.find(p=>p.id === new URLSearchParams(location.search).get('project')) || projects[0]);
