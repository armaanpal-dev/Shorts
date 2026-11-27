"use strict";

function textOf(value) {
  if (!value) return '';
  if (typeof value.simpleText === 'string') return value.simpleText;
  if (Array.isArray(value.runs)) return value.runs.map(run => run.text || '').join('');
  return '';
}

function durationSeconds(value) {
  const parts = value.split(':').map(Number);
  if (!parts.length || parts.length > 3 || parts.some(part => !Number.isInteger(part) || part < 0)) return 0;
  return parts.reduce((total, part) => total * 60 + part, 0);
}

function ageDays(label) {
  const match = label.match(/(\d+)\s*(minute|min|m|hour|hr|h|day|d|week|wk|w|month|mo|year|yr|y)s?\s+ago/i);
  if (!match) return null;
  const days = {minute:1/1440, min:1/1440, m:1/1440, hour:1/24, hr:1/24, h:1/24, day:1, d:1, week:7, wk:7, w:7, month:30, mo:30, year:365, yr:365, y:365}[match[2].toLowerCase()];
  return Number(match[1]) * days;
}

function readInitialData(html) {
  const markers = ['var ytInitialData = ', 'window["ytInitialData"] = '];
  const marker = markers.find(value => html.includes(value));
  if (!marker) return null;
  const start = html.indexOf(marker) + marker.length;
  const end = html.indexOf(';</script>', start);
  if (end < 0 || end - start > 1_500_000) return null;
  try { return JSON.parse(html.slice(start, end)); } catch { return null; }
}

function videoRenderers(tree) {
  const found = [];
  function walk(value) {
    if (!value || typeof value !== 'object') return;
    if (value.videoRenderer) found.push(value.videoRenderer);
    for (const child of Object.values(value)) walk(child);
  }
  walk(tree);
  return found;
}

function videoFromRenderer(row) {
  const id = row.videoId;
  if (!/^[A-Za-z0-9_-]{11}$/.test(id || '')) return null;
  const duration = durationSeconds(textOf(row.lengthText));
  if (duration < 120 || duration > 900) return null;
  const title = textOf(row.title).trim().slice(0, 180);
  const viewsLabel = textOf(row.viewCountText);
  const views = Number((viewsLabel.match(/[\d,]+/) || ['0'])[0].replace(/,/g, ''));
  if (!title || !Number.isSafeInteger(views) || views < 1000) return null;
  const published = textOf(row.publishedTimeText);
  const age = ageDays(published);
  return {title, url:`https://www.youtube.com/watch?v=${id}`, video_id:id,
    channel:textOf(row.ownerText).slice(0, 100), views, published, duration_seconds:duration,
    thumbnail:`https://i.ytimg.com/vi/${id}/hqdefault.jpg`,
    views_per_day:age ? Math.round(views / Math.max(age, 1)) : null};
}

async function searchYouTube(query) {
  const url = 'https://www.youtube.com/results?' + new URLSearchParams({search_query:query, hl:'en', gl:'US'});
  try {
    const response = await fetch(url, {signal:AbortSignal.timeout(12000), headers:{'User-Agent':'Mozilla/5.0 (compatible; ShortlistResearch/1.0)'}});
    if (!response.ok || Number(response.headers.get('content-length') || 0) > 2_000_000) return [];
    const html = await response.text();
    if (html.length > 2_000_000) return [];
    return videoRenderers(readInitialData(html)).map(videoFromRenderer).filter(Boolean);
  } catch { return []; }
}

async function discover(niche, exclude = [], page = 0) {
  const variations = ['', ' tips tutorial', ' explained', ' beginners guide', ' common mistakes', ' step by step', ' examples', ' techniques', ' practical tips'];
  const start = (page % 3) * 3;
  const queries = variations.slice(start, start + 3).map(suffix => niche + suffix);
  const batches = await Promise.all(queries.map(searchYouTube));
  const seen = new Set(exclude);
  const videos = batches.flat().filter(video => {
    if (seen.has(video.video_id)) return false;
    seen.add(video.video_id);
    return true;
  });
  videos.sort((a, b) => (b.views_per_day ?? b.views / 365) - (a.views_per_day ?? a.views / 365));
  return videos.slice(0, 5);
}

module.exports = async function handler(req, res) {
  res.setHeader('Cache-Control', 'no-store');
  res.setHeader('X-Content-Type-Options', 'nosniff');
  if (req.method !== 'POST') return res.status(405).json({error:'Use POST.'});
  const niche = req.body?.niche;
  if (typeof niche !== 'string' || !niche.trim() || niche.length > 120 || /[\r\n<>]/.test(niche))
    return res.status(400).json({error:'Niche must be a single line of at most 120 characters.'});
  const exclude = req.body?.exclude ?? [];
  const page = req.body?.page ?? 0;
  if (!Array.isArray(exclude) || exclude.length > 100 || exclude.some(id => typeof id !== 'string' || !/^[A-Za-z0-9_-]{11}$/.test(id))
      || !Number.isSafeInteger(page) || page < 0 || page > 10000)
    return res.status(400).json({error:'Invalid video search history. Reload the page and try again.'});
  const videos = await discover(niche.trim().replace(/\s+/g, ' '), exclude, page);
  return res.status(200).json({videos, method:'Public YouTube search results, ranked by approximate lifetime views per day when upload age is available. Views are popularity signals, not a prediction of Shorts performance. Videos are limited to 2–15 minutes to fit this studio.'});
};

module.exports.readInitialData = readInitialData;
module.exports.videoRenderers = videoRenderers;
module.exports.videoFromRenderer = videoFromRenderer;
module.exports.discover = discover;
