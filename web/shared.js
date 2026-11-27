'use strict';
const $ = s => document.querySelector(s);
const apiBase = (window.SHORTLIST_CONFIG?.apiBase || '').replace(/\/$/, '');
const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function youtubeConnectionKey() {try {return localStorage.getItem('shortlist-youtube-connection');} catch (_) {return null;}}
function showPopup({title, message, confirmLabel = 'Continue', cancelLabel = 'Cancel', destructive = false}) {
  const dialog = $('#app-dialog');
  if (dialog.open) return Promise.resolve(false);
  const previousFocus = document.activeElement;
  $('#app-dialog-title').textContent = title;
  $('#app-dialog-description').textContent = message;
  const confirm = $('#app-dialog-confirm'), cancel = $('#app-dialog-cancel');
  confirm.textContent = confirmLabel;
  cancel.textContent = cancelLabel || '';
  cancel.hidden = !cancelLabel;
  dialog.classList.toggle('destructive', destructive);
  dialog.returnValue = '';
  return new Promise(resolve => {
    dialog.addEventListener('close', () => {
      if (previousFocus?.isConnected) previousFocus.focus({preventScroll:true});
      resolve(dialog.returnValue === 'confirm');
    }, {once:true});
    dialog.showModal();
    (cancelLabel ? cancel : confirm).focus({preventScroll:true});
  });
}
$('#app-dialog').addEventListener('click', event => {
  const dialog = event.currentTarget, bounds = dialog.getBoundingClientRect();
  if (event.target === dialog && (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom)) dialog.close('cancel');
});
async function request(path, options = {}, project = null, timeout = 20000, sameOrigin = false) {
  const headers = {...(options.body ? {'Content-Type':'application/json'} : {}), ...options.headers};
  if (project) headers.Authorization = 'Bearer ' + project.token;
  const response = await fetch((sameOrigin ? '' : apiBase) + path, {...options, headers, signal:AbortSignal.timeout(timeout)});
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) {const error = new Error(data?.error || 'The service is unavailable. Please try again shortly.'); error.status = response.status; error.data = data; throw error;}
  return data;
}
