'use strict';
(() => {
  const connect = document.querySelector('#youtube-connect');
  const disconnect = document.querySelector('#youtube-disconnect');
  const channelLabel = document.querySelector('#youtube-channel');
  const accountMessage = document.querySelector('#youtube-account-message');
  const channelDetails = document.querySelector('#youtube-channel-details');
  const scopes = ['https://www.googleapis.com/auth/youtube.upload', 'https://www.googleapis.com/auth/youtube.readonly'];
  let tokenClient = null, session = null, expiryTimer = null;
  let displayedChannel;
  const storageKey = 'shortlist-youtube-connection';
  const profileKey = 'shortlist-youtube-profile';
  let remembered = null, restoreTimer = null;
  let authorizationTimer = null, connecting = false;

  function connectionError(message) {
    accountMessage.textContent = message;
    accountMessage.setAttribute('role', 'alert');
    accountMessage.scrollIntoView({behavior:'smooth', block:'center'});
    showPopup({title:'YouTube connection needs attention', message, confirmLabel:'Got it', cancelLabel:null});
  }
  try {
    const cached = JSON.parse(localStorage.getItem(profileKey));
    if (cached?.connection_id === savedConnection() && cached.expires_at * 1000 > Date.now()
        && typeof cached.channel?.title === 'string' && typeof cached.channel?.id === 'string') remembered = cached;
  } catch (_) { /* A cached channel is optional; the server remains authoritative. */ }
  function savedConnection() {
    try {return localStorage.getItem(storageKey);} catch (_) {return null;}
  }
  function saveConnection(value) {
    try {
      if (value) localStorage.setItem(storageKey, value);
      else {localStorage.removeItem(storageKey); localStorage.removeItem(profileKey);}
      return true;
    } catch (_) {return false;}
  }
  // Several channels per user: {channel_id: {connection_id, title, handle, thumbnail}} in yt-connections.
  function connections() {
    try {const map = JSON.parse(localStorage.getItem('yt-connections')); return map && typeof map === 'object' && !Array.isArray(map) ? map : {};} catch (_) {return {};}
  }
  function rememberChannel(connection, remove = false) {
    const id = connection?.channel?.id; if (typeof id !== 'string' || !id) return;
    const map = connections();
    if (remove) delete map[id];
    else map[id] = {connection_id:connection.connection_id, title:String(connection.channel.title || ''),
      handle:String(connection.channel.handle || ''), thumbnail:String(connection.channel.thumbnail || '')};
    try {localStorage.setItem('yt-connections', JSON.stringify(map));} catch (_) {}
  }
  function setSession(connection) {
    clearTimeout(restoreTimer);
    rememberChannel(connection);
    session = connection;
    remembered = connection;
    const saved = saveConnection(connection.connection_id);
    try {localStorage.setItem(profileKey, JSON.stringify(connection));} catch (_) {}
    clearTimeout(expiryTimer);
    expiryTimer = setTimeout(() => {
      clearSession(); accountMessage.textContent = 'Google authorization expired. Reconnect your channel to upload; your video projects are unaffected.';
    }, Math.max(1, connection.expires_at * 1000 - Date.now()));
    refresh();
    window.dispatchEvent(new CustomEvent('shortlist-channel-change', {detail:{connected:true, channel:session.channel}}));
    accountMessage.textContent = saved
      ? 'Your channel stays connected after reloading in this browser until Google authorization expires (about an hour). Uploads happen only when you confirm them.'
      : 'Connected. Browser storage is unavailable, so reloading will require reconnecting your channel.';
  }

  function showChannel() {
    const channel = session?.channel || remembered?.channel || null;
    if (displayedChannel === channel) {
      const status = channelDetails.querySelector('.youtube-channel-status');
      if (status) status.textContent = session ? 'Connected channel' : 'Restoring connection';
      return;
    }
    displayedChannel = channel;
    channelDetails.replaceChildren();
    channelDetails.hidden = !channel;
    if (!channel) return;

    const avatar = document.createElement('div');
    avatar.className = 'youtube-channel-avatar';
    avatar.setAttribute('aria-hidden', 'true');
    const initials = document.createElement('span');
    initials.textContent = channel.title.trim().slice(0, 1).toUpperCase() || 'Y';
    avatar.append(initials);
    if (channel.thumbnail) {
      try {
        const url = new URL(channel.thumbnail);
        if (url.protocol === 'https:') {
          const picture = document.createElement('img');
          picture.alt = ''; picture.referrerPolicy = 'no-referrer';
          picture.addEventListener('load', () => {initials.hidden = true;});
          picture.addEventListener('error', () => {picture.remove(); initials.hidden = false;});
          picture.src = url.href;
          avatar.append(picture);
        }
      } catch (_) { /* Keep the initial when a channel picture is unavailable. */ }
    }
    const info = document.createElement('div');
    info.className = 'youtube-channel-info';
    const status = document.createElement('span');
    status.className = 'youtube-channel-status'; status.textContent = session ? 'Connected channel' : 'Restoring connection';
    const title = document.createElement('strong'); title.textContent = channel.title;
    const identity = document.createElement('p');
    identity.textContent = [channel.handle, `Channel ID: ${channel.id}`].filter(Boolean).join(' · ');
    const link = document.createElement('a');
    link.href = `https://www.youtube.com/channel/${encodeURIComponent(channel.id)}`;
    link.target = '_blank'; link.rel = 'noopener noreferrer'; link.textContent = 'View channel on YouTube ↗';
    info.append(status, title, identity, link);
    channelDetails.append(avatar, info);
  }

  function refresh() {
    showChannel();
    channelLabel.textContent = session ? `Connected to ${session.channel.title}` : remembered ? `Restoring ${remembered.channel.title}…` : 'Connect your channel to upload finished Shorts from this page.';
    connect.textContent = session ? 'Change channel' : remembered ? 'Retry connection' : 'Connect YouTube channel';
    disconnect.hidden = !session && !remembered;
    const researchButton=document.querySelector('#channel-research-open');
    if (researchButton) researchButton.disabled=!session;
    document.querySelectorAll('.youtube-upload').forEach(button => { button.disabled = !session || button.dataset.busy === 'true'; });
  }
  function clearSession() {
    session = null;
    remembered = null;
    saveConnection(null);
    clearTimeout(expiryTimer);
    clearTimeout(restoreTimer);
    refresh();
    window.dispatchEvent(new CustomEvent('shortlist-channel-change', {detail:{connected:false}}));
  }
  async function initialize(attempt = 0) {
    clearTimeout(restoreTimer);
    connect.disabled = true;
    refresh();
    try {
      const config = await request('/api/youtube/config');
      if (!config.client_id) {
        accountMessage.textContent = 'Channel connection needs Google setup on the processing PC. You can still download your Shorts.';
        return;
      }
      const saved = savedConnection();
      if (saved) {
        accountMessage.textContent = 'Restoring your YouTube channel…';
        try {
          setSession(await request('/api/youtube/session', {method:'POST', body:JSON.stringify({connection_id:saved})}, null, 40000));
        } catch (error) {
          if (error.status === 410) clearSession();
          else if (attempt < 3) restoreTimer = setTimeout(() => initialize(attempt + 1), 5000 * (attempt + 1));
          accountMessage.textContent = error.message;
        }
      }
      if (!window.google?.accounts?.oauth2) {
        await new Promise((resolve, reject) => {
          const script = document.createElement('script');
          script.src = 'https://accounts.google.com/gsi/client';
          script.onload = resolve;
          script.onerror = () => {script.remove(); reject(new Error('Google sign-in could not load. Check your connection and retry.'));};
          document.head.append(script);
        });
      }
      tokenClient = google.accounts.oauth2.initTokenClient({
        client_id: config.client_id, scope: [...scopes, 'https://www.googleapis.com/auth/yt-analytics.readonly'].join(' '),
        callback: async response => {
          clearTimeout(authorizationTimer);
          connecting = true;
          connect.disabled = true;
          accountMessage.setAttribute('role', 'status');
          accountMessage.textContent = 'Google authorization received. Checking your YouTube channel and saving the connection…';
          try {
            if (response.error) {
              throw new Error('Google did not approve the connection. Try again and choose Continue on the permission screen.');
            }
            if (!response.access_token || !google.accounts.oauth2.hasGrantedAllScopes(response, ...scopes)) {
              throw new Error('Both YouTube permissions are required. Connect again, select both permissions (or Select all), then choose Continue.');
            }
            setSession(await request('/api/youtube/connection', {method:'POST', body:JSON.stringify({access_token:response.access_token,
              expires_in:Number(response.expires_in)})}, null, 40000));
          } catch (error) {
            clearSession();
            connectionError(error.name === 'TimeoutError' || error.name === 'AbortError'
              ? 'Google authorization succeeded, but the studio did not finish connecting in time. Check the studio connection and try again.' : error.message);
          }
          finally {connecting = false; connect.disabled = false; refresh();}
        },
        error_callback: error => {
          clearTimeout(authorizationTimer);
          if (connecting || session) return;
          connect.disabled = false;
          connectionError(error.type === 'popup_failed_to_open'
            ? 'Google sign-in was blocked. Allow popups for this website, then connect again.'
            : 'Google sign-in closed before the connection finished. Connect again and approve both YouTube permissions.');
        }
      });
      if (!session && !saved) accountMessage.textContent = 'Connect once to keep your channel available across page reloads while Google authorization is valid.';
    } catch (error) {
      accountMessage.textContent = error.message;
      if (savedConnection() && attempt < 3) restoreTimer = setTimeout(() => initialize(attempt + 1), 5000 * (attempt + 1));
    }
    finally {connect.disabled = false; refresh();}
  }
  connect.addEventListener('click', () => {
    if (!tokenClient || (!session && savedConnection())) {initialize(); return;}
    clearSession();
    connect.disabled = true;
    accountMessage.setAttribute('role', 'status');
    accountMessage.textContent = 'Choose your Google account and YouTube channel in the popup.';
    clearTimeout(authorizationTimer);
    authorizationTimer = setTimeout(() => {
      if (!connecting && !session) {
        connect.disabled = false;
        connectionError('Google has not returned authorization yet. Finish the permission screen, or close it and connect again. If the popup already closed, reload this page and retry.');
      }
    }, 120000);
    try {tokenClient.requestAccessToken({prompt:'consent'});}
    catch (_) {
      clearTimeout(authorizationTimer); connect.disabled = false;
      connectionError('Google sign-in could not start. Allow popups for this website and retry.');
    }
  });
  disconnect.addEventListener('click', async () => {
    const connectionId = session?.connection_id || remembered?.connection_id;
    rememberChannel(session || remembered, true);
    clearSession();
    connect.disabled = true;
    accountMessage.textContent = 'Disconnecting your YouTube channel…';
    try {
      const result = await request('/api/youtube/disconnect', {method:'POST', body:JSON.stringify({connection_id:connectionId})});
      accountMessage.textContent = result.revoked ? 'Disconnected. Your saved channel connection has been removed.'
        : 'Disconnected from this browser. Google revocation could not be confirmed; you can remove Shortlist in Google Account connections.';
    } catch (_) {
      accountMessage.textContent = 'Disconnected from this browser. The service could not confirm revocation; remove Shortlist in Google Account connections to revoke access.';
    } finally {connect.disabled = false;}
  });

  // The planner's channel switcher makes another saved connection the active one for uploads too.
  window.addEventListener('shortlist-switch-channel', async event => {
    const id = event.detail?.connection_id;
    if (typeof id !== 'string' || !id || id === session?.connection_id) return;
    try {setSession(await request('/api/youtube/session', {method:'POST', body:JSON.stringify({connection_id:id})}, null, 40000));}
    catch (error) {accountMessage.textContent = error.message;}
  });

  function publishingControls(card, index, project) {
    if(card.querySelector('.youtube-publish')) return;
    const section = document.createElement('section');
    section.className = 'youtube-publish';
    section.setAttribute('aria-label', `Publish Short ${index+1} to YouTube`);
    section.innerHTML = `<div class="publishing-panel-heading"><span class="publishing-icon" aria-hidden="true">↗</span><div><span class="mini-label">PUBLISH THIS SHORT</span><h4>Upload & schedule</h4></div></div><p>Upload now or choose a publication time. These controls stay available when you reopen this project. Uses the rendered MP4 and publishing details above.</p>
      <label class="checkbox-row"><input class="youtube-schedule-toggle" type="checkbox" role="switch"><span>Schedule this Short<small>Choose a date and time for public publication.</small></span></label>
      <div class="youtube-options"><label>Visibility<select class="youtube-privacy"><option value="private">Private</option><option value="unlisted">Unlisted</option><option value="public">Public</option><option value="scheduled">Schedule publication</option></select></label>
      <label>Audience<select class="youtube-audience"><option value="">Choose an audience</option><option value="no">Not made for kids</option><option value="yes">Made for kids</option></select></label></div>
      <p class="youtube-visibility-hint">Private videos appear in YouTube Studio, not on your public channel page.</p>
      <div class="youtube-schedule" hidden><label>Publication date and time<input class="youtube-publish-at" type="datetime-local" step="60"></label><p class="youtube-timezone"></p><p>Uploads privately now. YouTube publishes it publicly at this time. Finish uploading before the publication time; after YouTube confirms the schedule, you can close the app. Change or cancel a confirmed schedule in YouTube Studio.</p></div>
      <label class="checkbox-row"><input type="checkbox" class="youtube-rights"><span>I own this video or have permission to upload it to my channel.</span></label>
      <button class="secondary youtube-upload" type="button" disabled>Upload this Short</button>
      <div class="youtube-upload-progress" hidden><div class="youtube-upload-progress-label"></div><progress max="100" aria-label="Video upload to YouTube"></progress></div>
      <p class="youtube-upload-message" role="status"></p>`;
    card.append(section);
    const button = section.querySelector('button');
    const message = section.querySelector('.youtube-upload-message');
    const uploadProgress = section.querySelector('.youtube-upload-progress');
    const uploadBar = uploadProgress.querySelector('progress');
    const uploadLabel = uploadProgress.querySelector('.youtube-upload-progress-label');
    const schedule=section.querySelector('.youtube-schedule'),dateInput=section.querySelector('.youtube-publish-at');
    const zone=Intl.DateTimeFormat().resolvedOptions().timeZone;
    section.querySelector('.youtube-timezone').textContent=`Your device time zone: ${zone}. Choose a time at least 10 minutes from now.`;
    function minimumDate() {
      const date=new Date(Date.now()+11*60000);
      dateInput.min=new Date(date.getTime()-date.getTimezoneOffset()*60000).toISOString().slice(0,16);
    }
    dateInput.addEventListener('focus',minimumDate);minimumDate();
    section.querySelector('.youtube-schedule-toggle').addEventListener('change',event=>{
      section.querySelector('.youtube-privacy').value=event.target.checked ? 'scheduled' : 'private';
      section.querySelector('.youtube-privacy').dispatchEvent(new Event('change'));
    });
    section.querySelector('.youtube-privacy').addEventListener('change', event => {
      section.querySelector('.youtube-schedule-toggle').checked=event.target.value==='scheduled';
      schedule.hidden=event.target.value!=='scheduled';
      button.textContent=event.target.value==='scheduled' ? 'Upload & schedule this Short' : 'Upload this Short';
      section.querySelector('.youtube-visibility-hint').textContent = {
        private:'Private videos appear in YouTube Studio, not on your public channel page.',
        unlisted:'Unlisted videos can be watched with their link, but do not appear on your public channel page.',
        public:'Public videos can appear on your channel once YouTube finishes processing and any required checks.',
        scheduled:'Choose a separate publication time for each Short in this set. Videos stay private until publication.'
      }[event.target.value];
    });
    function displayUploadProgress(row) {
      uploadProgress.hidden = !row || !['uploading','complete'].includes(row.status);
      if (uploadProgress.hidden) return;
      const match = String(row.message || '').match(/(\d+)%/);
      const percent = row.status === 'complete' ? 100 : match ? Math.min(99, Math.max(0, Number(match[1]))) : null;
      if (percent === null) uploadBar.removeAttribute('value');
      else uploadBar.value = percent;
      uploadLabel.textContent = row.status === 'complete' ? 'Upload complete · 100%'
        : percent === null ? 'Connecting to YouTube and preparing your upload…' : `Uploading to YouTube · ${percent}%`;
      uploadBar.setAttribute('aria-valuetext', uploadLabel.textContent);
    }
    const path = `/api/jobs/${project.id}/clips/${index}/youtube`;
    let polling = false;
    function showStatus(data) {
      const rows = data.uploads || [];
      // Show uploads for this channel, or the most recent upload when disconnected.
      const row = session ? rows.find(r => r.channel === session.channel.id) : rows.at(-1);
      const locked=Boolean(row && row.status!=='failed');
      section.querySelectorAll('.youtube-schedule-toggle,.youtube-privacy,.youtube-publish-at,.youtube-audience').forEach(input=>{input.disabled=locked;});
      if(row?.publish_at){
        const date=new Date(row.actual_publish_at || row.publish_at);
        if(Number.isFinite(date.getTime())) dateInput.value=new Date(date.getTime()-date.getTimezoneOffset()*60000).toISOString().slice(0,16);
        section.querySelector('.youtube-privacy').value='scheduled';section.querySelector('.youtube-privacy').dispatchEvent(new Event('change'));
      }
      displayUploadProgress(row);
      button.dataset.busy = String(Boolean(row && row.status !== 'failed'));
      message.replaceChildren();
      if (row) {
        message.append(document.createTextNode(row.message));
        if(row.actual_publish_at) message.append(document.createTextNode(` Publication time confirmed by YouTube: ${new Date(row.actual_publish_at).toLocaleString()} (${zone}). Manage it in YouTube Studio.`));
        else if(row.publish_at) message.append(document.createTextNode(` Requested publication: ${new Date(row.publish_at).toLocaleString()} (${zone}).`));
        if (row.video_id && /^[A-Za-z0-9_-]{11}$/.test(row.video_id)) {
          const link = document.createElement('a');
          link.href = `https://www.youtube.com/watch?v=${row.video_id}`;
          link.target = '_blank'; link.rel = 'noopener noreferrer'; link.textContent = ' Open on YouTube ↗';
          message.append(link);
          const studio = document.createElement('a');
          studio.href = `https://studio.youtube.com/video/${row.video_id}/edit`;
          studio.target = '_blank'; studio.rel = 'noopener noreferrer'; studio.textContent = row.publish_at ? ' Manage schedule in YouTube Studio ↗' : ' Check visibility in YouTube Studio ↗';
          message.append(studio);
        }
        if (row.status === 'unknown') {
          const link = document.createElement('a'); link.href = 'https://studio.youtube.com';
          link.target = '_blank'; link.rel = 'noopener noreferrer'; link.textContent = ' Check YouTube Studio ↗'; message.append(link);
        }
      }
      refresh();
      return rows.some(r => r.status === 'uploading');
    }
    async function pollStatus() {
      if (!card.isConnected) return;
      try {
        polling = showStatus(await request(path, {}, project));
        if (polling) setTimeout(pollStatus, 4000);
      } catch (error) {
        message.textContent = `${error.message} Upload status will reconnect when your PC is available.`;
        if (card.isConnected) setTimeout(pollStatus, 10000);
      }
    }
    button.addEventListener('click', async () => {
      if (!session) {accountMessage.textContent = 'Connect your channel first.'; connect.focus(); return;}
      const audience = section.querySelector('.youtube-audience').value;
      const selection = section.querySelector('.youtube-privacy').value;
      const privacy = selection==='scheduled' ? 'private' : selection;
      let publishAt=null;
      if(selection==='scheduled') {
        const date=new Date(dateInput.value);
        const local=Number.isFinite(date.getTime()) ? new Date(date.getTime()-date.getTimezoneOffset()*60000).toISOString().slice(0,16) : '';
        if(!dateInput.value || !Number.isFinite(date.getTime()) || local!==dateInput.value || date.getTime()<Date.now()+600000) {
          message.textContent='Choose a valid publication date and time at least 10 minutes in the future.';dateInput.focus();return;
        }
        publishAt=date.toISOString();
      }
      if (!audience || !section.querySelector('.youtube-rights').checked) {
        message.textContent = 'Choose an audience and confirm your publishing rights first.'; return;
      }
      const form = card.querySelector('.edit-form');
      if (!form.reportValidity()) return;
      const connection = session;
      if (!await showPopup({title:publishAt ? 'Schedule this Short?' : 'Upload this Short?', message:`Channel: ${connection.channel.title}\nVisibility: ${publishAt ? 'Private until scheduled public publication' : privacy.charAt(0).toUpperCase() + privacy.slice(1)}${publishAt ? '\nPublish: '+new Date(publishAt).toLocaleString()+' ('+zone+')' : ''}\nAudience: ${audience === 'yes' ? 'Made for kids' : 'Not made for kids'}\n\nReview the video and publishing details before uploading.`, confirmLabel:publishAt ? 'Upload & schedule' : 'Upload to YouTube'})) return;
      if (!card.isConnected) return;
      if (session?.connection_id !== connection.connection_id) {
        message.textContent = 'Your channel connection changed. Reconnect and review the destination channel before uploading.';
        return;
      }
      const data = new FormData(form);
      const metadata = {title:data.get('title').trim(), caption:data.get('caption').trim(), description:data.get('description').trim(),
        tags:data.get('tags').split(',').map(x=>x.trim()).filter(Boolean), hashtags:data.get('hashtags').split(/\s+/).filter(Boolean)};
      displayUploadProgress({status:'uploading'});
      button.dataset.busy = 'true'; refresh(); message.textContent = 'Starting your upload…';
      try {
        const response = await request(path, {method:'POST', body:JSON.stringify({connection_id:connection.connection_id,
          channel_id:connection.channel.id, privacy, publish_at:publishAt, made_for_kids:audience === 'yes', confirmed:true, metadata})}, project, 45000);
        showStatus(response);
      } catch (error) {
        message.textContent = error.message;
        if (error.status) {button.dataset.busy = 'false'; displayUploadProgress(null); refresh();}
        // A lost response may still have started an upload. Query status rather than resubmit.
      }
      if (!polling) pollStatus();
    });
    window.addEventListener('shortlist-channel-change', () => {if (card.isConnected) pollStatus();});
    setTimeout(pollStatus, 0);
  }
  window.addEventListener('shortlist-results', event => {
    document.querySelectorAll('#results .clip-card').forEach((card, index) => publishingControls(card, index, event.detail.project));
    refresh();
    automaticProject=event.detail.project;clearTimeout(automaticTimer);watchAutomatic(automaticProject,++automaticGeneration);
  });
  let automaticProject=null,automaticTimer=null,automaticGeneration=0;
  async function watchAutomatic(project,run) {
    const root=document.querySelector('#automatic-project');
    if(!root || run!==automaticGeneration) return;
    try {
      const plan=await request(`/api/jobs/${project.id}/automatic-upload`,{},project);
      if(run!==automaticGeneration) return;
      root.hidden=!plan.configured && !plan.can_configure;
      if(root.hidden) return;
      root.innerHTML=`<div class="publishing-panel-heading"><span class="publishing-icon" aria-hidden="true">✦</span><div><span class="mini-label">PUBLISH YOUR SET</span><h3>Automatic uploads</h3></div></div><label class="checkbox-row"><input type="checkbox" role="switch" class="automatic-project-toggle" ${plan.enabled ? 'checked' : ''}><span>Automatic uploads for this set <small>${escapeHTML(plan.state.replaceAll('_',' '))}</small></span></label><p>${escapeHTML(plan.message)}</p>${plan.channel ? `<p>Destination channel: ${escapeHTML(plan.channel)}.</p>` : ''}<p>Schedule each Short below, or enable automatic uploads for the remaining set. Uploads already started and confirmed YouTube schedules continue when switched off.</p>${plan.can_configure && !plan.enabled ? `<button type="button" class="secondary automatic-configure">${plan.configured ? 'Change publishing settings' : 'Set up uploads & schedule'}</button><form class="automatic-existing-form" hidden><div class="youtube-options"><label>Visibility<select class="existing-privacy"><option value="private">Private — review in Studio</option><option value="scheduled">Schedule public publication</option><option value="public">Public when uploaded</option><option value="unlisted">Unlisted</option></select></label><label>Audience<select class="existing-audience"><option value="">Choose an audience</option><option value="no">Not made for kids</option><option value="yes">Made for kids</option></select></label></div><div class="existing-schedule youtube-schedule" hidden><label>First Short publication<input class="existing-date" type="datetime-local" step="60"></label><label>Time between Shorts<select class="existing-interval"><option value="60">1 hour</option><option value="360">6 hours</option><option value="1440" selected>24 hours</option><option value="2880">48 hours</option></select></label><p>Device time zone: ${escapeHTML(Intl.DateTimeFormat().resolvedOptions().timeZone)}. Dates apply to this set’s original Short order; already uploaded Shorts are skipped.</p></div><label class="checkbox-row"><input class="existing-rights" type="checkbox"><span>I own these videos or have permission to publish them.</span></label><p>The remaining Shorts upload now with their saved titles and details. Reconnect the original channel if authorization expires.</p><button type="submit" class="secondary">Save & enable automatic uploads</button></form>` : ''}<p class="automatic-project-message" role="status"></p>`;
      const settingsForm=root.querySelector('.automatic-existing-form');
      root.querySelector('.automatic-configure')?.addEventListener('click',()=>{settingsForm.hidden=!settingsForm.hidden;});
      root.querySelector('.existing-privacy')?.addEventListener('change',event=>{root.querySelector('.existing-schedule').hidden=event.target.value!=='scheduled';});
      settingsForm?.addEventListener('submit',async event=>{
        event.preventDefault();const message=root.querySelector('.automatic-project-message'),button=settingsForm.querySelector('button');
        if(!savedConnection()){message.textContent='Connect the destination YouTube channel above first.';return;}
        if(!root.querySelector('.existing-audience').value || !root.querySelector('.existing-rights').checked){message.textContent='Choose an audience and confirm your publishing rights.';return;}
        const selection=root.querySelector('.existing-privacy').value;let publishAt=null;
        if(selection==='scheduled'){
          const date=new Date(root.querySelector('.existing-date').value);
          if(!Number.isFinite(date.getTime()) || date.getTime()<Date.now()+600000){message.textContent='Choose the first publication time at least 10 minutes in the future.';return;}
          publishAt=date.toISOString();
        }
        const interval=Number(root.querySelector('.existing-interval').value);
        if(!await showPopup({title:'Enable uploads for this created set?',message:`Destination: ${session?.channel?.title || 'connected YouTube channel'}\nVisibility: ${selection}${publishAt ? '\nFirst publication: '+new Date(publishAt).toLocaleString()+'\nSpacing: '+interval+' minutes' : ''}\n\nRemaining Shorts will upload with their saved publishing details. Already uploaded videos are skipped; change their schedules in YouTube Studio.`,confirmLabel:'Enable uploads'})) return;
        if(run!==automaticGeneration) return;
        button.disabled=true;
        try{
          await request(`/api/jobs/${project.id}/automatic-upload`,{method:'PATCH',body:JSON.stringify({connection_id:savedConnection(),settings:{enabled:true,confirmed:true,rights:true,privacy:selection==='scheduled' ? 'private' : selection,publish_at:publishAt,interval_minutes:interval,made_for_kids:root.querySelector('.existing-audience').value==='yes'}})},project);
          watchAutomatic(project,run);
        }catch(error){if(run===automaticGeneration){message.textContent=error.message;button.disabled=false;}}
      });
      root.querySelector('.automatic-project-toggle').addEventListener('change',async event=>{
        const enabled=event.target.checked;event.target.disabled=true;clearTimeout(automaticTimer);
        if(!plan.configured){event.target.checked=false;event.target.disabled=false;if(settingsForm){settingsForm.hidden=!enabled;root.querySelector('.automatic-project-message').textContent=enabled ? 'Review the settings and confirm below to enable automatic uploads.' : '';}return;}
        if(enabled && !await showPopup({title:'Resume automatic uploads?',message:'Remaining Shorts will upload to the original destination channel using this set’s saved publishing settings. Already uploaded Shorts will not be uploaded again.',confirmLabel:'Resume uploads'})) {watchAutomatic(project,run);return;}
        try {
          await request(`/api/jobs/${project.id}/automatic-upload`,{method:'PATCH',body:JSON.stringify({enabled,connection_id:savedConnection()})},project);
          watchAutomatic(project,run);
        } catch(error) {if(run===automaticGeneration){root.querySelector('.automatic-project-message').textContent=error.message;event.target.checked=plan.enabled;event.target.disabled=false;}}
      });
      if(plan.enabled && ['waiting','uploading'].includes(plan.state)) automaticTimer=setTimeout(()=>watchAutomatic(project,run),4000);
    } catch(error) {
      if(run!==automaticGeneration) return;
      root.hidden=false;root.textContent='Automatic upload status: '+error.message;
      automaticTimer=setTimeout(()=>watchAutomatic(project,run),10000);
    }
  }
  window.addEventListener('shortlist-project-status',event=>{
    const project=event.detail.project;
    if(!project){automaticProject=null;automaticGeneration++;clearTimeout(automaticTimer);const root=document.querySelector('#automatic-project');if(root) root.hidden=true;return;}
    if(project.id===automaticProject?.id) return;
    const root=document.querySelector('#automatic-project');if(root) root.hidden=true;
    automaticProject=project;clearTimeout(automaticTimer);watchAutomatic(project,++automaticGeneration);
  });
  window.addEventListener('shortlist-channel-change',()=>{if(automaticProject){clearTimeout(automaticTimer);watchAutomatic(automaticProject,++automaticGeneration);}});
  if(typeof active!=='undefined' && active){
    document.querySelectorAll('#results .clip-card').forEach((card,index)=>publishingControls(card,index,active));refresh();
    automaticProject=active;watchAutomatic(automaticProject,++automaticGeneration);
  }
  initialize();
})();
