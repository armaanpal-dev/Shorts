'use strict';
(() => {
  let history = null, view = 'shorts', generation = 0, timer = null;
  const date = value => value ? new Date(typeof value === 'number' ? value*1000 : value).toLocaleDateString(undefined,{day:'numeric',month:'short',year:'numeric'}) : 'Not recorded';
  const count = value => value === null || value === undefined ? '—' : Number(value).toLocaleString();
  const badge = (status, label = ({cancelling:'Stopping',cancelled:'Stopped'}[status] || status)) => `<span class="account-badge ${['complete','processing','uploading','failed','expired','queued','unknown'].includes(status) ? status : ''}">${escapeHTML(label)}</span>`;
  function savedProjects() {
    try {return JSON.parse(localStorage.getItem('shortlist-projects') || '[]').filter(p=>/^[a-f0-9]{32}$/.test(p.id) && typeof p.token==='string').slice(0,100).map(p=>({id:p.id,token:p.token}));}
    catch (_) {return [];}
  }
  function safeLink(url) {
    try {const parsed = new URL(url);return parsed.protocol==='https:' && ['www.youtube.com','youtube.com','youtu.be'].includes(parsed.hostname) ? parsed.href : '#';} catch (_) {return '#';}
  }
  function renderProfile() {
    const channel = history.channel, stats = channel.statistics || {};
    const picture = (() => {try {return new URL(channel.thumbnail).protocol==='https:' ? channel.thumbnail : '';} catch (_) {return '';}})();
    $('#account-profile').innerHTML = `<div class="account-avatar">${picture ? `<img src="${escapeHTML(picture)}" alt="${escapeHTML(channel.title)} channel picture" referrerpolicy="no-referrer">` : `<span>${escapeHTML(channel.title.slice(0,1))}</span>`}</div>
      <div class="account-profile-main"><span class="mini-label">CONNECTED YOUTUBE CHANNEL</span><h2>${escapeHTML(channel.title)}</h2><p>${escapeHTML(channel.handle || 'YouTube creator')} · Joined Shortlist ${escapeHTML(date(history.account.created))}</p><a href="https://www.youtube.com/channel/${encodeURIComponent(channel.id)}" target="_blank" rel="noopener noreferrer">View channel ↗</a><p><a class="account-action" href="/?research=channel">Research my channel ✦</a></p></div>
      <dl class="account-channel-numbers"><div><dt>Subscribers</dt><dd>${count(stats.subscribers)}</dd></div><div><dt>Channel videos</dt><dd>${count(stats.videos)}</dd></div><div><dt>Channel views</dt><dd>${count(stats.views)}</dd></div></dl>
      <details class="account-channel-details"><summary>Channel details</summary><dl><div><dt>Channel ID</dt><dd>${escapeHTML(channel.id)}</dd></div><div><dt>Channel created</dt><dd>${escapeHTML(date(channel.created_at))}</dd></div><div><dt>Profile last saved</dt><dd>${escapeHTML(date(history.account.updated))}</dd></div></dl>${channel.description ? `<p>${escapeHTML(channel.description)}</p>` : ''}</details>`;
    $('#account-stats').innerHTML = [['Shorts created',history.stats.shorts],['Uploaded to YouTube',history.stats.uploaded],['Projects',history.stats.projects]].map(([label,value])=>`<div><span>${label}</span><strong>${count(value)}</strong></div>`).join('');
  }
  function metadataDetails(meta = {}) {
    return `<details class="account-metadata"><summary>Publishing details</summary><dl>${[['Title',meta.title],['Social caption',meta.caption],['Description',meta.description],['Tags',(meta.tags || []).join(', ')],['Hashtags',(meta.hashtags || []).join(' ')]].filter(([,value])=>value).map(([label,value])=>`<div><dt>${label}</dt><dd>${escapeHTML(value)}</dd></div>`).join('')}</dl></details>`;
  }
  function projectLink(project) {
    return project.access_token ? `<a class="account-action" data-project="${project.id}" href="/?project=${project.id}">Open project ↗</a>` : '';
  }
  function mediaURL(project, index, kind, download = false) {
    return `${apiBase}/api/jobs/${project.id}/clips/${index}/${kind}?token=${encodeURIComponent(project.access_token)}${download ? '&download=1' : ''}`;
  }
  function renderLibrary() {
    if (!history) return;
    const query = $('#account-search').value.trim().toLowerCase();
    const matches = (...values) => values.join(' ').toLowerCase().includes(query);
    let cards = [];
    if (view === 'shorts') {
      for (const project of history.projects) for (const clip of project.clips) {
        const meta = clip.metadata || {}, upload = history.uploads.find(u=>u.job===project.id && u.clip===clip.index && u.status==='complete');
        if (!matches(meta.title,project.source.title,meta.caption)) continue;
        const available = project.media_available && project.access_token;
        cards.push(`<article class="account-short-card"><div class="account-short-preview">${available ? `<video controls playsinline preload="none" aria-label="Preview ${escapeHTML(meta.title || 'Short')}" src="${escapeHTML(mediaURL(project,clip.index,'video'))}"></video>` : '<div class="account-media-expired"><span>▹</span><strong>Download expired</strong><p>Your Short’s details are saved below.</p></div>'}</div>
          <div class="account-card-body"><div class="account-card-top"><span class="mini-label">SHORT ${clip.index+1} · ${Math.round(clip.end-clip.start)} SEC</span>${upload ? badge('complete','Uploaded') : badge(available ? 'complete' : 'expired', available ? 'Ready' : 'Media expired')}</div><h3>${escapeHTML(meta.title || `Short ${clip.index+1}`)}</h3><p class="account-card-subtitle">${escapeHTML(project.source.title)} · ${escapeHTML(date(project.created))}</p>${meta.caption ? `<p>${escapeHTML(meta.caption)}</p>` : ''}
          <div class="account-card-actions">${available ? `<a class="account-action" href="${escapeHTML(mediaURL(project,clip.index,'video',true))}" rel="noreferrer">Download MP4 ↓</a><a class="account-action" href="${escapeHTML(mediaURL(project,clip.index,'package'))}" rel="noreferrer">Publishing kit ↓</a>` : ''}${projectLink(project)}${upload && /^[A-Za-z0-9_-]{11}$/.test(upload.video_id || '') ? `<a class="account-action" href="https://studio.youtube.com/video/${upload.video_id}/edit" target="_blank" rel="noopener noreferrer">YouTube Studio ↗</a>` : ''}</div>${metadataDetails(meta)}</div></article>`);
      }
    } else if (view === 'uploads') {
      for (const upload of history.uploads) {
        const meta = upload.metadata || {};
        if (!matches(meta.title,meta.description,upload.video_id)) continue;
        const video = /^[A-Za-z0-9_-]{11}$/.test(upload.video_id || '') ? upload.video_id : null;
        cards.push(`<article class="account-upload-card"><div class="account-card-top"><span class="mini-label">YOUTUBE UPLOAD</span>${badge(upload.status, upload.status==='complete' ? 'Uploaded' : upload.status)}</div><h3>${escapeHTML(meta.title || `Short ${upload.clip+1}`)}</h3><p class="account-card-subtitle">${escapeHTML(date(upload.created || upload.updated))}</p>${upload.publish_at ? `<p class="account-schedule">${upload.actual_publish_at ? 'Publication time confirmed by YouTube' : 'Requested publication (not confirmed)'}: ${escapeHTML(new Date(upload.actual_publish_at || upload.publish_at).toLocaleString())} (${escapeHTML(Intl.DateTimeFormat().resolvedOptions().timeZone)}). Manage the schedule in YouTube Studio.</p>` : ''}<dl class="account-upload-facts"><div><dt>Visibility at upload</dt><dd>${escapeHTML(upload.actual_privacy || (upload.privacy ? `${upload.privacy} (requested)` : 'Check YouTube Studio'))}</dd></div><div><dt>Audience</dt><dd>${upload.made_for_kids === null ? 'Not recorded' : upload.made_for_kids ? 'Made for kids' : 'Not made for kids'}</dd></div><div><dt>Video ID</dt><dd>${escapeHTML(video || 'Not available yet')}</dd></div></dl><p>${escapeHTML(upload.message)}</p><div class="account-card-actions">${video ? `<a class="account-action" href="https://studio.youtube.com/video/${video}/edit" target="_blank" rel="noopener noreferrer">Open YouTube Studio ↗</a><a class="account-action" href="https://www.youtube.com/watch?v=${video}" target="_blank" rel="noopener noreferrer">View video ↗</a>` : ''}</div>${metadataDetails(meta)}</article>`);
      }
    } else {
      for (const project of history.projects) {
        if (!matches(project.source.title,project.message)) continue;
        cards.push(`<article class="account-project-card"><div class="account-card-top"><span class="mini-label">VIDEO PROJECT</span>${badge(project.status)}</div><h3>${escapeHTML(project.source.title)}</h3><p class="account-card-subtitle">${escapeHTML(date(project.created))} · ${project.clips.length || project.requested_clips || 0} Shorts</p><p>${escapeHTML(project.message)}</p><div class="account-card-actions">${projectLink(project)}${project.source.url ? `<a class="account-action" href="${escapeHTML(safeLink(project.source.url))}" target="_blank" rel="noopener noreferrer">Source video ↗</a>` : ''}</div></article>`);
      }
    }
    $('#account-library').innerHTML = cards.join('') || `<div class="account-empty"><span>✦</span><h3>${query ? 'No matches in your library' : view==='uploads' ? 'Your uploads will appear here' : view==='projects' ? 'Your projects start here' : 'Your first Short is waiting'}</h3><p>${query ? 'Try another title or clear your search.' : 'Create a Short in the studio while your channel is connected to save it to this account.'}</p>${query ? '' : '<a class="account-action" href="/#workspace">Open the studio ↗</a>'}</div>`;
    document.querySelectorAll('[data-view]').forEach(button=>{button.setAttribute('aria-selected',String(button.dataset.view===view));button.tabIndex=button.dataset.view===view ? 0 : -1;});
    $('#account-library').setAttribute('aria-labelledby',`tab-${view}`);
  }
  async function loadHistory() {
    clearTimeout(timer);
    const current = ++generation, key = youtubeConnectionKey();
    if (!key) {
      history = null; $('#account-content').hidden = true;
      $('#account-profile').replaceChildren(); $('#account-library').replaceChildren(); $('#account-stats').replaceChildren();
      $('#account-status').textContent = 'Connect your YouTube channel to see its saved profile, Shorts and uploads.';
      return;
    }
    $('#account-status').textContent = 'Loading your saved channel history…';
    $('#account-refresh').disabled = true;
    try {
      const data = await request('/api/account',{method:'POST',body:JSON.stringify({connection_id:key, projects:savedProjects()})},null,40000);
      if (current !== generation || key !== youtubeConnectionKey()) return;
      history = data; $('#account-content').hidden = false;
      renderProfile(); renderLibrary();
      $('.account-retention').textContent = data.storage_backend === 'supabase' ? 'New Shorts and publishing files are saved in your private cloud library. Older local-only downloads keep their original expiry. Uploaded videos remain in YouTube Studio.' : 'History is saved to your channel account. Video downloads expire after the studio’s retention period; videos uploaded to YouTube remain in YouTube Studio.';
      $('#account-status').textContent = `History for ${data.channel.title} · Last refreshed ${new Date().toLocaleTimeString(undefined,{hour:'2-digit',minute:'2-digit'})}`;
      if (data.projects.some(p=>['queued','processing','cancelling'].includes(p.status)) || data.uploads.some(u=>u.status==='uploading')) timer = setTimeout(loadHistory,15000);
    } catch (error) {
      if (current !== generation) return;
      if (error.status===410) {history=null;$('#account-content').hidden=true;}
      $('#account-status').textContent = error.status===410 ? 'Reconnect your YouTube channel above to access its saved history. Your database records are still saved.' : error.message;
    } finally {if (current===generation) $('#account-refresh').disabled=false;}
  }
  document.querySelectorAll('[data-view]').forEach(button=>{
    button.addEventListener('click',()=>{view=button.dataset.view;renderLibrary();});
    button.addEventListener('keydown',event=>{
      const tabs=[...document.querySelectorAll('[data-view]')], index=tabs.indexOf(button);
      const next=event.key==='ArrowRight' ? (index+1)%tabs.length : event.key==='ArrowLeft' ? (index+tabs.length-1)%tabs.length : event.key==='Home' ? 0 : event.key==='End' ? tabs.length-1 : null;
      if (next!==null) {event.preventDefault();tabs[next].click();tabs[next].focus();}
    });
  });
  $('#account-library').addEventListener('click',event=>{
    const link=event.target.closest('[data-project]');
    if (!link || !history) return;
    const project=history.projects.find(p=>p.id===link.dataset.project);
    if (!project?.access_token) {event.preventDefault();return;}
    try {
      const recent=JSON.parse(localStorage.getItem('shortlist-projects') || '[]');
      localStorage.setItem('shortlist-projects',JSON.stringify([{id:project.id,token:project.access_token,title:project.source.title,sourceUrl:project.source.url},...recent.filter(p=>p.id!==project.id)].slice(0,10)));
    } catch (_) {event.preventDefault();showPopup({title:'Browser storage is unavailable',message:'Allow site storage to open this project in the studio. Downloads on this page are still available.',confirmLabel:'Got it',cancelLabel:null});}
  });
  $('#account-search').addEventListener('input',renderLibrary);
  $('#account-refresh').addEventListener('click',loadHistory);
  window.addEventListener('shortlist-channel-change',()=>{history=null;$('#account-content').hidden=true;loadHistory();});
  loadHistory();
})();
