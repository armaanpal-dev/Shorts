'use strict';
(() => {
  const panel=$('#personal-research'), button=$('#channel-research-open');
  let generation=0, timer=null, activeTask=null;
  const pendingKey='shortlist-channel-research-task';
  const count=value=>value===null || value===undefined ? '—' : Number(value).toLocaleString();
  const checked=value=>new Date(value*1000).toLocaleString();
  function pending(value) {try {if(value) sessionStorage.setItem(pendingKey,JSON.stringify(value));else sessionStorage.removeItem(pendingKey);} catch (_) {}}
  function busy(value) {
    $('#personal-research-progress').hidden=!value;
    $('#personal-research-start').disabled=value;
    $('#personal-research-more').disabled=value;
  }
  function failure(message) {busy(false);$('#personal-research-error').textContent=message;$('#personal-research-error').hidden=false;}
  function render(data) {
    const plan=data.strategy || {}, videos=data.recommendations || [];
    $('#channel-research-results').innerHTML=`<div class="channel-study-head"><span class="mini-label">${escapeHTML(data.channel.title)} · CHECKED ${escapeHTML(checked(data.checked_at))}</span><h3>A strategy to test, backed by sources.</h3><p>${escapeHTML(data.method)}</p></div>
      <div class="channel-plan-grid"><section><span class="mini-label">POSITIONING</span><h4>${escapeHTML(plan.positioning)}</h4><p><strong>Suggested audience:</strong> ${escapeHTML(plan.audience)}</p><h4>Content pillars</h4><ul>${(plan.pillars || []).map(value=>`<li>${escapeHTML(value)}</li>`).join('')}</ul><h4>Formats to test</h4><ul>${(plan.formats || []).map(value=>`<li>${escapeHTML(value)}</li>`).join('')}</ul></section><section><span class="mini-label">YOUR NEXT SEVEN EXPERIMENTS</span><ol>${(plan.weekly_plan || []).map(value=>`<li>${escapeHTML(value)}</li>`).join('')}</ol></section></div>
      ${plan.limitations?.length ? `<details class="channel-study-limits"><summary>What this research can and cannot tell you</summary><ul>${plan.limitations.map(value=>`<li>${escapeHTML(value)}</li>`).join('')}</ul><p>No prediction confirms future virality. Review the source and compare real results after publication.</p></details>` : ''}
      <h3 class="channel-source-heading">Source videos for your channel</h3><p class="field-help">Fit labels are AI editorial judgments. Views, dates and license fields come from YouTube. Watch the source and confirm reuse rights before creating a Short.</p>
      <div class="video-list">${videos.filter(video=>/^[A-Za-z0-9_-]{11}$/.test(video.video_id)).map(video=>`<article class="video-choice channel-ai-video"><img src="https://i.ytimg.com/vi/${video.video_id}/hqdefault.jpg" alt="" loading="lazy"><div><div class="channel-source-badges"><span>${video.own_channel ? 'From your channel' : 'External source'}</span><span>${escapeHTML(video.fit)} fit</span></div><a class="video-title" href="https://www.youtube.com/watch?v=${video.video_id}" target="_blank" rel="noopener noreferrer">${escapeHTML(video.title)} ↗</a><p>${escapeHTML(video.channel)} · ${count(video.views)} views · ${escapeHTML(video.published ? new Date(video.published).toLocaleDateString() : 'Date unavailable')} · ${Math.floor(video.duration_seconds/60)}:${String(video.duration_seconds%60).padStart(2,'0')}</p><p>${count(video.views_per_day)} average views/day over its lifetime · License: ${escapeHTML(video.license || 'unknown')}</p>${video.observed_views_per_hour!==undefined ? `<p class="observed-growth">Measured: ${count(video.observed_views_per_hour)} new views/hour across ${Number(video.observation_hours)} hours between observations.</p>` : '<p>Recent view growth needs another observation at least one hour later.</p>'}<p><strong>Why review it:</strong> ${escapeHTML(video.reason)}</p><p><strong>Angle to check in the transcript:</strong> ${escapeHTML(video.short_angle)}</p><details><summary>Hook ideas and checks</summary><ul>${[...(video.hook_ideas || []),...(video.review_notes || [])].map(value=>`<li>${escapeHTML(value)}</li>`).join('')}</ul></details><label class="rights-check"><input type="checkbox"> I own this video or have permission to reuse it.</label><div class="video-actions"><button type="button" class="secondary" data-action="copy-video" data-url="https://www.youtube.com/watch?v=${video.video_id}">Copy link</button><button type="button" class="secondary" data-action="start-video" data-url="https://www.youtube.com/watch?v=${video.video_id}">Create researched Shorts ↗</button></div><p class="video-message" role="status"></p></div></article>`).join('') || '<p class="notice">No unseen source videos matched this pass. Try a more specific focus or research another angle. Your channel plan is still available above.</p>'}</div>
      ${data.recent_uploads?.length ? `<details class="channel-study-limits"><summary>Your recent public uploads: observed evidence</summary><div class="channel-evidence-table"><table><thead><tr><th>Video</th><th>Views</th><th>Likes</th><th>Comments</th></tr></thead><tbody>${data.recent_uploads.slice(0,12).map(video=>`<tr><td><a href="https://www.youtube.com/watch?v=${encodeURIComponent(video.video_id)}" target="_blank" rel="noopener noreferrer">${escapeHTML(video.title)}</a></td><td>${count(video.views)}</td><td>${count(video.likes)}</td><td>${count(video.comments)}</td></tr>`).join('')}</tbody></table></div></details>` : ''}`;
    $('#personal-research-more').hidden=false;
  }
  async function monitor(task,key,run,failures=0) {
    if (run!==generation || key!==youtubeConnectionKey()) return;
    try {
      const data=await request('/api/ai/research/status',{method:'POST',body:JSON.stringify({connection_id:key,task_id:task})},null,40000);
      if (run!==generation || key!==youtubeConnectionKey()) return;
      $('#personal-research-message').textContent=data.message || 'Researching your channel…';
      if (data.status==='complete') {render(data.result);busy(false);pending(null);activeTask=null;return;}
      if (data.status==='failed') {failure(data.message);pending(null);activeTask=null;return;}
      timer=setTimeout(()=>monitor(task,key,run),3000);
    } catch (error) {
      if (run!==generation) return;
      if (failures<3 && ![400,404,410].includes(error.status)) {
        $('#personal-research-message').textContent='Your analysis may still be running. Reconnecting to its saved status…';
        timer=setTimeout(()=>monitor(task,key,run,failures+1),5000);
      } else failure(error.message);
    }
  }
  async function begin(refresh=false) {
    const key=youtubeConnectionKey();
    if (!key) return showPopup({title:'Connect your channel first',message:'Connect the YouTube channel you want to research, then return here.',confirmLabel:'Got it',cancelLabel:null});
    const run=++generation;clearTimeout(timer);busy(true);
    $('#personal-research-error').hidden=true;
    $('#personal-research-message').textContent='Starting your channel research…';
    try {
      const result=await request('/api/ai/research',{method:'POST',body:JSON.stringify({connection_id:key,focus:$('#channel-focus').value.trim(),refresh})},null,40000);
      if (run!==generation || key!==youtubeConnectionKey()) return;
      if (result.status==='complete') {render(result.result);busy(false);pending(null);return;}
      activeTask=result.task_id;
      let profile=null;try {profile=JSON.parse(localStorage.getItem('shortlist-youtube-profile'));} catch (_) {}
      pending({task_id:activeTask,channel_id:profile?.channel?.id});
      monitor(activeTask,key,run);
    } catch (error) {if(run===generation) failure(error.message);}
  }
  button.addEventListener('click',()=>{panel.hidden=false;panel.scrollIntoView({behavior:'smooth',block:'start'});$('#channel-focus').focus({preventScroll:true});});
  $('#personal-research-form').addEventListener('submit',event=>{event.preventDefault();begin(false);});
  $('#personal-research-more').addEventListener('click',()=>begin(true));
  function resume(channel) {
    let saved;try {saved=JSON.parse(sessionStorage.getItem(pendingKey));} catch (_) {}
    if (!saved?.task_id || saved.channel_id!==channel?.id || activeTask===saved.task_id || !youtubeConnectionKey()) return;
    activeTask=saved.task_id;panel.hidden=false;busy(true);$('#personal-research-message').textContent='Restoring your channel research…';
    monitor(activeTask,youtubeConnectionKey(),++generation);
  }
  window.addEventListener('shortlist-channel-change',event=>{
    if (event.detail?.connected) {resume(event.detail.channel);return;}
    generation++;clearTimeout(timer);activeTask=null;panel.hidden=true;$('#channel-research-results').replaceChildren();busy(false);
  });
  try {resume(JSON.parse(localStorage.getItem('shortlist-youtube-profile'))?.channel);} catch (_) {}
  if (new URLSearchParams(location.search).get('research')==='channel') panel.hidden=false;
})();
