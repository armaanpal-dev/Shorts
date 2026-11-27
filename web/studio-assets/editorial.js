/* Shared rendering for source-grounded editorial advice. No model HTML is trusted. */
window.shortlistEditorialHTML = function (analysis, escape) {
  if (!analysis) return '';
  const list = values => (values || []).map(value => `<li>${escape(String(value))}</li>`).join('');
  const evidence = analysis.evidence || {}, video = evidence.video || {};
  const stamp = seconds => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2,'0')}`;
  const ranges = (video.ranges || []).map(r => `${stamp(r.start)}–${stamp(r.end)}`).join(', ');
  const sources = (evidence.sources || []).filter(source => {
    try {const url = new URL(source.url); return url.protocol === 'https:' && !url.username && !url.password;} catch {return false;}
  });
  const analytics = evidence.performance?.analytics;
  const captions = Object.entries(analysis.platform_captions || {}).filter(([,value]) => value);
  return `<section class="clip-ai-note"><h4>AI editorial review</h4>
    <p>${escape(analysis.reason || '')}</p>${analysis.hook ? `<p><strong>Opening idea:</strong> ${escape(analysis.hook)}</p>` : ''}
    <details><summary>Titles, edits and publishing suggestions</summary>
    ${analysis.title_options?.length ? `<h5>Title alternatives</h5><ul>${list(analysis.title_options)}</ul>` : ''}
    ${analysis.suggestions?.length ? `<h5>Suggested edits</h5><ul>${list(analysis.suggestions)}</ul>` : ''}
    ${analysis.cover_text ? `<p><strong>Cover text:</strong> ${escape(analysis.cover_text)}</p>` : ''}
    ${captions.map(([platform,caption]) => `<p><strong>${escape(platform)}:</strong> ${escape(caption)}</p>`).join('')}
    ${analysis.experiment ? `<p><strong>Next experiment:</strong> ${escape(analysis.experiment)}</p>` : ''}
    <ul>${list(analysis.review_notes)}</ul></details>
    <details><summary>Evidence and review coverage</summary>
    <p>Video review: ${escape(video.status || 'unavailable')}${ranges ? ` · ${escape(ranges)}` : ''}. ${escape(video.method || '')}</p>
    ${(video.events || []).map(event => `<p>${stamp(event.start)}–${stamp(event.end)}: ${escape(event.observation)}</p>`).join('')}
    <p>Current research: ${escape(evidence.research_status || 'unavailable')}${evidence.checked_at ? ` · checked ${escape(evidence.checked_at)}` : ''}.</p>
    <p>${escape(evidence.research_method || '')}</p>
    <ul>${sources.map(source => `<li><a href="${escape(source.url)}" target="_blank" rel="noopener noreferrer">${escape(source.title)}</a> · ${escape(source.country || '')}/${escape(source.language || '')}${source.date ? ` · ${escape(source.date)}` : ''}</li>`).join('')}</ul>
    <p>Channel results: ${escape(evidence.performance?.status || 'unavailable')}. ${escape(evidence.performance?.basis || '')}</p>
    ${analytics ? `<p>Watch-time analytics: ${escape(analytics.status || 'unavailable')}. ${escape(analytics.message || analytics.basis || '')}</p>` : ''}
    <ul>${list(evidence.warnings)}</ul><p>${escape(analysis.basis || '')}</p></details></section>`;
};
